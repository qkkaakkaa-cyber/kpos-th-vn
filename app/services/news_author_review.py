"""A newsroom author privately reviews the exact script before requesting a render."""

from datetime import datetime
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import time

from app.models import const
from app.utils import utils

DRAFT_FILE = "news-author-draft.json"


def read(folder: Path) -> dict:
    try:
        value = json.loads((folder / DRAFT_FILE).read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return {}
        value["notes"] = (value.get("style_check") or {}).get("notes", [])
        return value
    except (OSError, ValueError):
        return {}


def write(folder: Path, draft: dict) -> None:
    from app.services.task_artifacts import _write_json_atomic

    _write_json_atomic(folder / DRAFT_FILE, draft)


def assigned_owner(folder: Path) -> str:
    try:
        return (folder / "news-owner").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def task_owner(folder: Path) -> str:
    return (read(folder).get("takeover") or {}).get("owner") or assigned_owner(folder)


def public_draft(folder: Path) -> dict:
    draft = read(folder)
    draft.pop("takeover", None)
    return draft


def stage_automatic(task_id, owner, params, *, source_url, style_check=None):
    """Make a prepared clip privately editable in its assigned editor's records."""
    from app.services import news_jobs
    from app.services.task_artifacts import _write_json_atomic

    folder = news_jobs._folder(task_id)
    request = folder / "news-job-request.json"
    with news_jobs._lock:
        if (folder / "news-job-status.json").is_file() and request.is_file():
            if (folder / "news-owner").read_text().strip() != str(owner) or not read(folder).get("automatic"):
                raise ValueError("自动剪辑草稿的记录已被占用。")
            return
        folder.chmod(0o700)
        materials = []
        for index, material in enumerate(params.video_materials or []):
            original = Path(material.url)
            if not original.is_file() or original.is_symlink():
                raise FileNotFoundError("自动剪辑原素材已不可用。")
            target = folder / f"automatic-input-{index}{original.suffix}"
            if not target.is_file():
                temporary = target.with_suffix(target.suffix + ".tmp")
                temporary.unlink(missing_ok=True)
                try:
                    try:
                        os.link(original, temporary)
                    except OSError:
                        shutil.copyfile(original, temporary)
                    temporary.replace(target)
                finally:
                    temporary.unlink(missing_ok=True)
            materials.append(replace(material, url=str(target)))
        if not materials:
            raise ValueError("自动剪辑没有可用素材。")
        owner_file = folder / "news-owner"
        owner_file.write_text(str(owner), encoding="utf-8")
        owner_file.chmod(0o600)
        raw_audio = bool(params.news_subtitle_only)
        write(folder, {"title": params.video_subject, "script": params.news_manual_text or "",
                       "confirmed": False, "automatic": True, "original_audio": raw_audio,
                       "report_date": params.news_published_date,
                       **({"style_check": style_check} if style_check else {})})
        original = params.model_copy(update={"video_materials": materials, "news_author_review": True})
        _write_json_atomic(request, original.model_dump(mode="json"))
        news_jobs._save(task_id, {"state": const.TASK_STATE_AWAITING_REVIEW, "progress": 30,
                                 "video_subject": params.video_subject, "news_source_url": source_url,
                                 "automation_review_started_at": time.time(),
                                 "news_phase": "自动采集 · 待你确认稿件"})


def prepare(task_id, params, progress):
    from app.services import news, news_narration_review as review

    progress("正在提取新闻正文和发布日期…")
    minimum = max(getattr(news, "MIN_ARTICLE_IMAGES", 1), params.news_min_images)
    article = news.extract_article(params.news_source_url, full_text=minimum >= 3)
    article = news.translate_article(article, progress, full_text=minimum >= 3)
    report_date = news.narration_report_date(article.get("published_date") or datetime.now(news.NEWS_TIMEZONE).date().isoformat())
    footer = news.report_footer(report_date)
    duration = params.news_duration_seconds or 45
    source_article = {**article, "_kpos_script_style": params.news_script_style}
    if hasattr(news, "with_story_background"):
        source_article = news.with_story_background(source_article, params)
    script = params.news_fixed_narration or params.video_script
    generated = not script
    if not script:
        progress("正在撰写新闻口播…")
        script = news.draft_script(
            source_article, duration, report_date, checkpoint_dir=utils.storage_dir("news_narration_checkpoints", create=True),
            report_progress=progress, final_model_review=False, defer_review=True,
        )
    script = review.spoken_script({"script": script}, footer)
    if not script:
        raise news.NewsImportError("未生成可确认的口播稿。")
    title = news._display_news_title(source_article, script)
    style_check = {}
    if generated and review.enabled():
        progress("DeepSeek 正在检查中文社口播写法…")
        style_check = review.inspect_style(script, style=params.news_script_style)
    draft = {"title": title, "script": script, "style_check": style_check, "confirmed": False,
             "report_date": str(report_date)}
    write(Path(utils.task_dir(task_id)), draft)
    return {"state": const.TASK_STATE_AWAITING_REVIEW, "progress": 30, "video_subject": title,
            "news_phase": "稿件待作者确认"}


def confirmed_copy(draft, title, script):
    from app.services import news, news_narration_review as review

    if not isinstance(title, str) or "\n" in title.strip() or not 1 <= len(title.strip()) <= 100:
        raise ValueError("请输入100字以内的标题。")
    if draft.get("automatic"):
        if not isinstance(script, str) or script.strip() and not 10 <= len(script.strip()) <= 800:
            raise ValueError("口播需要10至800字。留空可保留原声。")
        return {**draft, "title": title.strip(), "script": script.strip(), "confirmed": True}
    if not isinstance(script, str) or not 10 <= len(script.strip()) <= 1100:
        raise ValueError("口播需要10至1100字。")
    footer = news.report_footer(draft["report_date"])
    script = review.spoken_script({"script": script}, footer)
    if not script or len(review.FOOTER.sub("", script).strip()) < 10:
        raise ValueError("请填写至少10字的正文。")
    return {**draft, "title": title.strip(), "script": script, "confirmed": True}


def takeover_clip(folder, params):
    from app.services import mobile_oneclick, news_uploaded_media

    materials = params.video_materials or []
    if len(materials) != 1:
        raise ValueError("此稿件需要一条原视频才能打开一键剪辑。")
    material = materials[0]
    path = Path(material.url)
    if (path.is_symlink() or path.resolve().parent != folder.resolve()
            or not path.is_file() or not news_uploaded_media.is_video(str(path))):
        raise ValueError("原视频已不可用。")
    try:
        return material, mobile_oneclick.probe(path)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError("无法读取这条原视频的时长和尺寸。") from exc


def takeover_render_settings(folder, original, edits, *, narration, subtitles):
    from app.services import mobile_api, news_layouts

    layout = news_layouts.request_settings(edits)
    mode = layout.get("news_layout", "newsroom")
    framing = layout.get("news_frame_fit", "contain")
    trim = edits.get("source_trim_start", 0)
    _, metadata = takeover_clip(folder, original)
    if type(trim) not in (int, float) or not 0 <= trim < metadata["duration"]:
        raise ValueError("片头裁剪时间无效。")
    changes = {"news_layout": mode, "news_frame_fit": framing, "news_subtitle_layout": mode,
               "news_subtitle_frame_fit": framing, "news_source_trim_start": trim}
    if narration:
        audio = mobile_api._settings(edits, duration_choices=None)
        for key in ("voice_name", "voice_volume", "voice_rate", "news_bgm_auto", "bgm_type",
                    "bgm_file", "bgm_volume"):
            changes[key] = audio[key]
        if not changes["bgm_volume"]:
            changes.update(news_bgm_auto=False, bgm_type="", bgm_file="")
        changes.update(news_voice_delivery=mobile_api._requested_voice_delivery(edits),
                       news_duration_seconds=mobile_api._target_duration(edits, mobile_api.UPLOAD_DURATIONS),
                       news_source_audio_volume=mobile_api._number(
                           edits.get("source_volume"), 10, 0, 400) / 100)
    else:
        changes.update(news_subtitle_cues=subtitles or [], subtitle_enabled=bool(subtitles),
                       news_bgm_auto=False, bgm_type="", bgm_file="", bgm_volume=0)
    return changes


def apply_confirmed(folder: Path, params, *, draft=None):
    if draft is None:
        draft = read(folder)
    if not draft.get("confirmed"):
        raise ValueError("请先确认口播稿。")
    if draft.get("automatic"):
        script = draft["script"]
        changes = {"news_author_review": False, "news_author_approved": True,
                   "video_subject": draft["title"], "news_manual_card_title": draft["title"],
                   "video_script": "", "news_fixed_narration": "", "news_manual_text": script,
                   "news_manual_rewrite": False, "news_manual_signoff": False}
        if script and params.news_subtitle_only:
            from app.services import mobile_api

            changes.update(news_subtitle_only=False, subtitle_enabled=True, news_subtitle_cues=[],
                           news_layout=params.news_subtitle_layout, news_frame_fit=params.news_subtitle_frame_fit,
                           voice_name=mobile_api._voices()[2],
                           voice_rate=mobile_api._voice_rate(), voice_volume=mobile_api._voice_volume())
        elif not script and not params.news_subtitle_only:
            changes.update(news_subtitle_only=True, subtitle_enabled=False, news_subtitle_cues=[],
                           news_subtitle_layout=params.news_layout, news_subtitle_frame_fit=params.news_frame_fit)
        return params.model_copy(update=changes)
    confirmed = {
        "news_author_review": False, "news_author_approved": True,
        "news_fixed_narration": draft["script"], "video_subject": draft["title"], "video_script": draft["script"],
        "news_published_date": draft["report_date"],
    }
    if params.news_manual_upload:
        # Rebuild the cover and cards from the confirmed title and the original uploads.
        confirmed.update(video_script="", news_manual_card_title=draft["title"],
                         news_manual_text=draft["script"], news_manual_rewrite=False,
                         news_manual_signoff=False, news_upload_preparation_id="")
    return params.model_copy(update=confirmed)
