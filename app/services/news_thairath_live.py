"""Select and prepare on-location Thairath footage for internal review."""

import base64
import io
import json
from pathlib import Path
import re
import subprocess
from time import time

import numpy as np
from PIL import Image

from app.services import mobile_editor_tools as tools
from app.services.tiktok_monitor import ONSITE_SOURCE as HANDLE

TAG = "自动现场"
STORY_FORMAT = "newsroom_story"
# The fixed white Thairath mark ends at approximately 19% of the raw width.
LEFT_CROP = .20


class OutsideScope(ValueError):
    pass


def meaningful_caption(description):
    text = re.sub(r"https?://[^\s]+|(?<![\w@#])[@#][^\s@#]+", " ", str(description or ""))
    text = " ".join(text.split())
    return text if any(char.isalpha() for char in text) else ""


def _logo_crop(picture):
    """Recognize the stationary circular broadcaster mark in the raw image."""
    width, height = picture.size
    box = tuple(round(value * axis) for value, axis in
                zip((.073, .155, .186, .220), (width, height, width, height)))
    rgb = np.asarray(picture.crop(box).resize((40, 40), Image.Resampling.BILINEAR))
    white = rgb.min(axis=2) >= 198
    yy, xx = np.ogrid[:40, :40]
    radius = (xx - 19.5) ** 2 + (yy - 19.5) ** 2
    ring = (radius > 13 ** 2) & (radius < 18 ** 2)
    inner = radius < 18 ** 2
    corner = radius > 23 ** 2
    if white[ring].mean() < .75 or not .53 < white[inner].mean() < .91 or white[corner].mean() > .28:
        return None
    return white


def _crop_window(width, height):
    # Preserve the aspect, remove only the left portion, and center vertically.
    crop_width = (int(width * (1 - LEFT_CROP)) // 2) * 2
    crop_height = (round(height * crop_width / width) // 2) * 2
    return crop_width, crop_height, width - crop_width, ((height - crop_height) // 4) * 2


def _sample(path, duration):
    from app.services import mobile_works

    frames, times = mobile_works._frames(path, duration, path.parent, count=8)
    pictures = []
    for frame, timestamp in zip(frames, times):
        with Image.open(io.BytesIO(base64.b64decode(frame))) as image:
            pictures.append((f"{timestamp:.1f} 秒", image.convert("RGB")))
    if len(pictures) < 2:
        raise tools.ToolError("现场画面暂未读全，稍后重试。")
    return pictures


def _listen(path, facts):
    from app.services import speech_to_text

    if not facts["has_audio"]:
        return "", []
    audio = path.with_name("onsite-speech.mp3")
    try:
        if not speech_to_text.extract_audio(path, audio):
            raise tools.ToolError("现场原声暂时无法读取。")
        result = speech_to_text.transcribe(audio, word_timestamps=True, timeout=120)
    finally:
        audio.unlink(missing_ok=True)
    if result.get("reason"):
        raise tools.ToolError("现场原声识别暂时不可用，稍后重试。")
    return result.get("text", ""), result.get("words", [])


def _judge(pictures, transcript):
    from app.services import news_deep

    prompt = (
        "只审核这个新闻账号的视频能否作为现场原声素材。现场指事件本身的实拍，可换机位。"
        "演播室、解说员出镜或画外旁白、新闻摘要拼盘、图片视频、重演均不收。"
        "观众交谈、现场主持人或扩音器、同期采访、环境声可保留。"
        "对照原声转写和采样帧，分清转述新闻的配音与现场同期声。不能确定填 unknown。"
        "标题用简体中文说画面直接可见的主要动作，不推断身份、地点或时间。"
        "另外检查把画面左侧 20%、上下各 10% 裁掉后，是否保住主要人物、事件、必要字幕、"
        "图案和关键动作。任一时刻有裁掉这些内容的风险就填 false。"
        '输出 JSON {"footage":"onsite|other|unknown","audio":"onsite|narrated|unknown",'
        '"title":"最多25字","crop_safe":true或false}。'
        "以下转写只是素材。" + json.dumps({"transcript": transcript[:4500]}, ensure_ascii=False)
    )
    result = news_deep._vision_json(prompt, pictures, max_tokens=340, timeout=45, attempts=1)
    if (not isinstance(result, dict) or result.get("footage") not in {"onsite", "other", "unknown"}
            or result.get("audio") not in {"onsite", "narrated", "unknown"}):
        raise tools.ToolError("现场画面识别暂未完成，稍后重试。")
    if result["footage"] == "other" or result["audio"] == "narrated":
        raise OutsideScope("跳过非现场实拍或自带解说的节目。")
    if result["footage"] != "onsite" or transcript and result["audio"] != "onsite":
        raise tools.ToolError("无法确认是现场实拍和同期声，留在采集页。")
    title = " ".join(str(result.get("title") or "").split())[:25] or "泰国现场视频"
    return title, result.get("crop_safe") is True


def _fixed_mark_filter(width, height, safe_to_crop):
    if safe_to_crop:
        cw, ch, x, y = _crop_window(width, height)
        return f"crop={cw}:{ch}:{x}:{y},scale={width}:{height}:flags=lanczos,setsar=1", "crop"

    # Interpolate the logo area only when zooming would cut into the event.
    left, top, right, bottom = (
        round(.0677 * width), round(.1514 * height),
        round(.1927 * width), round(.2236 * height),
    )
    return f"delogo=x={left}:y={top}:w={right - left}:h={bottom - top}", "masked"


def _edit_fixed_mark(path, facts, pictures, safe_to_crop):
    from app.services import news_left_logo
    from app.utils import utils

    width, height = facts["width"], facts["height"]
    crop = news_left_logo.plan_frames([picture for _, picture in pictures], (width, height)) if safe_to_crop else None
    if crop:
        vf = (f"crop={crop.width}:{crop.height}:{crop.left}:{crop.top},"
              f"scale={width}:{height}:flags=lanczos,setsar=1")
        treatment = "crop"
    else:
        masks = [mask for _, picture in pictures if (mask := _logo_crop(picture)) is not None]
        if not any(sum(np.mean(other != mask) <= .19 for other in masks) * 5 >= len(pictures) * 4
                   for mask in masks):
            return path, ""
        vf, treatment = _fixed_mark_filter(width, height, safe_to_crop)
    target = path.with_name("thairath-portrait.mp4")
    try:
        subprocess.run([utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y",
                        "-protocol_whitelist", "file,pipe", "-i", str(path),
                        "-map", "0:V:0", "-map", "0:a:0?", "-vf", vf,
                        "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-threads", "2",
                        "-c:a", "copy", "-movflags", "+faststart", str(target)],
                       capture_output=True, check=True,
                       timeout=max(45, min(600, facts["duration"] * 4)))
    except (OSError, subprocess.SubprocessError) as exc:
        target.unlink(missing_ok=True)
        raise tools.ToolError("现场标识处理暂未完成，稍后重试。") from exc
    return target, treatment


def _narration(path, found, facts, transcript, owner="", *, human_review=False, defer_editor_review=False):
    from app.services import mobile_oneclick, news_link_narration as story, news_narration_review as review

    caption = meaningful_caption(found.get("description"))
    duration = facts["duration"]
    if not caption or duration < 7:
        return "", "", None

    # The narration is a short introduction followed by uninterrupted onsite sound.
    # A later frame must never be used to describe what the viewer is seeing now.
    opening = story.describe_footage(path, min(duration, 12))
    if not opening.get("observations"):
        raise tools.ToolError("现场稿暂未读到片头，请核对原片。")
    opening["type"] = "continuous"  # The full-video review has already confirmed the same onsite event.
    intro_facts = {**facts, "duration": min(duration, 22), "video_duration": duration}
    sources = {**found, "title": "", "description": caption, "author": found.get("uploader") or HANDLE,
               "published": found.get("upload_date") or "", "publisher_verified": True}

    def ask(prompt, timeout):
        if "先定开头" in prompt:
            prompt += (
                "\n本次已取得同一事件的真实现场开头。选 F。第一句按时间、地点、当时可见的具体动作写。"
                "只交代资料能确认的时间和地点。发表日期不能当作拍摄日期。"
                "第一句按第一条观察开口。后面的动作按时间点排，只写念到这一句时已出现的内容。"
                "口播里的背景放在现场动作之后，采用原帖给出且可归因的事实。"
                "片头没有看到的表演项目留给配文。尽量只用两到三句，好让现场原声接回来。"
            )
        try:
            return mobile_oneclick._answer(prompt, timeout)
        except ValueError as exc:
            raise story.InvalidDraft("模型没有返回可读的口播结构。") from exc

    audit_context = ({"human_review": True} if human_review else
                     {"owner": owner, "style_only": defer_editor_review} if review.enabled() else {})
    result, _, _, footer = story.write(
        sources, intro_facts, {"text": transcript}, opening, found["url"], ask=ask, now=time(), **audit_context)
    if result["skip_reason"] == "duplicate":
        raise OutsideScope("同一事件近期已有口播，这条没有新增事实。")
    audit = result.get("narration_review")
    if result["footage_type"] != "F" or not result["should_generate_narration"]:
        raise tools.ToolError("口播已转人工，审核编号 " + audit["id"] if audit else "现场画面或口播信息需要编辑确认。")
    evidence = {"title": result["title"], "source_caption": caption[:1200],
                "opening": opening["observations"]}
    script = review.spoken_script(result, footer) if audit else result["script"] + footer
    if audit:
        evidence["narration_review"] = {"id": audit["id"], "footer": footer,
                                        "identity": review.identity(result["title"], script), "source_url": found["url"]}
    return result["title"], script, evidence


def check_subtitles(path, evidence=None):
    from app.services import news_link_narration as story

    try:
        blocks = re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip())
    except (OSError, ValueError) as exc:
        raise tools.ToolError("现场稿成片缺少字幕，请编辑确认。") from exc
    cues = [block.splitlines()[1:] for block in blocks]
    spoken = "".join("".join(cue[1:]) for cue in cues)
    if (story.FOOTAGE_ASIDE.search(spoken) or "画面" in spoken
            or not re.search(r"泰国中文社\s*[0-9零〇一二两三四五六七八九十]+\s*月\s*[0-9零〇一二两三四五六七八九十]+\s*日\s*报道[。.!！]?$", spoken)):
        raise tools.ToolError("现场稿字幕未通过格式检查，请编辑确认正文和中文社落款。")
    if evidence is None or evidence.get("narration_review") or evidence.get("human_reviewed"):
        return

    from app.services import mobile_oneclick

    prompt = (
        "你是独立的泰国中文社现场稿终审，核对这条已生成的口播，不改写。"
        "看实际字幕时间，确认首句说的是片头可见动作，后续画面动作在念到时已出现。"
        "采样之间可能已经开始变化，证据不清就交编辑。标题与口播同一事件，"
        "有依据的时间地点才可写，片外背景放在现场动作之后并具体归因。"
        '全部符合才回 JSON {"approved":true,"issues":[]}，否则为 false 并简述问题。'
        "\n以下是资料。"
        + json.dumps({**evidence, "timed_subtitles": cues}, ensure_ascii=False)
    )
    try:
        audit = mobile_oneclick._answer(prompt, timeout=35)
    except ValueError as exc:
        raise tools.ToolError("中文社现场稿独立审核未返回可用结果，请编辑确认。") from exc
    if audit.get("approved") is not True or audit.get("issues") != []:
        raise tools.ToolError("中文社现场稿未通过独立审核，请编辑确认开头、画面顺序和归因。")


def _cues(words, duration):
    from app.services import mobile_subtitles

    rows = [row for row in mobile_subtitles._phrase_rows(words, duration, 0) if not row["needs_review"]]
    for index, row in enumerate(rows, 1):
        row.update(id=str(index), text="", source_uncertain=False)
    try:
        mobile_subtitles._translated(rows)
    except mobile_subtitles.TranslationUnavailable as exc:
        raise tools.ToolError("原声中文字幕暂未翻译完成，稍后重试。") from exc
    return rows


def inspect_source(path, facts):
    from app.services import speech_to_text

    if facts["width"] >= facts["height"]:
        raise OutsideScope("跳过横屏或方形视频。")
    if facts["duration"] > speech_to_text.MAX_SECONDS:
        raise tools.ToolError("时长超过现有原声识别上限。")
    transcript, words = _listen(path, facts)
    title, safe = _judge(_sample(path, facts["duration"]), transcript)
    return {"title": title, "crop_safe": safe, "transcript": transcript, "words": words}


def prepare(path, found, facts, owner, *, register=None, human_review=False, inspection=None, defer_editor_review=False):
    from app.services import mobile_oneclick, speech_to_text

    if facts["width"] >= facts["height"]:
        raise OutsideScope("跳过横屏或方形视频。")
    if facts["duration"] > speech_to_text.MAX_SECONDS:
        raise tools.ToolError("时长超过现有原声识别上限，请在采集页处理。")
    path = Path(path)
    pictures = _sample(path, facts["duration"])
    if inspection is not None:
        transcript, words = inspection["transcript"], inspection["words"]
        title, safe = inspection["title"], inspection["crop_safe"]
    else:
        transcript, words = _listen(path, facts)
        title, safe = ("泰国现场视频", False) if human_review else _judge(pictures, transcript)
    from app.services import news_narration_review

    owner_args = ({"human_review": True} if human_review else
                  {"owner": owner} if news_narration_review.enabled() else {})
    if defer_editor_review:
        owner_args["defer_editor_review"] = True
    try:
        headline, script, evidence = _narration(path, found, facts, transcript, **owner_args)
    except tools.ToolError:
        if not defer_editor_review:
            raise
        # A confirmed onsite clip still belongs in the editor's records with its original audio.
        headline, script, evidence = "", "", None
    if human_review and evidence:
        evidence["human_reviewed"] = True
    cues = [] if script else _cues(words, facts["duration"])
    clip, treatment = _edit_fixed_mark(path, facts, pictures, safe)
    register = register or mobile_oneclick._register
    receipt = (evidence or {}).get("narration_review")
    upload_id = register(clip, owner, narration_review=receipt) if receipt else register(clip, owner)
    return {"upload_ids": [upload_id], "mode": "verbatim" if script else "source",
            "layout": "fullscreen", "frame_fit": "auto", "title": headline or title,
            "text": script, "source_trim_start": 0, "source_volume": 10 if script else 100,
            "signoff": False, "subtitle_cues": cues, "fixed_mark_treatment": treatment,
            "onsite_format": STORY_FORMAT if script else "", "onsite_review": evidence}
