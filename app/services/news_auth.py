"""Private staff accounts and persistent login audit for the news workspace."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading

from app import paths

_schema_lock = threading.RLock()
_initialized_databases = set()
_WORKSPACE_CODES = {"th": ("泰国", "66"), "vn": ("越南", "84"), "my": ("马来西亚", "60")}
_LEGACY_PREFIX = "7"
AUTOMATION_NAME = "自动化推送"
_AUTOMATION_PREFIX = "222"


def is_automation_code(employee_id):
    return bool(re.fullmatch(rf"MK-{_AUTOMATION_PREFIX}[0-9]{{4}}", str(employee_id or "")))


def _database_identity(path):
    stat = path.stat()
    return (str(path.absolute()), stat.st_dev, stat.st_ino)


class LoginError(ValueError):
    pass


class SessionReplacedError(LoginError):
    def __init__(self):
        super().__init__("此工号已在其他设备登录，当前设备已退出。")


def _password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def _verify_password(password, encoded):
    try:
        algorithm, salt, _ = encoded.split("$")
        return algorithm == "scrypt" and hmac.compare_digest(
            _password_hash(password, bytes.fromhex(salt)), encoded
        )
    except (ValueError, TypeError):
        return False


def _token_hash(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def _ip(value):
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return "未知"


def operator_review_enabled(workspace):
    return workspace == "th" and (
        os.environ.get("KPOS_OPERATOR_ENABLED") == "1"
        or os.environ.get("KPOS_OPERATOR_TEST_MODE") == "1"
    )


class StaffStore:
    def __init__(self, database=None):
        workspace = os.environ.get("KPOS_WORKSPACE", "").strip().lower()
        if workspace and workspace not in _WORKSPACE_CODES:
            raise ValueError("KPOS_WORKSPACE must be th, vn or my")
        self.workspace = workspace
        self.country, self.code_prefix = _WORKSPACE_CODES.get(workspace, ("", _LEGACY_PREFIX))
        self.database = Path(
            database or paths.runtime_root() / "private" / "staff.sqlite3"
        )
        # The login gate creates stores on page reruns. Schema migration must
        # happen once per database, not take a write lock on every auth check.
        with _schema_lock:
            if self.database.is_file() and _database_identity(self.database) in _initialized_databases:
                return
            self._initialize()
            _initialized_databases.add(_database_identity(self.database))

    def _initialize(self):
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database.parent.chmod(0o700)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS staff (
                    employee_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin', 'editor')),
                    password_hash TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    expires_at TEXT
                );
                CREATE TABLE IF NOT EXISTS login_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    event TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_time ON login_audit(created_at);
                CREATE TABLE IF NOT EXISTS login_sessions (
                    token_hash TEXT PRIMARY KEY,
                    employee_id TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS session_expiry ON login_sessions(expires_at);
                CREATE TABLE IF NOT EXISTS blocked_ips (
                    ip TEXT PRIMARY KEY,
                    reason TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(staff)")}
            if "expires_at" not in columns:
                db.execute("ALTER TABLE staff ADD COLUMN expires_at TEXT")
            if "default_script_style" not in columns:
                db.execute("ALTER TABLE staff ADD COLUMN default_script_style TEXT NOT NULL DEFAULT 'standard'")
            if "interface_language" not in columns:
                db.execute("ALTER TABLE staff ADD COLUMN interface_language TEXT")
            if "operator_only" not in columns:
                db.execute("ALTER TABLE staff ADD COLUMN operator_only INTEGER NOT NULL DEFAULT 0")
            if "single_device_login" not in columns:
                db.execute("ALTER TABLE staff ADD COLUMN single_device_login INTEGER NOT NULL DEFAULT 0")
            sessions = {row["name"] for row in db.execute("PRAGMA table_info(login_sessions)")}
            if "replaced" not in sessions:
                db.execute("ALTER TABLE login_sessions ADD COLUMN replaced INTEGER NOT NULL DEFAULT 0")
            db.execute("CREATE INDEX IF NOT EXISTS session_employee ON login_sessions(employee_id)")
        self.database.chmod(0o600)
        with self._connection() as db:
            db.execute(
                "UPDATE staff SET employee_id=upper(employee_id) WHERE employee_id LIKE 'mk-%' AND employee_id!=upper(employee_id)"
            )

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.database, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _insert_account(self, db, name, role, *, employee_id=None, validity_hours=None, code_prefix=None):
        code_prefix = code_prefix or self.code_prefix
        if validity_hours is not None and (
            type(validity_hours) is not int or validity_hours not in {1, 24}
        ):
            raise ValueError("有效期只能选择长期、1小时或24小时。")
        if employee_id:
            employee_id = str(employee_id).strip().upper()
            if not employee_id.startswith("MK-"):
                employee_id = "MK-" + employee_id
            if not re.fullmatch(r"MK-[0-9]{7}", employee_id) or not employee_id.startswith(f"MK-{code_prefix}"):
                raise ValueError(f"工号须为{code_prefix}开头的7位数字。")
            if db.execute(
                "SELECT 1 FROM staff WHERE employee_id=?", (employee_id,)
            ).fetchone():
                raise ValueError("该工号已存在，请使用其他工号。")
        else:
            suffix_length = 7 - len(code_prefix)
            for _ in range(20):
                suffix = secrets.randbelow(10**suffix_length)
                employee_id = f"MK-{code_prefix}{suffix:0{suffix_length}d}"
                if not db.execute(
                    "SELECT 1 FROM staff WHERE employee_id=?", (employee_id,)
                ).fetchone():
                    break
            else:
                raise RuntimeError("工号生成失败，请重试。")
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(hours=validity_hours)).isoformat() if validity_hours else None
        db.execute(
            "INSERT INTO staff(employee_id,name,role,password_hash,created_at,expires_at) VALUES(?,?,?,?,?,?)",
            (
                employee_id,
                name.strip()[:80] or "员工",
                role,
                "",
                now.isoformat(),
                expires_at,
            ),
        )
        return {
            "employee_id": employee_id,
            "name": name,
            "role": role,
            "created_at": now.isoformat(),
            "expires_at": expires_at,
        }

    def configure_admin(self, username, password):
        """Explicit local setup; never run from a public login request."""
        if username != "mika" or not password:
            raise ValueError("管理员账号必须为mika，且须设置密码。")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE staff SET role='editor',password_hash='' WHERE role='admin' AND employee_id!=?",
                (username,),
            )
            db.execute(
                "INSERT INTO staff(employee_id,name,role,password_hash,created_at) VALUES(?,?,'admin',?,?) "
                "ON CONFLICT(employee_id) DO UPDATE SET password_hash=excluded.password_hash,active=1,role='admin'",
                (
                    username,
                    "总管理员",
                    _password_hash(password),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    @staticmethod
    def _require_admin(db, actor):
        row = db.execute(
            "SELECT role,active FROM staff WHERE employee_id=?", (actor,)
        ).fetchone()
        if not row or not row["active"] or row["role"] != "admin":
            raise PermissionError("只有管理员可以管理工号和查看登录记录。")

    def create_staff(self, actor, name="员工", *, employee_id=None, validity_hours=None, operator=False):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_admin(db, actor)
            if operator and not operator_review_enabled(self.workspace):
                raise ValueError("当前工作区未启用审核账户。")
            account = self._insert_account(
                db, name, "editor", employee_id=employee_id, validity_hours=validity_hours
            )
            if operator:
                db.execute("UPDATE staff SET operator_only=1 WHERE employee_id=?", (account["employee_id"],))
                account["role"] = "operator"
            return account

    def create_automation_staff(self, actor):
        if self.workspace != "th":
            raise ValueError("自动化推送账号仅用于泰国工作区。")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_admin(db, actor)
            row = db.execute("SELECT * FROM staff WHERE name=? AND employee_id LIKE ?",
                             (AUTOMATION_NAME, f"MK-{_AUTOMATION_PREFIX}%")).fetchone()
            if row:
                if not row["active"] or row["role"] != "editor" or not is_automation_code(row["employee_id"]):
                    raise ValueError("自动化推送账号状态异常，请在后台核对。")
                return self._public_staff(row)
            return self._insert_account(db, AUTOMATION_NAME, "editor", code_prefix=_AUTOMATION_PREFIX)

    @staticmethod
    def is_expired(user, now=None):
        expiry = user["expires_at"]
        if not expiry:
            return False
        try:
            return datetime.fromisoformat(expiry) <= (now or datetime.now(timezone.utc))
        except (TypeError, ValueError):
            return True

    def get_user(self, employee_id):
        if str(employee_id).lower().startswith("mk-"):
            employee_id = employee_id.upper()
        with self._connection() as db:
            row = db.execute(
                """SELECT employee_id,name,role,expires_at,interface_language,operator_only,single_device_login
                   FROM staff WHERE employee_id=? AND active=1""",
                (employee_id,),
            ).fetchone()
        return self._public_staff(row) if row and not self.is_expired(row) else None

    @staticmethod
    def _public_staff(row):
        result = {key: row[key] for key in ("employee_id", "name", "role", "expires_at", "interface_language")}
        if row["single_device_login"]:
            result["single_device_login"] = True
        if row["operator_only"] and row["role"] == "editor":
            result["role"] = "operator"
        return result

    def set_interface_language(self, employee_id, language):
        with self._connection() as db:
            if language not in {"zh", "th"}:
                row = db.execute("SELECT operator_only FROM staff WHERE employee_id=? AND active=1",
                                 (employee_id,)).fetchone()
                if (language != "my" or not operator_review_enabled(self.workspace)
                        or not row or not row["operator_only"]):
                    raise ValueError("Unsupported interface language")
            db.execute("UPDATE staff SET interface_language=? WHERE employee_id=? AND active=1",
                       (language, employee_id))

    def authenticate_staff(self, employee_id, ip, *, allow_operator=False):
        employee_id = str(employee_id).strip().upper()
        if not employee_id.startswith("MK-"):
            employee_id = "MK-" + employee_id
        return self._authenticate(employee_id, ip, allow_operator=allow_operator)

    def default_script_style(self, employee_id, style=None):
        with self._connection() as db:
            if style is not None:
                db.execute("UPDATE staff SET default_script_style=? WHERE employee_id=?", (style, employee_id))
            row = db.execute("SELECT default_script_style FROM staff WHERE employee_id=?", (employee_id,)).fetchone()
            return row["default_script_style"] if row else "standard"

    def authenticate_admin(self, username, password, ip):
        return self._authenticate(username, ip, password=password)

    def _authenticate(self, employee_id, ip, password=None, *, allow_operator=False):
        employee_id = str(employee_id).strip()
        ip = _ip(str(ip))
        now = datetime.now(timezone.utc)
        event = "登录失败"
        result = None
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            recent = (now - timedelta(minutes=15)).isoformat()
            failures = db.execute(
                "SELECT COUNT(*) FROM login_audit WHERE event='登录失败' AND created_at>=? AND (employee_id=? OR ip=?)",
                (recent, employee_id, ip),
            ).fetchone()[0]
            if db.execute("SELECT 1 FROM blocked_ips WHERE ip=?", (ip,)).fetchone():
                event = "IP已封禁"
            elif failures >= 10:
                event = "登录受限"
            else:
                row = db.execute(
                    "SELECT * FROM staff WHERE employee_id=?", (employee_id,)
                ).fetchone()
                if password is None:
                    valid = bool(
                        re.fullmatch(r"MK-[0-9]{7}", employee_id)
                        and row
                        and (employee_id.startswith((f"MK-{self.code_prefix}", f"MK-{_LEGACY_PREFIX}"))
                             or (self.workspace == "th" and is_automation_code(employee_id)
                                 and row["role"] == "editor" and row["name"] == AUTOMATION_NAME))
                        and ((row["role"] == "editor" and (not row["operator_only"]
                             or (allow_operator and operator_review_enabled(self.workspace)))) or (
                            self.workspace == "th" and row["role"] == "admin"
                            and not row["password_hash"]
                        ))
                    )
                else:
                    valid = bool(
                        row
                        and row["role"] == "admin"
                        and len(password) <= 128
                        and _verify_password(password, row["password_hash"])
                    )
                if valid and row["active"]:
                    if self.is_expired(row, now):
                        event = "工号已过期"
                    else:
                        event = "登录成功"
                        result = self._public_staff(row)
            db.execute(
                "INSERT INTO login_audit(employee_id,ip,event,created_at) VALUES(?,?,?,?)",
                (employee_id[:32], ip, event, now.isoformat()),
            )
        if event == "登录受限":
            raise LoginError("登录失败次数过多，请15分钟后重试。")
        if event == "IP已封禁":
            raise LoginError("该IP已被封禁，请联系管理员。")
        if event == "工号已过期":
            raise LoginError("工号已过期，请联系管理员。")
        if not result:
            raise LoginError(
                "管理员账号或密码不正确。"
                if password is not None
                else "工号不存在或已删除，请输入有效的7位数字工号。"
            )
        return result

    def create_session(self, employee_id, ip, seconds):
        """Issue a random browser token; only its SHA-256 is stored."""
        token = secrets.token_urlsafe(32)
        if self.workspace == "vn" and os.environ.get("KPOS_SESSION_KEY_FILE"):
            token = "KPVN_" + token
        token_hash = _token_hash(token)
        now = datetime.now(timezone.utc)
        with self._connection() as db:
            db.execute("DELETE FROM login_sessions WHERE expires_at<=?", (now.isoformat(),))
            db.execute(
                "INSERT INTO login_sessions(token_hash,employee_id,ip,created_at,expires_at) VALUES(?,?,?,?,?)",
                (token_hash, employee_id, _ip(str(ip)), now.isoformat(),
                 (now + timedelta(seconds=int(seconds))).isoformat()),
            )
            db.execute(
                """UPDATE login_sessions SET replaced=1
                   WHERE employee_id=? AND token_hash!=? AND replaced=0
                     AND EXISTS (SELECT 1 FROM staff WHERE employee_id=? AND single_device_login=1)""",
                (employee_id, token_hash, employee_id),
            )
        return token

    def resume_session(self, token, *, allow_operator=False, report_replacement=False):
        """Return the account for a live token, or None if revoked, expired or deleted."""
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", token):
            return None
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as db:
            row = db.execute(
                "SELECT employee_id,expires_at,replaced FROM login_sessions WHERE token_hash=? AND expires_at>?",
                (_token_hash(token), now),
            ).fetchone()
        if not row:
            return None
        if row["replaced"]:
            if report_replacement:
                raise SessionReplacedError()
            return None
        user = self.get_user(row["employee_id"])
        if user and user["role"] == "operator" and not (allow_operator and operator_review_enabled(self.workspace)):
            return None
        return {**user, "session_expires_at": row["expires_at"]} if user else None

    def set_single_device_login(self, actor, employee_id, enabled):
        """Set the policy for one editor and keep the latest live login when enabling it."""
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_admin(db, actor)
            updated = db.execute(
                "UPDATE staff SET single_device_login=? WHERE employee_id=? AND role='editor' AND active=1",
                (bool(enabled), employee_id),
            )
            if not updated.rowcount:
                raise ValueError("在用的员工工号不存在。")
            if enabled:
                db.execute(
                    """UPDATE login_sessions SET replaced=1
                       WHERE employee_id=? AND replaced=0 AND rowid!=(
                           SELECT rowid FROM login_sessions
                           WHERE employee_id=? AND replaced=0 AND expires_at>?
                           ORDER BY rowid DESC LIMIT 1
                       )""",
                    (employee_id, employee_id, datetime.now(timezone.utc).isoformat()),
                )

    def end_session(self, token):
        if not isinstance(token, str) or not token:
            return
        with self._connection() as db:
            db.execute("DELETE FROM login_sessions WHERE token_hash=?", (_token_hash(token),))

    def list_staff(self, actor):
        with self._connection() as db:
            self._require_admin(db, actor)
            return [
                dict(row)
                for row in db.execute(
                    "SELECT employee_id,name,role,created_at,expires_at FROM staff WHERE active=1 AND role='editor' ORDER BY created_at DESC"
                )
            ]

    def delete_staff(self, actor, employee_id):
        with self._connection() as db:
            self._require_admin(db, actor)
            db.execute(
                "UPDATE staff SET active=0 WHERE employee_id=? AND role='editor'",
                (employee_id,),
            )
            db.execute("DELETE FROM login_sessions WHERE employee_id=?", (employee_id,))

    def staff_for_admin(self, actor):
        with self._connection() as db:
            self._require_admin(db, actor)
            return [dict(row) for row in db.execute(
                """SELECT staff.employee_id, name, active, staff.created_at, expires_at,
                          MAX(login_audit.created_at) AS last_login
                   FROM staff LEFT JOIN login_audit
                     ON login_audit.employee_id=staff.employee_id AND login_audit.event='登录成功'
                   WHERE role='editor'
                   GROUP BY staff.employee_id ORDER BY staff.created_at DESC"""
            )]

    def staff_session_action(self, actor, employee_id, action):
        if action not in {"kick", "disable", "enable"}:
            raise ValueError("无效的工号操作。")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_admin(db, actor)
            row = db.execute(
                "SELECT expires_at FROM staff WHERE employee_id=? AND role='editor'", (employee_id,)
            ).fetchone()
            if not row:
                raise ValueError("工号不存在。")
            if action == "enable" and self.is_expired(row):
                raise ValueError("工号已过期，请另开一个工号。")
            if action != "kick":
                db.execute("UPDATE staff SET active=? WHERE employee_id=?", (action == "enable", employee_id))
            if action != "enable":
                db.execute("DELETE FROM login_sessions WHERE employee_id=?", (employee_id,))

    def is_ip_blocked(self, ip):
        with self._connection() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM blocked_ips WHERE ip=?", (_ip(ip),)
                ).fetchone()
            )

    def block_ip(self, actor, ip, reason="", *, current_ip=None):
        address = str(ipaddress.ip_address(ip.strip()))
        if current_ip and address == _ip(current_ip):
            raise ValueError("不能封禁当前登录使用的IP地址。")
        with self._connection() as db:
            self._require_admin(db, actor)
            db.execute(
                "INSERT OR REPLACE INTO blocked_ips VALUES(?,?,?,?)",
                (
                    address,
                    reason.strip()[:200],
                    actor,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def unblock_ip(self, actor, ip):
        with self._connection() as db:
            self._require_admin(db, actor)
            db.execute("DELETE FROM blocked_ips WHERE ip=?", (ip,))

    def blocked_ips(self, actor):
        with self._connection() as db:
            self._require_admin(db, actor)
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM blocked_ips ORDER BY created_at DESC"
                )
            ]

    def login_records(self, actor, limit=100):
        with self._connection() as db:
            self._require_admin(db, actor)
            return [
                dict(row)
                for row in db.execute(
                    "SELECT employee_id,ip,event,created_at FROM login_audit ORDER BY id DESC LIMIT ?",
                    (min(500, max(1, int(limit))),),
                )
            ]
