"""Inspect or edit the saved shots of an employee's completed deep video."""

from datetime import datetime
import hashlib
from io import BytesIO
from pathlib import Path
import re

from PIL import Image, ImageOps
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.services import mobile_api as api
from app.utils import utils


def _key(value):
    # Keep the IDs used by the mobile client and older builds.
    return hashlib.sha1(str(value).encode()).hexdigest()[:16]


def _storage_file(value, root=None):
    try:
        path = Path(str(value)).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    parent = Path(root or utils.storage_dir()).resolve()
    return path if path.is_file() and parent in path.parents else None


def _photo(material):
    frame = _storage_file(material.get("url"))
    original = (material.get("source_info") or {}).get("original_photo")
    return (_storage_file(original) if original else None) or (
        _storage_file(frame.with_suffix(".photo.png")) if frame else None
    ) or frame


def _weight(material):
    return api._number((material.get("source_info") or {}).get("weight"), 1, 1, 100_000)


def _saved_shots(folder):
    from app.services.news_local_delivery import receipt, retention_info

    if not (folder / "final-1.mp4").is_file() and not (receipt(folder) or retention_info(folder).get("server_video_deleted")):
        raise api.ApiError("视频生成完成后才能换画面。", 409)
    params = api._read_json(folder / "script.json").get("params") or {}
    materials = params.get("video_materials") or []
    if not params.get("news_deep"):
        raise api.ApiError("只有深度解析视频可以换画面。", 409)
    if not materials:
        raise api.ApiError("这条视频没有保存画面。", 409)
    return dict(params), materials


def _list(folder):
    try:
        _, materials = _saved_shots(folder)
    except api.ApiError as exc:
        return {"editable": False, "reason": str(exc), "items": []}
    items = {}
    editable = True
    for material in materials:
        value = material.get("url")
        key = _key(value)
        info = material.get("source_info") or {}
        frame_exists = _storage_file(value) is not None
        video_exists = info.get("kind") != "video" or _storage_file(info.get("file")) is not None
        editable = editable and frame_exists and video_exists
        if key not in items:
            route = f"/jobs/{folder.name}/visuals/{key}"
            items[key] = {"key": key, "kind": "video" if info.get("kind") == "video" else "card" if info.get("still") else "photo",
                          "frame": route + "/frame", "photo": route + "/photo",
                          "exists": frame_exists, "uses": 0, "weight": 0}
        items[key]["uses"] += 1
        items[key]["weight"] += _weight(material)
    for row in items.values():
        row["seconds"] = max(1, round(row.pop("weight") / api.CHARS_PER_SECOND))
    return {"editable": editable, "reason": "" if editable else "部分画面已清理，请回到新闻重新生成。",
            "items": list(items.values())}


def _image(folder, key, variant):
    _, materials = _saved_shots(folder)
    shot = next((item for item in materials if _key(item.get("url")) == key), None)
    path = (_photo(shot) if variant == "photo" else _storage_file(shot.get("url"))) if shot else None
    if not path:
        raise api.ApiError("画面不存在或已清理。", 404)
    output = BytesIO()
    try:
        with Image.open(path) as image:
            picture = ImageOps.exif_transpose(image).convert("RGB")
            picture.thumbnail((540, 960) if variant == "frame" else (2048, 2048))
            picture.save(output, format="JPEG", quality=88)
    except (OSError, Image.DecompressionBombError):
        raise api.ApiError("此画面无法预览。", 404) from None
    return Response(output.getvalue(), media_type="image/jpeg")


def _replacement(change, user):
    upload, picture = change.get("upload"), change.get("picture")
    if upload and not picture:
        source = api._uploaded_materials([str(upload)], user)[0]["url"]
        path = _storage_file(source)
    elif picture and not upload:
        from app.services.mobile_tuwen import _record_root, picture_path

        match = re.fullmatch(r"/tuwen/files/([0-9a-f]{24})", str(picture))
        if not match:
            raise api.ApiError("请选择一张有效的配图。")
        source = picture_path(match[1], user["employee_id"])
        path = _storage_file(source) or _storage_file(source, _record_root())
    else:
        raise api.ApiError("每个画面只能选择一个替换素材。")
    from app.services.news_uploaded_media import IMAGE_EXTENSIONS

    if not path or path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise api.ApiError("换画面只能使用有效的图片。")
    return path


def _update(folder, body, user):
    params, materials = _saved_shots(folder)
    changes = body.get("changes", [])
    if not isinstance(changes, list) or len(changes) > 100:
        raise api.ApiError("画面改动格式不正确。")
    keys = {_key(material.get("url")) for material in materials}
    edits = {}
    for change in changes:
        if not isinstance(change, dict) or not isinstance(change.get("key"), str):
            raise api.ApiError("画面改动格式不正确。")
        key, action = change["key"], change.get("action")
        if key not in keys or key in edits or action not in ("remove", "replace"):
            raise api.ApiError("请刷新画面后重新选择。")
        edits[key] = (action, _replacement(change, user) if action == "replace" else None)
    segments = body.get("segments")
    if segments is not None:
        if not isinstance(segments, list) or not all(isinstance(part, str) for part in segments):
            raise api.ApiError("文案格式不正确。")
        text = re.sub(r"\s*\n\s*", "", "".join(segments)).strip()
        if not 20 <= len(text) <= api.MAX_SCRIPT_CHARS:
            raise api.ApiError(f"文案需要20到{api.MAX_SCRIPT_CHARS}字。")
        params["video_script"] = text
    elif not edits:
        raise api.ApiError("没有改动。")

    from app.services import news, news_deep

    title = news._card_title(str(params.get("video_subject") or ""), str(params.get("video_script") or ""))
    report_date = params.get("news_published_date") or datetime.now(api.BANGKOK).date().isoformat()
    sources = list(dict.fromkeys(str(path) for _, path in edits.values() if path))
    cards = {}
    if sources:
        try:
            rendered = news.prepare_cards({"title": title, "tag": news_deep.tag_of(params)}, sources, report_date)
            for source, card in zip(sources, rendered):
                original = Path(card["url"]).with_suffix(".photo.png")
                with Image.open(source) as image:
                    photo = ImageOps.exif_transpose(image).convert("RGB")
                    photo.thumbnail((2048, 2048))
                    photo.save(original)
                cards[source] = {**card, "source_info": {
                    "deep_asset": True, "kind": "image", "still": False, "original_photo": str(original),
                }}
        except (OSError, Image.DecompressionBombError):
            raise api.ApiError("替换图片无法读取，请重新上传。") from None
    shots, carried = [], 0.0
    for material in materials:
        action, replacement = edits.get(_key(material.get("url")), (None, None))
        weight = _weight(material)
        if action == "remove":
            if shots:
                shots[-1]["source_info"]["weight"] += weight
            else:
                carried += weight
            continue
        if replacement:
            shot = dict(cards[str(replacement)])
            info = shot["source_info"]
        else:
            shot = dict(material)
            info = dict(material.get("source_info") or {})
            if not _storage_file(shot.get("url")) or (info.get("kind") == "video" and not _storage_file(info.get("file"))):
                raise api.ApiError("保留的画面已清理，请换图或移除。", 409)
        shot["source_info"] = {**info, "weight": weight + carried}
        carried = 0.0
        shots.append(shot)
    if not shots:
        raise api.ApiError("至少要保留一个画面。")
    if shots[0]["source_info"].get("original_photo"):
        first = _photo(shots[0])
        if first:
            params["news_cover_image"] = news.cover_or_none(title, [str(first)], tag=news_deep.tag_of(params))
    params["video_materials"] = shots
    params.update(api._regeneration_overrides(body, params))
    return api._submit(api._video_params()(**params), user)


@api._endpoint
async def visuals(request):
    user = await api._user(request)
    return JSONResponse(await run_in_threadpool(lambda: _list(api._owned_folder(request.path_params["task_id"], user))))


@api._endpoint
async def visual_file(request):
    user = await api._user(request)
    key, variant = request.path_params["key"], request.path_params["variant"]
    if not re.fullmatch(r"[0-9a-f]{16}", key) or variant not in {"frame", "photo"}:
        raise api.ApiError("画面不存在。", 404)
    return await run_in_threadpool(lambda: _image(api._owned_folder(request.path_params["task_id"], user), key, variant))


@api._endpoint
async def revisuals(request):
    user = await api._user(request)
    body = await api._json(request)
    result = await run_in_threadpool(lambda: _update(api._owned_folder(request.path_params["task_id"], user), body, user))
    return JSONResponse(result, status_code=201)


BASE = f"{api.PREFIX}/jobs/{{task_id}}"
routes = [
    Route(f"{BASE}/visuals", visuals, methods=["GET"]),
    Route(f"{BASE}/visuals/{{key}}/{{variant}}", visual_file, methods=["GET"]),
    Route(f"{BASE}/revisuals", revisuals, methods=["POST"]),
]
