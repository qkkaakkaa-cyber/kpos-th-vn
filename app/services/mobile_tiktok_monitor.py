"""Authenticated Thai workspace access to the shared TikTok material inbox."""
import os

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from app.services import mobile_api as api, mobile_download, tiktok_monitor as monitor


async def _viewer(request, manage=False):
    await mobile_download.owner_for(request)
    user = await api._user(request)
    if os.environ.get("KPOS_WORKSPACE") != "th" or user.get("workspace") not in {None, "", "th"}:
        raise api.ApiError("当前工作区未开放自动采集。", 404)
    if manage and user.get("role") != "admin":
        raise api.ApiError("只有管理员可以管理采集账号。", 403)
    return user


@api._endpoint
async def status(request):
    user = await _viewer(request)
    from app.services import mobile_oneclick

    data = await run_in_threadpool(lambda: monitor.Store().status())
    return JSONResponse({**data, "can_manage": user.get("role") == "admin", "can_create": mobile_oneclick.configured()})


@api._endpoint
async def configure(request):
    await _viewer(request, True)
    body = await api._json(request)
    handle = monitor.account(body.get("url"))
    enabled = body.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("启用状态不正确。")

    def update():
        store = monitor.Store()
        store.register(monitor.profile_url(handle))
        with store.db() as db:
            db.execute("UPDATE sources SET enabled=?,next_poll=0 WHERE handle=?", (int(enabled), handle))
        return {"handle": handle, "enabled": enabled}

    return JSONResponse(await run_in_threadpool(update))


@api._endpoint
async def file(request):
    await _viewer(request)
    vid = request.path_params["video_id"]

    def resolve():
        store = monitor.Store()
        path = store.file(vid)
        with store.db() as db:
            row = db.execute("SELECT state,completed,bytes FROM items WHERE id=?", (vid,)).fetchone()
        if (not row or row["state"] != "ready" or (row["completed"] or 0) + monitor.KEEP <= monitor.time.time()
                or not path.is_file() or path.stat().st_size != row["bytes"]):
            raise api.ApiError("素材未下载完成或已过期，原始链接仍保留。", 404)
        return path

    path = await run_in_threadpool(resolve)
    return FileResponse(path, filename=f"TikTok-{vid}.mp4", media_type="video/mp4")


@api._endpoint
async def oneclick(request):
    user = await _viewer(request)
    from app.services import mobile_editor_tools as tools, mobile_oneclick, news_script_styles as styles

    await tools._editor(request)
    body = await api._json(request)
    vid = request.path_params["video_id"]

    def resolve():
        store = monitor.Store()
        path = store.file(vid)
        with store.db() as db:
            row = db.execute("SELECT url,handle,state,completed,bytes FROM items WHERE id=?", (vid,)).fetchone()
        if (not row or row["state"] != "ready" or (row["completed"] or 0) + monitor.KEEP <= monitor.time.time()
                or not path.is_file() or path.stat().st_size != row["bytes"]):
            raise api.ApiError("请先完成该视频的采集下载，再开始一键剪辑。", 409)
        return row["url"], row["handle"] != monitor.MILITARY_SOURCE

    url, allow_short_source = await run_in_threadpool(resolve)
    return tools._enqueue(user["employee_id"], "oneclick",
                          {"url": url, "owner": user["employee_id"], "style": styles.normalize(body.get("style")),
                           "caption_only": True, "allow_short_source": allow_short_source}, mobile_oneclick._recognise)


routes = [
    Route(f"{api.PREFIX}/tools/tiktok-monitor", status, methods=["GET"]),
    Route(f"{api.PREFIX}/tools/tiktok-monitor", configure, methods=["POST"]),
    Route(f"{api.PREFIX}/tools/tiktok-monitor/{{video_id}}/file", file, methods=["GET"]),
    Route(f"{api.PREFIX}/tools/tiktok-monitor/{{video_id}}/oneclick", oneclick, methods=["POST"]),
]
