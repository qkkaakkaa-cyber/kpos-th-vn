"""Administrator API for the KPOS desktop, backed by the existing country workers."""

from datetime import datetime, timezone
from functools import wraps
import hmac
from ipaddress import ip_address
import json
from pathlib import Path
import re
from uuid import UUID

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from app import paths
from app.services import kpos_claude_triage, kpos_workspaces, news_auth


PREFIX = "/admin-api"
COOKIE = "__Secure-kpos-admin"
SESSION_SECONDS = 12 * 60 * 60
WORKSPACES = {
    "th": ("泰国中文社", "66"),
    "my": ("大马中文社", "60"),
    "vn": ("越南中文社", "84"),
}


class AdminError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def _endpoint(handler):
    @wraps(handler)
    async def wrapped(request):
        try:
            response = await handler(request)
        except (AdminError, kpos_claude_triage.TrialError) as exc:
            response = JSONResponse({"error": str(exc)}, status_code=exc.status)
        except kpos_workspaces.WorkspaceLoginError as exc:
            if exc.status == 400:
                response = JSONResponse({"error": str(exc)}, status_code=400)
            else:
                response = JSONResponse({"error": "工作区操作失败，请刷新后重试。"}, status_code=502)
        except news_auth.LoginError as exc:
            response = JSONResponse({"error": str(exc)}, status_code=401)
        except PermissionError as exc:
            response = JSONResponse({"error": str(exc)}, status_code=403)
        except ValueError as exc:
            response = JSONResponse({"error": str(exc) or "请求参数不正确。"}, status_code=400)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
        return response
    return wrapped


def _client_ip(request):
    host = request.client.host if request.client else ""
    if host in {"127.0.0.1", "::1"}:
        # Nginx overwrites this header with its trusted client address.
        host = request.headers.get("X-KPOS-Client-IP", host)
    try:
        return str(ip_address(host))
    except ValueError:
        return "未知"


def _store():
    store = news_auth.StaffStore()
    if store.workspace not in {"", "th"}:
        raise AdminError(404, "总后台请从 KPOS 主站进入。")
    return store


def _session(request):
    store = _store()
    ip = _client_ip(request)
    if store.is_ip_blocked(ip):
        raise AdminError(403, "该 IP 已被封禁。")
    token = request.cookies.get(COOKIE)
    user = store.resume_session(token)
    if not user:
        raise AdminError(401, "登录已过期，请重新登录。")
    if user["role"] != "admin":
        raise AdminError(403, "此功能仅供管理员使用。")
    return store, user, token, ip


async def _body(request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise AdminError(415, "请使用 JSON 提交。")
    raw = await request.body()
    if len(raw) > 4096:
        raise AdminError(413, "提交内容太长。")
    try:
        body = json.loads(raw)
    except (UnicodeError, ValueError):
        raise AdminError(400, "请求内容格式不正确。") from None
    if not isinstance(body, dict):
        raise AdminError(400, "请求内容格式不正确。")
    return body


def _workspaces(store):
    if store.workspace == "th" and kpos_workspaces.enabled():
        return [{"id": key, "name": name, "prefix": prefix}
                for key, (name, prefix) in WORKSPACES.items()]
    return [{"id": store.workspace or "th", "name": WORKSPACES["th"][0], "prefix": store.code_prefix}]


def _profile(store, user):
    return {"name": user["name"], "workspaces": _workspaces(store)}


@_endpoint
async def login(request):
    body = await _body(request)
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str) or not 1 <= len(username) <= 32 or not 1 <= len(password) <= 128:
        raise AdminError(400, "请输入管理员账号和密码。")

    def authenticate():
        store = _store()
        ip = _client_ip(request)
        user = store.authenticate_admin(username.strip(), password, ip)
        if user["role"] != "admin":
            raise AdminError(403, "此功能仅供管理员使用。")
        token = store.create_session(user["employee_id"], ip, SESSION_SECONDS)
        store.end_session(request.cookies.get(COOKIE))
        return _profile(store, user), token

    profile, token = await run_in_threadpool(authenticate)
    response = JSONResponse(profile)
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path=PREFIX,
                        secure=True, httponly=True, samesite="strict")
    return response


@_endpoint
async def logout(request):
    await _body(request)
    await run_in_threadpool(lambda: _store().end_session(request.cookies.get(COOKIE)))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, path=PREFIX, secure=True, httponly=True, samesite="strict")
    return response


@_endpoint
async def me(request):
    store, user, _, _ = await run_in_threadpool(_session, request)
    return JSONResponse(_profile(store, user))


def _read_record(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _job_staff_code(folder):
    owner = folder / "news-owner"
    try:
        if owner.is_symlink():
            return None
        with owner.open("r", encoding="utf-8") as handle:
            code = handle.read(32).strip().upper()
    except (OSError, UnicodeError):
        return None
    match = re.fullmatch(r"(?:MK-)?([0-9]{5})[0-9]{2}", code)
    return f"MK-{match[1]}••" if match else None


def _recent_jobs():
    root = paths.runtime_root() / "storage" / "tasks"
    if not root.is_dir():
        return []
    recent = []
    for folder in root.iterdir():
        try:
            if str(UUID(folder.name)) != folder.name or folder.is_symlink():
                continue
            request_file = folder / "news-job-request.json"
            recent.append((request_file.stat().st_mtime, folder, request_file))
        except (OSError, ValueError):
            continue
    rows = []
    for created, folder, request_file in sorted(recent, reverse=True)[:100]:
        job = _read_record(request_file)
        status = _read_record(folder / "news-job-status.json") or _read_record(folder / "recovery-status.json")
        title = str(status.get("video_subject") or job.get("video_subject") or "剪辑任务")
        if title.startswith(("http://", "https://")):
            title = "链接剪辑"
        state = {1: "done", -1: "failed", 4: "running"}.get(status.get("state"), "未知")
        if status.get("cancelled"):
            state = "cancelled"
        elif state == "running" and status.get("news_phase") == "任务已提交，等待开始…":
            state = "queued"
        rows.append({"id": folder.name, "title": title[:200], "status": state,
                     "kind": "upload" if job.get("news_manual_upload") else "deep" if job.get("news_deep") else "quick",
                     "staffCode": _job_staff_code(folder),
                     "createdAt": datetime.fromtimestamp(created, timezone.utc).isoformat()})
    return rows


def workspace_operation(store, actor, operation, fields):
    """Run in the country that owns the staff database and job records."""
    user = store.get_user(actor)
    if not user or user["role"] != "admin":
        raise PermissionError("此功能仅供管理员使用。")
    if operation == "accounts":
        result = {"staff": store.staff_for_admin(actor)}
        if store.workspace in {"", "th", "vn"}:
            from app.services import mobile_api, mobile_works

            result["works_sharers"] = mobile_works.sharers(
                mobile_api._tasks_root(), (row["employee_id"] for row in result["staff"])
            )
        return result
    if operation == "works_sharing" and store.workspace in {"", "th", "vn"}:
        from app.services import mobile_api, mobile_works

        code, enabled = fields.get("employee_id"), fields.get("enabled")
        if type(enabled) is not bool or not any(row["employee_id"] == code for row in store.staff_for_admin(actor)):
            raise ValueError("无效的工号或分享权限。")
        mobile_works.update_sharer(mobile_api._tasks_root(), code, enabled)
        return {"ok": True}
    if operation == "create":
        return {"account": store.create_staff(actor, fields["name"],
                    employee_id=fields["employee_id"], validity_hours=fields["validity_hours"])}
    if operation == "staff_action":
        store.staff_session_action(actor, fields["employee_id"], fields["staff_action"])
    elif operation == "audit":
        return {"records": store.login_records(actor)}
    elif operation == "ip_list":
        return {"items": store.blocked_ips(actor)}
    elif operation == "ip_block":
        store.block_ip(actor, fields["address"], fields["reason"], current_ip=fields["request_ip"])
    elif operation == "ip_unblock":
        store.unblock_ip(actor, fields["address"])
    elif operation == "jobs":
        return {"items": _recent_jobs()}
    else:
        raise ValueError("无效的管理操作。")
    return {"ok": True}


def _mask(code):
    if re.fullmatch(r"MK-[0-9]{7}", code, flags=re.IGNORECASE):
        return code[:5].upper() + "•••••"
    return "管理员" if code == "mika" else "••••"


def _staff_key(token, code):
    return hmac.digest(token.encode(), code.encode(), "sha256").hex()


def _manage(request, body=None):
    store, actor, token, ip = _session(request)
    country = request.path_params["country"]
    workspace = next((row for row in _workspaces(store) if row["id"] == country), None)
    if not workspace:
        raise AdminError(404, "工作区不存在。")
    operation = request.path_params["operation"]

    def run(command, **fields):
        if country == (store.workspace or "th"):
            return workspace_operation(store, actor["employee_id"], command, fields)
        return kpos_workspaces.manage_staff(store, token, country, ip, command, **fields)

    if operation == "accounts" and body is None:
        result = run("accounts")
        permissions = set(result.get("works_sharers", ()))
        return {"items": [
            {"id": _staff_key(token, row["employee_id"]), "code": _mask(row["employee_id"]),
             "name": row["name"], "active": bool(row["active"]),
             "expired": store.is_expired(row), "expiresAt": row["expires_at"], "lastLogin": row["last_login"],
             **({"canShareWorks": row["employee_id"] in permissions} if "works_sharers" in result else {})}
            for row in result["staff"]
        ]}
    if operation == "accounts" and body is not None:
        name = body.get("name", "")
        code = body.get("code", "")
        validity = body.get("validityHours")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not isinstance(code, str):
            raise AdminError(400, "请输入员工姓名和有效工号。")
        code = code.strip()
        if code and not re.fullmatch(workspace["prefix"] + r"[0-9]{%d}" % (7 - len(workspace["prefix"])), code):
            raise AdminError(400, f"请输入以 {workspace['prefix']} 开头的 7 位数字。")
        if validity is not None and (type(validity) is not int or validity not in {1, 24}):
            raise AdminError(400, "有效期请选择长期、1 小时或 24 小时。")
        account = run("create", name=name.strip(), employee_id=code or None, validity_hours=validity)["account"]
        return {"fullCode": account["employee_id"], "name": account["name"]}
    if operation == "staff-code" and body is not None:
        handle = body.get("id")
        if not isinstance(handle, str) or not re.fullmatch(r"[0-9a-f]{64}", handle):
            raise AdminError(400, "无效的工号记录。")
        for row in run("accounts")["staff"]:
            code = row["employee_id"]
            if hmac.compare_digest(handle, _staff_key(token, code)):
                return {"fullCode": code}
        raise AdminError(404, "工号不存在，请刷新列表。")
    if operation == "staff-action" and body is not None:
        handle, action = body.get("id"), body.get("action")
        if not isinstance(handle, str) or not re.fullmatch(r"[0-9a-f]{64}", handle) or action not in ("kick", "disable", "enable"):
            raise AdminError(400, "无效的工号操作。")
        for row in run("accounts")["staff"]:
            if hmac.compare_digest(handle, _staff_key(token, row["employee_id"])):
                return run("staff_action", employee_id=row["employee_id"], staff_action=action)
        raise AdminError(404, "工号不存在，请刷新列表。")
    if country in {"th", "vn"} and operation == "works-sharing" and body is not None:
        handle, enabled = body.get("id"), body.get("enabled")
        if not isinstance(handle, str) or not re.fullmatch(r"[0-9a-f]{64}", handle) or type(enabled) is not bool:
            raise AdminError(400, "无效的工号或分享权限。")
        result = run("accounts")
        if "works_sharers" not in result:
            raise AdminError(404, "这个工作区尚未开放作品分享权限。")
        for row in result["staff"]:
            code = row["employee_id"]
            if hmac.compare_digest(handle, _staff_key(token, code)):
                return run("works_sharing", employee_id=code, enabled=enabled)
        raise AdminError(404, "工号不存在，请刷新列表。")
    if operation == "audit" and body is None:
        return {"items": [{"code": _mask(row["employee_id"]), "ip": row["ip"],
                           "event": row["event"], "time": row["created_at"]}
                          for row in run("audit")["records"]]}
    if operation == "ips" and body is None:
        return run("ip_list")
    if operation == "ips" and body is not None:
        address, reason, action = body.get("address"), body.get("reason", ""), body.get("action")
        if not isinstance(address, str) or not isinstance(reason, str) or action not in ("block", "unblock"):
            raise AdminError(400, "无效的 IP 操作。")
        try:
            address = str(ip_address(address.strip()))
        except ValueError:
            raise AdminError(400, "请输入有效的 IP 地址。") from None
        return run("ip_block" if action == "block" else "ip_unblock",
                   address=address, reason=reason[:200], request_ip=ip)
    if operation == "jobs" and body is None:
        return run("jobs")
    raise AdminError(404, "找不到此管理操作。")


@_endpoint
async def manage(request):
    body = await _body(request) if request.method == "POST" else None
    return JSONResponse(await run_in_threadpool(_manage, request, body))


@_endpoint
async def thai_claude_triage(request):
    await run_in_threadpool(_session, request)
    if request.method == "GET":
        return JSONResponse(await run_in_threadpool(kpos_claude_triage.status))
    if request.headers.get("origin") != "https://kpos.com":
        raise AdminError(403, "请从 KPOS 正式后台保存分拣配置。")
    body = await _body(request)
    return JSONResponse(await run_in_threadpool(kpos_claude_triage.save, body.get("apiKey")))


@_endpoint
async def thai_brave_images(request):
    from app.services import brave_image_search

    await run_in_threadpool(_session, request)
    try:
        if request.method == "GET":
            return JSONResponse(await run_in_threadpool(brave_image_search.status))
        if request.headers.get("origin") != "https://kpos.com":
            raise AdminError(403, "请从 KPOS 正式后台保存 Brave 图片搜索配置。")
        body = await _body(request)
        return JSONResponse(await run_in_threadpool(brave_image_search.save, body.get("apiKey")))
    except brave_image_search.SearchError as exc:
        raise AdminError(exc.status, str(exc)) from None


routes = [
    Route(PREFIX + "/auth/login", login, methods=["POST"]),
    Route(PREFIX + "/auth/logout", logout, methods=["POST"]),
    Route(PREFIX + "/me", me, methods=["GET"]),
    Route(PREFIX + "/news-brain/claude", thai_claude_triage, methods=["GET", "POST"]),
    Route(PREFIX + "/news-brain/brave-images", thai_brave_images, methods=["GET", "POST"]),
    Route(PREFIX + "/workspaces/{country}/{operation}", manage, methods=["GET", "POST"]),
]
