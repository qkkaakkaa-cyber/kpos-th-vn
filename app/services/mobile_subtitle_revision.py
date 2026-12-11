"""Reopen and regenerate reviewed subtitles without recognizing the audio again."""
from pathlib import Path

from app.services import mobile_subtitles, news_layouts


def materials(params):
    if not params.get("news_subtitle_only"):
        raise ValueError("这条记录不是字幕成片。")
    rows = params.get("video_materials") or []
    if not rows or not all(Path(row.get("url") or "").is_file() for row in rows):
        raise ValueError("原视频已清理，请回到手工剪辑重新选择视频。")
    return rows


def review(params):
    from app.services import material_upload

    if not params.get("news_subtitle_only"):
        raise ValueError("这条记录不是字幕成片。")
    sources = params.get("video_materials") or []
    cues = params.get("news_subtitle_cues") or []
    if not cues and params.get("subtitle_enabled") is not False:
        raise ValueError("这条记录没有可修改的字幕，请重新识别字幕。")
    # Subtitle text remains editable even when an old source cannot be previewed.
    # Export and media endpoints still require the original through materials().
    clips = []
    for index, source in enumerate(sources):
        path = Path(source.get("url") or "")
        available = path.is_file()
        metadata = {"duration": max((float(row.get("end") or 0) for row in cues
                                     if row.get("clip") == index), default=0), "width": 0, "height": 0}
        size = 0
        if available:
            try:
                size = path.stat().st_size
                metadata = material_upload.mobile_video_metadata(str(path))
            except (OSError, ValueError):
                available = False
        clips.append({"bytes": size, **metadata, "source_available": available})
    return {
        "title": params.get("video_subject") or "",
        "layout": params.get("news_subtitle_layout") or "newsroom",
        "frame_fit": params.get("news_subtitle_frame_fit") or "contain",
        "subtitle_enabled": params.get("subtitle_enabled") is not False,
        "cues": [{key: row.get(key) for key in ("id", "clip", "start", "end", "original", "text")}
                 | {"needs_review": bool(row.get("needs_review"))} for row in cues],
        "materials": clips,
    }


def overrides(params, settings):
    materials(params)
    if not isinstance(settings, dict):
        raise ValueError("请先修改并确认标题和字幕。")
    title = settings.get("title")
    if not isinstance(title, str) or len(title.strip()) > 100:
        raise ValueError("标题最多 100 字。")
    layout = news_layouts.request_settings(settings)
    enabled = settings.get("subtitle_enabled", True)
    cues = mobile_subtitles.approve({"state": "ready", "cues": params.get("news_subtitle_cues") or []},
                                    settings.get("subtitles"), enabled=enabled)
    return {"video_subject": title.strip() or "现场视频", "news_subtitle_cues": cues, "subtitle_enabled": enabled,
            "news_subtitle_layout": layout.get("news_layout", "newsroom"),
            "news_subtitle_frame_fit": layout.get("news_frame_fit", "contain")}
