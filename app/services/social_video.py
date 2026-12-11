"""编辑给的社交平台现场视频，在 KPOS 自己的服务器上下载（下载核心取自 18down，2026-11-09 版）。

支持 TikTok、Facebook、Instagram、X、抖音（试用）的公开单条视频；YouTube 仍走 news_deep 原来的流程。
- 调度：KPOS 自己排队。几个剪辑进程共用 SLOTS 个下载名额（文件锁，跨进程有效）；同一平台两次请求至少隔 GAP 秒；
  某个平台被限流后暂停 COOLDOWN 秒，期间直接告诉编辑「平台限流」，不去硬撞。
- 水印：不去水印，也不假定没有水印。平台把某个版本标成带水印（TikTok 的 download_addr）时，选别的版本；
  结果里 watermark 记 True / False / None（None = 平台没说明，以画面为准）。
- 来源：平台、作者、作者账号、原链接、发布日期都记下来，跟着素材走。
- 不读 cookie、不登录。要登录才能看的视频直接失败，提示编辑。
每次下载的结果写进 storage/social_video/log.jsonl（时间、平台、结果、用时、大小、失败类型），方便查限流和失败率。
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from loguru import logger

PLATFORMS = {
    "tiktok": ("tiktok.com",),
    "facebook": ("facebook.com", "fb.watch", "fb.com"),
    "instagram": ("instagram.com",),
    "x": ("x.com", "twitter.com"),
    "douyin": ("douyin.com", "iesdouyin.com"),
    "youtube": ("youtube.com", "youtu.be"),
}
NAMES = {"tiktok": "TikTok", "facebook": "Facebook", "instagram": "Instagram", "x": "X", "douyin": "抖音", "youtube": "YouTube"}
MAX_BYTES = 400 * 1024 * 1024
MAX_HEIGHT = 720
QUALITY_SELECTION_VERSION = 2
SLOTS = 2              # 全服务器同时下载几条
GAP = 4.0              # 同一平台两次请求至少隔几秒
COOLDOWN = 10 * 60     # 被限流后这个平台暂停几秒
WAIT_FOR_SLOT = 180    # 排队最多等几秒


class SocialVideoError(Exception):
    """kind: unsupported / not_video / login / gone / blocked / rate_limited / timeout / too_large / network / busy / setup / failed"""

    def __init__(self, message, kind="failed"):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------- 链接

def platform_of(url: str) -> str:
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    for name, domains in PLATFORMS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    return ""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _follow_short(url, allowed, done):
    """一步一步跟短链接跳转，只在 allowed 域名里跳；done(path) 为真时停。"""
    opener = build_opener(_NoRedirect())
    for _ in range(6):
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if (parts.scheme != "https" or parts.netloc.lower() != host
                or not any(host == d or host.endswith("." + d) for d in allowed)):
            raise SocialVideoError("链接跳到了别的网站，请复制视频本身的链接。", "unsupported")
        canonical = done(parts)
        if canonical:
            return canonical
        try:
            with opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as response:
                location = response.headers.get("Location")
        except HTTPError as error:
            location = error.headers.get("Location") if error.code in (301, 302, 303, 307, 308) else None
            error.close()
        except (URLError, TimeoutError, OSError):
            raise SocialVideoError("分享短链接暂时打不开，请换成完整的视频链接。", "network")
        if not location:
            raise SocialVideoError("分享短链接没有指向视频，请换成完整的视频链接。", "unsupported")
        url = urljoin(url, location)
    raise SocialVideoError("分享链接跳转太多次，请换成完整的视频链接。", "unsupported")


def canonical(url: str) -> str:
    """整理成平台的标准单条视频链接（TikTok、抖音的分享短链接会先跟到真正的地址）。"""
    found = re.search(r"https?://[^\s<>\"'“”]+", str(url or "").strip())
    url = found.group(0).rstrip("。，；、！？）】)") if found else str(url or "").strip()
    platform = platform_of(url)
    if not platform:
        raise SocialVideoError("只支持 TikTok、Facebook、Instagram、X、抖音的视频链接。", "unsupported")
    if platform == "tiktok":
        def done(parts):
            if re.fullmatch(r"/@[\w.-]+/photo/\d+/?", parts.path):
                raise SocialVideoError("这是 TikTok 图集，不是视频。", "not_video")
            if re.fullmatch(r"/@[\w.-]+/video/\d+/?", parts.path):
                return "https://www.tiktok.com" + parts.path.rstrip("/")
            if parts.hostname not in ("vt.tiktok.com", "vm.tiktok.com") and not parts.path.startswith("/t/"):
                raise SocialVideoError("请复制单条 TikTok 视频的链接。", "unsupported")
            return ""
        return _follow_short(url, PLATFORMS["tiktok"], done)
    if platform == "douyin":
        def done(parts):
            match = re.fullmatch(r"/(?:share/)?video/(\d+)/?", parts.path)
            if match and parts.hostname != "v.douyin.com":
                return "https://www.douyin.com/video/" + match.group(1)
            if parts.hostname != "v.douyin.com":
                raise SocialVideoError("请复制单条抖音视频的链接。", "unsupported")
            return ""
        return _follow_short(url, PLATFORMS["douyin"], done)
    return url


# ---------------------------------------------------------------- KPOS 自己的排队和限流

def _root() -> Path:
    from app.utils import utils
    return Path(utils.storage_dir("social_video", create=True))


@contextmanager
def _slot(report=None, wait=WAIT_FOR_SLOT, slots=SLOTS):
    """全服务器共用的下载名额（文件锁，几个剪辑进程之间也有效）。"""
    root = _root()
    began, told = time.monotonic(), False
    while True:
        for index in range(max(1, slots)):
            handle = open(root / f"slot-{index}.lock", "a+")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                continue
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
                handle.close()
            return
        if time.monotonic() - began > wait:
            raise SocialVideoError("下载的人太多，排队超时了，稍后再试。", "busy")
        if report and not told:
            report("前面还有视频在下载，排队中…")
            told = True
        time.sleep(2)


@contextmanager
def _state():
    path = _root() / "state.json"
    with open(_root() / "state.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            data = json.loads(path.read_text()) if path.is_file() else {}
        except ValueError:
            data = {}
        yield data
        path.write_text(json.dumps(data))


def _pace(platform, report=None):
    """被限流的平台先别碰；同一平台两次请求之间留间隔。"""
    with _state() as data:
        until = float(data.get(f"cooldown:{platform}", 0))
        if until > time.time():
            minutes = max(1, round((until - time.time()) / 60))
            raise SocialVideoError(f"{NAMES[platform]} 刚才限制了我们的请求，约 {minutes} 分钟后再试。", "rate_limited")
        wait = float(data.get(f"last:{platform}", 0)) + GAP - time.time()
        data[f"last:{platform}"] = time.time() + max(0.0, wait)
    if wait > 0:
        time.sleep(wait)


def _cool_down(platform):
    with _state() as data:
        data[f"cooldown:{platform}"] = time.time() + COOLDOWN


def _log(entry):
    try:
        with open(_root() / "log.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- 下载

def impersonation():
    """yt-dlp 能不能装成浏览器去请求（TikTok 需要）。返回 (能不能, 给管理员看的说明)。

    靠 curl_cffi 这个包。它没装，或者版本不在这版 yt-dlp 支持的范围里，yt-dlp 都只会悄悄退回普通请求，
    TikTok 随即返回一张没有视频数据的页面，报错是 “Unexpected response from webpage request”。
    """
    try:
        import yt_dlp

        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            targets = ydl._get_available_impersonate_targets()
    except Exception as exc:   # 这个接口是 yt-dlp 内部的，拿不到就当作不确定
        return None, f"查不了：{type(exc).__name__}"
    if targets:
        return True, f"可用（{len(targets)} 种浏览器指纹）"
    try:
        import curl_cffi
    except ImportError:
        return False, "没有装 curl_cffi"
    return False, f"curl_cffi {getattr(curl_cffi, '__version__', '?')} 不在这版 yt-dlp 支持的范围内"


def _classify(error) -> SocialVideoError:
    """yt-dlp 的英文报错换成给编辑看的中文（规则取自 18down 的 friendly_error）。"""
    if isinstance(error, SocialVideoError):
        return error
    low = str(error).lower()
    if "unexpected response from webpage" in low or "unable to extract challenge data" in low \
            or "universal data for rehydration" in low:
        # TikTok 没有返回视频页面。先分清是服务器自己缺组件，还是平台在拦。
        ready, _ = impersonation()
        if ready is False:
            return SocialVideoError("服务器缺少下载 TikTok 需要的组件，现在下载不了。请联系管理员处理后再试。", "setup")
        return SocialVideoError("TikTok 没有给服务器返回这条视频（平台在拦机器访问，或视频对外不可见）。"
                                "过几分钟再试；一直不行请换一条或把链接发给管理员。", "blocked")
    if "rate-limit" in low or "rate limit" in low or "too many requests" in low or "http error 429" in low \
            or "not a bot" in low or "confirm you’re not" in low or "confirm you're not" in low:
        return SocialVideoError("平台限制了请求，过一会儿再试。", "rate_limited")
    if "ip address is blocked" in low or "not available in your country" in low or "geo restrict" in low:
        return SocialVideoError("平台不让这台服务器所在的网络看这条视频（地区限制，或视频已经不存在）。", "blocked")
    if "cannot parse data" in low or "unable to extract" in low:
        return SocialVideoError("解析不了这个链接：平台可能改版了，或者链接不是单条视频。", "failed")
    if "fresh cookies" in low:
        return SocialVideoError("抖音暂时限制访问，过一会儿再试。", "rate_limited")
    if "login" in low or "log in" in low or "cookies" in low or "registered users" in low:
        return SocialVideoError("这条视频要登录才能看，下载不了。换一条公开的视频。", "login")
    if "private" in low:
        return SocialVideoError("这是私密视频，下载不了。", "login")
    if "not available" in low or "no longer" in low or "removed" in low or "deleted" in low or "404" in low \
            or "does not exist" in low or "unavailable" in low:
        return SocialVideoError("视频已删除、不公开，或在当前地区看不了。", "gone")
    if "unsupported url" in low or "no video" in low or "no formats" in low:
        return SocialVideoError("这个链接里没有视频。", "not_video")
    if "max_filesize" in low or "larger than max" in low or "too large" in low:
        return SocialVideoError(f"视频太大（超过 {MAX_BYTES // 1024 // 1024}MB）。", "too_large")
    if "timed out" in low or "timeout" in low or "下载超时" in low:
        return SocialVideoError("下载超时，平台太慢，稍后再试。", "timeout")
    if "unable to download" in low or "connection" in low or "network" in low or "ssl" in low:
        return SocialVideoError("连不上平台，稍后再试。", "network")
    return SocialVideoError("下载失败，换一条视频或稍后再试。", "failed")


class _Quiet:
    def debug(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        logger.info(f"social video: {str(message)[:200]}")


def _options(platform, folder, deadline, max_height, max_bytes=MAX_BYTES):
    from app.utils import utils as _utils

    received = {}

    def guard(progress):
        if time.monotonic() > deadline:
            raise ValueError("下载超时")
        name = progress.get("filename") or "video"
        received[name] = max(received.get(name, 0), progress.get("downloaded_bytes") or 0)
        if sum(received.values()) > max_bytes or (progress.get("total_bytes") or 0) > max_bytes:
            raise ValueError("max_filesize")

    options = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 20, "logger": _Quiet(),
        "retries": 1, "extractor_retries": 1, "fragment_retries": 1,
        "max_filesize": max_bytes, "progress_hooks": [guard],
        "outtmpl": str(Path(folder) / "%(id)s.%(ext)s"),
        # yt-dlp's res sort uses the shorter dimension for portrait videos too.
        # A height<=720 filter incorrectly discards 720x1280 and selects 360x640.
        # Avoid AV1 when another codec is offered; normalize unsupported codecs below.
        "format": "bv*[vcodec!^=av01]+ba/b[vcodec!^=av01]/bv*+ba/b",
        "format_sort": [f"res:{max_height}", "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessor_args": {"ffmpeg": ["-threads", "1"]},
    }
    try:
        options["ffmpeg_location"] = _utils.get_ffmpeg_binary()
    except Exception:
        pass
    if platform == "instagram":
        options["ignore_no_formats_error"] = True
    return options


def _first_video(info):
    """Instagram 混合贴文、X 多段视频：取第一段能播放的视频。"""
    if not info:
        raise SocialVideoError("这个链接里没有视频。", "not_video")
    if info.get("entries") is not None:
        for entry in info["entries"] or []:
            try:
                return _first_video(entry)
            except SocialVideoError:
                continue
        raise SocialVideoError("这个链接里没有视频。", "not_video")
    formats = info.get("formats") or []
    if any(f.get("vcodec") not in (None, "none") and f.get("ext") not in {"jpg", "jpeg", "png", "webp"} for f in formats) \
            or (info.get("url") and info.get("ext") in {"mp4", "webm", "mov", "mkv", "m4v"}):
        return info
    raise SocialVideoError("这个链接里没有视频。", "not_video")


def _codec(path, ffmpeg):
    """视频轨编码名（h264 / hevc / av1 / vp9 …）；查不到返回空字符串。"""
    import subprocess

    probe = shutil.which("ffprobe") or (str(Path(ffmpeg).with_name("ffprobe")) if ffmpeg else "")
    if probe and Path(probe).exists():
        result = subprocess.run([probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                                 "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=30)
        return result.stdout.strip().lower()
    if ffmpeg:
        result = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=30)
        found = re.search(r"Video: (\w+)", result.stderr)
        return found.group(1).lower() if found else ""
    return ""


def _normalize(path, deadline):
    """不是 H.264 / HEVC 的（Facebook 常给 AV1、VP9），转成 H.264 + AAC，后面剪辑才稳。返回 (新路径, 原编码)。"""
    import subprocess

    from app.utils import utils as _utils

    ffmpeg = _utils.get_ffmpeg_binary()
    codec = _codec(path, ffmpeg)
    if codec in ("h264", "hevc"):
        return path, codec
    output = path.with_name(path.stem + ".h264.mp4")
    remaining = max(30, int(deadline - time.monotonic()) + 120)   # 转码多给 2 分钟
    try:
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(output)], capture_output=True, check=True, timeout=remaining)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        output.unlink(missing_ok=True)
        raise SocialVideoError(f"视频是 {codec or '未知'} 编码，转成剪辑用的格式失败。", "failed") from exc
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass   # 原文件删不掉不影响使用
    return output, codec


def _watermark(platform, info):
    """平台有没有说明这个版本带水印。True / False / None（没说明，以画面为准）。"""
    chosen = info.get("requested_formats") or [info]
    notes = " ".join(str(f.get("format_note") or "") + " " + str(f.get("format_id") or "") for f in chosen).lower()
    if "watermark" in notes:
        return True
    offered = " ".join(str(f.get("format_note") or "") for f in info.get("formats") or []).lower()
    if platform == "tiktok" and "watermark" in offered:
        return False          # 平台同时给了带水印和不带水印的版本，我们选的是没标水印的
    return None


def fetch(url: str, folder, *, max_height: int = MAX_HEIGHT, timeout: int = 150, report=None,
          max_bytes: int = MAX_BYTES) -> dict:
    """下载一条公开的社交平台视频到 folder。返回文件和来源信息；失败抛 SocialVideoError（message 是给编辑看的中文）。"""
    import yt_dlp

    began = time.monotonic()
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "url": str(url)[:300], "platform": platform_of(url)}
    try:
        link = canonical(url)
        platform = platform_of(link)
        entry.update(platform=platform, url=link)
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        saved = folder / "source.json"
        if saved.is_file():   # 同一任务重试：上次下好的直接用，不再请求平台
            cached = json.loads(saved.read_text(encoding="utf-8"))
            if (Path(cached.get("file", "")).is_file() and
                    (platform != "instagram" or cached.get("quality_selection") == QUALITY_SELECTION_VERSION)):
                entry.update(outcome="cached")
                return cached
        with _slot(report):
            _pace(platform, report)
            if report:
                report(f"正在下载 {NAMES[platform]} 视频…")
            deadline = time.monotonic() + timeout
            try:
                with yt_dlp.YoutubeDL(_options(platform, folder, deadline, max_height, max_bytes)) as ydl:
                    if platform == "douyin":
                        from app.services.social_video_douyin import DouyinSignedIE
                        ydl.add_info_extractor(DouyinSignedIE())
                        info = ydl.extract_info(link, download=False, ie_key=DouyinSignedIE.ie_key())
                    else:
                        info = ydl.extract_info(link, download=False)
                    info = _first_video(info)
                    if info.get("is_live"):
                        raise SocialVideoError("直播还没结束，结束后再下载。", "not_video")
                    info = ydl.process_ie_result(info, download=True)
            except SocialVideoError:
                raise
            except Exception as exc:   # yt-dlp 的各种错误
                problem = _classify(exc)
                entry.update(detail=str(exc)[:300])   # 原始报错留在日志里，方便分清是哪一种失败
                if problem.kind == "rate_limited":
                    _cool_down(platform)
                raise problem from exc
        files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")
                 and not p.name.endswith(".part")]
        if not files:
            raise SocialVideoError("没有下载到视频文件，可能是平台限制。", "failed")
        path = max(files, key=lambda p: p.stat().st_size)
        if path.stat().st_size > max_bytes:
            path.unlink(missing_ok=True)
            raise SocialVideoError(f"视频太大（超过 {max_bytes // 1024 // 1024}MB）。", "too_large")
        if report:
            report("正在检查视频格式…")
        path, original_codec = _normalize(path, deadline)
        result = {
            "file": str(path), "bytes": path.stat().st_size, "seconds": round(time.monotonic() - began, 1),
            "platform": platform, "platform_name": NAMES[platform], "url": link,
            "webpage_url": info.get("webpage_url") or link, "id": str(info.get("id") or ""),
            "title": str(info.get("title") or info.get("description") or "")[:200],
            "description": str(info.get("description") or "")[:32000],
            "tags": [t[:100] for t in (info.get("tags") or [])[:30] if isinstance(t, str)],
            "uploader": str(info.get("uploader") or info.get("channel") or "")[:80],
            "uploader_id": str(info.get("uploader_id") or info.get("channel_id") or "")[:80],
            "publisher_verified": info.get("channel_is_verified") is True,
            "uploader_url": str(info.get("uploader_url") or info.get("channel_url") or "")[:300],
            "upload_date": str(info.get("upload_date") or ""), "duration": info.get("duration"),
            "width": info.get("width"), "height": info.get("height"),
            "format": str(info.get("format_id") or ""), "codec": original_codec,
            "quality_selection": QUALITY_SELECTION_VERSION,
            "converted": original_codec not in ("h264", "hevc"), "watermark": _watermark(platform, info),
        }
        saved.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        entry.update(outcome="ok", seconds=result["seconds"], bytes=result["bytes"], height=result["height"],
                     codec=original_codec,
                     watermark=result["watermark"], format=result["format"])
        return result
    except SocialVideoError as problem:
        entry.update(outcome=problem.kind, message=str(problem), seconds=round(time.monotonic() - began, 1))
        raise
    except Exception as exc:
        problem = _classify(exc)
        entry.update(outcome=problem.kind, message=str(problem), error=type(exc).__name__,
                     detail=str(exc)[:300], seconds=round(time.monotonic() - began, 1))
        raise problem from exc
    finally:
        _log(entry)
        logger.info(f"social video {entry.get('platform')}: {entry.get('outcome')} {entry.get('seconds')}s")


def recent_log(limit=200) -> list[dict]:
    """最近的下载记录（给后台看失败率、限流）。"""
    path = _root() / "log.jsonl"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def diagnose(urls=(), out=print):
    """在服务器上查下载环境：python -m app.services.social_video check [链接 …]

    先打印 yt-dlp、curl_cffi 的版本和能不能装成浏览器（不联网）。给了链接就各解析一次（不下载文件），
    打印平台原始报错和编辑会看到的提示。拿出问题的那条和另一条公开视频一起跑，就能分清是环境问题还是那条视频的问题。
    """
    import sys

    import yt_dlp

    try:
        import curl_cffi
        curl = getattr(curl_cffi, "__version__", "?")
    except ImportError:
        curl = "没有装"
    ready, note = impersonation()
    out(f"python {sys.version.split()[0]} · yt-dlp {yt_dlp.version.__version__} · curl_cffi {curl}")
    out(f"装成浏览器请求：{note}")
    results = []
    for url in urls:
        row = {"url": url}
        try:
            link = canonical(url)
            row["link"] = link
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 20,
                                   "logger": _Quiet(), "retries": 1, "extractor_retries": 1}) as ydl:
                info = _first_video(ydl.extract_info(link, download=False))
            row.update(outcome="ok", id=str(info.get("id") or ""), duration=info.get("duration"),
                       formats=len(info.get("formats") or []))
        except Exception as exc:
            problem = _classify(exc)
            row.update(outcome=problem.kind, message=str(problem), detail=str(exc)[:300])
        results.append(row)
        out(json.dumps(row, ensure_ascii=False))
    return {"impersonation": ready, "note": note, "results": results}


if __name__ == "__main__":   # 在服务器上实测：python -m app.services.social_video 链接1 链接2 …
    import sys
    import tempfile

    if sys.argv[1:2] == ["check"]:   # 只查环境和解析，不下载：python -m app.services.social_video check 链接1 链接2
        diagnose(sys.argv[2:])
        raise SystemExit(0)

    for argument in sys.argv[1:]:
        with tempfile.TemporaryDirectory(prefix="social-") as temporary:
            try:
                got = fetch(argument, temporary, report=lambda message: print("  ·", message))
                print("OK ", json.dumps({k: got[k] for k in ("platform", "seconds", "bytes", "width", "height", "format",
                                                             "watermark", "uploader", "upload_date", "duration")},
                                        ensure_ascii=False))
            except SocialVideoError as problem:
                print("ERR", problem.kind, str(problem))
        shutil.rmtree(temporary, ignore_errors=True)
