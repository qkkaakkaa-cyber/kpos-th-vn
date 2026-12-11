"""Internal session exchange between country workers behind the KPOS domain."""

from datetime import datetime, timezone
import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.services import news_auth


_PEER_PORTS = {"th": 18502, "vn": 18501, "my": 18503}
_COUNTRIES = {"66": "th", "84": "vn", "60": "my"}
_EXCHANGE_PATH = "/_kpos/internal/session"
_PROOF_HEADER = "X-Kpos-Session-Key"
_SESSION_TTLS = {43200, 2592000}


class WorkspaceLoginError(news_auth.LoginError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def enabled():
    return bool(os.environ.get("KPOS_SESSION_KEY_FILE"))


def is_kpos_host(host):
    return host in {"kpos.com", "www.kpos.com"}


def employee_country(code):
    match = re.fullmatch(r"(?:MK-)?([0-9]{2})[0-9]{5}", code.strip().upper())
    return _COUNTRIES.get(match[1]) if match else None


def cookie_name(workspace):
    return f"mk_news_session_{workspace}" if workspace in {"vn", "my"} else "mk_news_session"


def public_profile(workspace):
    country = workspace or "th"
    features = {
        "th": ["quick", "deep", "tuwen", "upload"],
        "vn": ["quick", "deep", "tuwen", "upload"],
        "my": ["quick", "deep", "tuwen", "upload"],
    }
    return {"workspace": country, "features": features[country]}


def _proof():
    return Path(os.environ["KPOS_SESSION_KEY_FILE"]).read_text(encoding="ascii").strip()


def _exchange(country, action, ip, **fields):
    if country not in _PEER_PORTS:
        raise WorkspaceLoginError("该国家的工作区尚未开放。")
    connection = HTTPConnection("127.0.0.1", _PEER_PORTS[country], timeout=5)
    try:
        connection.request(
            "POST", _EXCHANGE_PATH, json.dumps(dict(action=action, ip=ip, **fields)),
            {"Content-Type": "application/json", _PROOF_HEADER: _proof()},
        )
        response = connection.getresponse()
        data = json.loads(response.read())
    except (OSError, HTTPException, ValueError, KeyError) as exc:
        raise WorkspaceLoginError("工作区暂时无法连接，请稍后重试。") from exc
    finally:
        connection.close()
    if response.status != 200:
        raise WorkspaceLoginError(data.get("error", "工作区暂时无法连接，请稍后重试。"), response.status)
    return data


def employee_session(country, code, ip, seconds):
    return _exchange(country, "employee", ip, code=code, seconds=seconds)


def admin_session(store, token, country, ip, seconds):
    actor = store.resume_session(token)
    if (store.workspace != "th" or country != "vn" or not actor
            or actor["role"] != "admin" or store.is_ip_blocked(ip)):
        raise WorkspaceLoginError("请重新登录总后台。")
    remaining = int((datetime.fromisoformat(actor["session_expires_at"]) - datetime.now(timezone.utc)).total_seconds())
    if remaining <= 0:
        raise WorkspaceLoginError("请重新登录总后台。")
    return _exchange(country, "admin", ip, seconds=min(seconds, remaining))


def revoke_session(country, token, ip):
    _exchange(country, "logout", ip, token=token)


def manage_staff(store, token, country, ip, operation, **fields):
    actor = store.resume_session(token)
    if (store.workspace != "th" or country not in {"vn", "my"} or not actor or actor["role"] != "admin"
            or store.is_ip_blocked(ip)):
        raise WorkspaceLoginError("请重新登录总后台。")
    return _exchange(country, "staff_admin", ip, operation=operation, **fields)


def manage_vietnam_staff(store, token, ip, operation, **fields):
    return manage_staff(store, token, "vn", ip, operation, **fields)


def _manage_staff(store, body):
    if store.workspace not in {"vn", "my"}:
        raise ValueError("无效的工号管理请求。")
    actor = "mika"
    operation = body["operation"]
    if operation == "list":
        return {"staff": store.list_staff(actor), "records": store.login_records(actor)}
    if operation == "create":
        return {"account": store.create_staff(
            actor, body["name"], employee_id=body["employee_id"],
            validity_hours=body["validity_hours"],
        )}
    if operation == "delete":
        store.delete_staff(actor, body["employee_id"])
        return {"ok": True}
    if operation in {"accounts", "staff_action", "audit", "ip_list", "ip_block", "ip_unblock", "jobs", "works_sharing"}:
        from app.services.kpos_admin import workspace_operation

        return workspace_operation(store, actor, operation, body)
    raise ValueError("无效的工号管理操作。")


def _make_session(body):
    store = news_auth.StaffStore()
    ip = body["ip"]
    if body["action"] == "logout":
        store.end_session(body["token"])
        return {"ok": True}
    if store.is_ip_blocked(ip):
        raise WorkspaceLoginError("该IP已被封禁，请联系管理员。")
    if body["action"] == "staff_admin":
        return _manage_staff(store, body)
    seconds = body["seconds"]
    if body["action"] == "employee" and type(seconds) is int and seconds in _SESSION_TTLS:
        user = store.authenticate_staff(body["code"], ip)
    elif (body["action"] == "admin" and store.workspace == "vn"
          and type(seconds) is int and 0 < seconds <= 43200):
        user = store.get_user("mika")
        if not user or user["role"] != "admin":
            raise WorkspaceLoginError("该工作区的管理员尚未启用。")
    else:
        raise ValueError("无效的登录方式。")
    token = store.create_session(user["employee_id"], ip, seconds)
    return {"token": token, "user": user, "expires_in": seconds}


async def internal_session(request):
    headers = {"Cache-Control": "private, no-store"}
    proof = _proof() if enabled() else ""
    if (not enabled() or not request.client or request.client.host != "127.0.0.1"
            or len(proof) != 64
            or not hmac.compare_digest(request.headers.get(_PROOF_HEADER, "").encode(), proof.encode())):
        return JSONResponse({"error": "找不到此接口。"}, status_code=404, headers=headers)
    try:
        body = await request.json()
        result = await run_in_threadpool(_make_session, body)
    except (news_auth.LoginError, WorkspaceLoginError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=401, headers=headers)
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403, headers=headers)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400, headers=headers)
    except (KeyError, TypeError):
        return JSONResponse({"error": "登录参数不正确。"}, status_code=400, headers=headers)
    return JSONResponse(result, headers=headers)


routes = [Route(_EXCHANGE_PATH, internal_session, methods=["POST"])]
