"""Expose KPOS's reviewed news editing flow to the Thai employee web app."""

import os
from threading import Lock

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from app.services import mobile_api as api

_PREFIX = f"{api.PREFIX}/tools/web-workflow"
_submit_lock = Lock()


def configured():
    return os.environ.get("KPOS_WORKSPACE") == "th" and os.environ.get("KPOS_EDITOR_TOOLS") == "1"


async def _owner(request):
    from app.services.mobile_editor_tools import _editor

    owner = await _editor(request)
    if not configured():
        raise api.ApiError("当前工作区未开放 Web 工作流。", 404)
    return owner


def _record(identity, owner):
    from app.services.news_material_review import get_review

    row = get_review(identity, owner)
    if not row or not (row.get("web_workflow") or row.get("approved_script")):
        raise api.ApiError("查找记录不存在或已过期。", 404)
    return row


def _public(row):
    from app.services.news_material_review import automatic_selection

    mode, selection = None, []
    if row["status"] == "ready" and any(item["review"] == "same_event" for item in row["candidates"]):
        mode, selection = automatic_selection(row)
    selected = {item["id"]: item for item in selection}
    assets = []
    for item in row["candidates"]:
        asset = {key: item[key] for key in ("id", "kind", "title", "platform", "source_url", "review",
                                              "reason", "evidence", "date") if key in item}
        asset["selected"] = selected.get(item["id"])
        if item.get("poster"):
            asset["poster_path"] = f"/tools/web-workflow/{row['id']}/assets/{item['id']}"
        assets.append(asset)
    return {
        "id": row["id"], "status": row["status"], "phase": row["phase"], "progress": row["percent"],
        "script": row["script"], "clues": row["clues"], "event_date": row["event_date"],
        "queries": row.get("queries", {}), "assets": assets, "mode": mode,
        "excluded": row.get("excluded", 0), "unreadable": row.get("unreadable", 0),
        "sources": [{key: source[key] for key in ("title", "url", "date")} for source in row.get("background_sources", [])],
        "task_id": row.get("generation_task_id"),
    }


def _event_input(event_id, clues):
    from app.services import news_brain

    def load(db):
        event = news_brain.event(db, event_id)
        if not event:
            raise api.ApiError("没有找到这件事。", 404)
        if event.get("merged_into"):
            raise api.ApiError("这件事已合并，请从新闻词云重新打开。", 409)
        sources = news_brain.sources(db, event_id, limit=6)
        return event, sources

    try:
        (event, sources), _ = news_brain.read(load)
    except news_brain.Unavailable as exc:
        raise api.ApiError("事件库暂时未准备好，请稍后再试。", 503) from exc
    brief = "\n".join(filter(None, (event["title"], event.get("summary"))))[:1800]
    links = [item["url"] for item in event.get("outputs", [])[:2] if item.get("url")]
    links.extend(item["url"] for item in sources if item.get("url") and item.get("state") != "filtered")
    lines = [clues] if clues else []
    for link in dict.fromkeys(links):
        if news_brain.public_url(link) and len("\n".join([*lines, link])) <= 1000:
            lines.append(link)
    return brief, "\n".join(lines)


@api._endpoint
async def start(request):
    from app.services import news_material_review as review

    owner = await _owner(request)
    body = await api._json(request)
    script, clues, day = (body.get(key, "") for key in ("script", "clues", "event_date"))
    if not all(isinstance(value, str) for value in (script, clues, day)):
        raise ValueError("请检查口播、线索和事件日期。")
    event_id = body.get("event_id")

    def begin():
        if event_id is None:
            return review.start_search(script, owner, day, clues=clues, approved_script=True, web_workflow=True)
        if type(event_id) is not int or not 1 <= event_id <= 9_007_199_254_740_991:
            raise ValueError("事件编号无效。")
        brief, references = _event_input(event_id, review.clue_text(clues))
        return review.start_search(brief, owner, day, clues=references, web_workflow=True)

    identity = await run_in_threadpool(begin)
    return JSONResponse({"id": identity}, status_code=202)


@api._endpoint
async def status(request):
    owner = await _owner(request)
    row = await run_in_threadpool(_record, request.path_params["identity"], owner)
    return JSONResponse(_public(row))


@api._endpoint
async def cancel(request):
    from app.services import news_material_review as review

    owner = await _owner(request)
    identity = request.path_params["identity"]

    def stop():
        _record(identity, owner)
        review.cancel_search(identity, owner)
        return _public(_record(identity, owner))

    return JSONResponse(await run_in_threadpool(stop))


@api._endpoint
async def poster(request):
    from app.services.news_material_review import _asset_path

    owner = await _owner(request)

    def resolve():
        row = _record(request.path_params["identity"], owner)
        poster = next((item.get("poster") for item in row["candidates"]
                       if item["id"] == request.path_params["asset"]), None)
        if poster:
            path = _asset_path(poster)
            if path.is_file():
                return path
        raise api.ApiError("素材预览不存在。", 404)

    return FileResponse(await run_in_threadpool(resolve))


@api._endpoint
async def generate(request):
    from app.services import news_material_review as review

    owner = await _owner(request)
    identity = request.path_params["identity"]
    body = await api._json(request)

    def submit():
        with _submit_lock:
            row = _record(identity, owner)
            if task_id := row.get("generation_task_id"):
                return task_id
            if row["status"] != "ready":
                raise api.ApiError("请等素材核对完成后再出片。", 409)
            if not row.get("background_sources"):
                raise api.ApiError("暂未找到可核对的报道，请补充原稿来源后重新查找。", 409)
            duration = body.get("duration")
            if type(duration) is not int or duration not in api.DURATIONS:
                raise ValueError("请选择可用的成片时长。")
            settings = api._settings(body, duration_choices=api.DURATIONS)
            settings["news_voice_delivery"] = api._requested_voice_delivery(body)
            return review.submit_automatic_generation(row, {"owner": owner, "settings": settings})

    task_id = await run_in_threadpool(submit)
    return JSONResponse({"task_id": task_id}, status_code=201)


routes = [
    Route(_PREFIX, start, methods=["POST"]),
    Route(_PREFIX + "/{identity}", status, methods=["GET"]),
    Route(_PREFIX + "/{identity}/cancel", cancel, methods=["POST"]),
    Route(_PREFIX + "/{identity}/generate", generate, methods=["POST"]),
    Route(_PREFIX + "/{identity}/assets/{asset}", poster, methods=["GET"]),
]
