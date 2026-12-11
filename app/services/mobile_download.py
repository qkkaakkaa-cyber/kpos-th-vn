"""Staff download tools for single public media posts."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
from threading import Lock
from time import time
from urllib.parse import parse_qs, urljoin, urlsplit
from zipfile import ZipFile

import requests
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse
from starlette.routing import Route

from app.services import mobile_api as api, mobile_editor_tools as tools, social_video


LIMIT = 150 * 1024 * 1024
DAY = 86400
MAX_FOLDERS = 128
KEEP_AT_LEAST = 1800
_FOLDER_LOCK = Lock()
_ID = re.compile(r"[a-f0-9]{32}")
_LINK = re.compile(r"https://[^\s<>\u3000\"'“”，。；、！？（）【】]+", re.I)
_FACEBOOK_HOSTS = {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"}
_FACEBOOK_SHORT_VIDEO = re.compile(r"/share/[rv]/[\w-]+/?")
_FACEBOOK_VIDEO = re.compile(r"/(?:reel/\d+|(?:[^/]+/)?videos/(?:[^/]+/)?\d+)/?")


def configured():
    return (os.environ.get("KPOS_WORKSPACE") in {"th", "vn"} and bool(os.environ.get("KPOS_DOWNLOAD_DIR"))
            and find_spec("yt_dlp") is not None)


async def owner_for(request):
    user = await api._user(request)
    if not configured() or user.get("workspace") not in {None, "", os.environ.get("KPOS_WORKSPACE")}:
        raise api.ApiError("当前工作区未开放下载工具。", 404)
    return user["employee_id"]


def prepare(text):
    for match in _LINK.finditer(text):
        url = match.group().rstrip("。，；、！？）】),.;")
        try:
            parts = urlsplit(url)
            host, path = parts.hostname, parts.path
        except ValueError:
            continue
        if (not host or parts.netloc.lower() != host or re.search(r"[\\\x00-\x20]", url)):
            continue
        if host in {"www.tiktok.com", "tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}:
            if re.fullmatch(r"/@[\w.-]+/(?:video|photo)/\d+/?", path):
                return "https://www.tiktok.com" + path.rstrip("/")
            if ((host in {"vm.tiktok.com", "vt.tiktok.com"} and re.fullmatch(r"/[A-Za-z0-9_-]+/?", path))
                    or re.fullmatch(r"/t/[A-Za-z0-9_-]+/?", path)):
                return f"https://{host}{path}"
        if host in _FACEBOOK_HOSTS or host == "fb.watch":
            if host == "fb.watch" and re.fullmatch(r"/[A-Za-z0-9_-]+/?", path):
                return f"https://{host}{path}"
            if _FACEBOOK_VIDEO.fullmatch(path) or _FACEBOOK_SHORT_VIDEO.fullmatch(path):
                return "https://www.facebook.com" + path
            if path.rstrip("/") in {"/watch", "/video.php", "/video/embed"}:
                key = "video_id" if path.rstrip("/") == "/video/embed" else "v"
                video = parse_qs(parts.query).get(key, [""])[0]
                if video.isascii() and video.isdigit():
                    return f"https://www.facebook.com/watch/?v={video}"
            from app.services.mobile_tuwen import _facebook_post_url

            if post := _facebook_post_url(url):
                return post
        if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
            if host == "youtu.be":
                video = path.strip("/")
            elif path == "/watch":
                video = parse_qs(parts.query).get("v", [""])[0]
            else:
                video = path.strip("/").removeprefix("shorts/") if path.startswith("/shorts/") else ""
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
                return f"https://www.youtube.com/watch?v={video}"
        if host in {"instagram.com", "www.instagram.com"}:
            post = re.fullmatch(r"(?:/(?!share/)[A-Za-z0-9_.]{1,30})?(/(?:reels?|p)/[\w-]+/?)", path)
            if post:
                return "https://www.instagram.com" + post[1]
        if host in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"} and re.fullmatch(r"/[\w]+/status/\d+(?:/video/\d+)?/?", path):
            return "https://x.com" + re.sub(r"/video/\d+/?$", "", path)
    raise ValueError("请粘贴一条公开的 TikTok、Facebook、YouTube、Instagram 或 X 视频链接；TikTok 和 Facebook 图集也可用。")


def _facebook_story_permalink(parts):
    if parts.path.rstrip('/') not in {'/story.php', '/permalink.php'}:
        return ''
    query = parse_qs(parts.query)
    owner = query.get('id', [''])[0]
    story = query.get('story_fbid', [''])[0]
    if re.fullmatch(r'[0-9]+', owner) and re.fullmatch(r'(?:[0-9]+|pfbid[A-Za-z0-9]+)', story):
        return f'https://www.facebook.com/{owner}/posts/{story}/'
    return ''


def _resolve_facebook_video_share(url):
    """Resolve a public Facebook video share through the post's public permalink."""
    source = url
    for _ in range(4):
        try:
            with requests.get(url, timeout=(4, 6), stream=True, allow_redirects=False) as response:
                if not response.is_redirect or not response.headers.get("Location"):
                    break
                target = urlsplit(urljoin(url, response.headers["Location"]))
            if target.scheme != "https" or target.netloc.lower() not in _FACEBOOK_HOSTS:
                break
            path = target.path.rstrip("/")
            if _FACEBOOK_VIDEO.fullmatch(path) or path in {"/watch", "/video.php", "/video/embed"}:
                return prepare(target.geturl())
            target_url = _facebook_story_permalink(target)
            if target_url and target_url != url:
                url = target_url
                continue
            break
        except (requests.RequestException, ValueError):
            break
    return source


def _facebook_embedded_media(post):
    from app.services import news
    from app.services.mobile_tuwen import _facebook_cdn_image, _facebook_post_url

    try:
        with requests.get("https://www.facebook.com/plugins/post.php",
                          params={"href": post, "show_text": "true", "width": 500},
                          headers={"User-Agent": "Mozilla/5.0"}, timeout=(4, 6),
                          stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return "", []
            body = bytearray()
            for block in response.iter_content(65536):
                body.extend(block)
                if len(body) > 1_000_000:
                    return "", []
    except requests.RequestException:
        return "", []

    html = re.sub(r"(?i)<!doctype[^>]*>", "", body.decode("utf-8", "replace"))
    photos = {}
    for node in news._HTML(html).root.walk():
        if node.tag != "script" or node.attrs.get("type") != "application/ld+json":
            continue
        try:
            item = json.loads("".join(node.children))
        except (TypeError, ValueError):
            continue
        if not isinstance(item, dict):
            continue
        videos = item.get("video") if item.get("@type") == "SocialMediaPosting" else item
        for video in videos if isinstance(videos, list) else [videos]:
            if not isinstance(video, dict) or video.get("@type") != "VideoObject":
                continue
            for value in (video.get("url"), video.get("embedUrl")):
                if not isinstance(value, str):
                    continue
                try:
                    candidate = prepare(urljoin(post, value))
                except ValueError:
                    continue
                if social_video.platform_of(candidate) == "facebook" and not _facebook_post_url(candidate):
                    return candidate, []
        if item.get("@type") != "SocialMediaPosting":
            continue
        images = item.get("image")
        for image in images if isinstance(images, list) else [images]:
            if not isinstance(image, dict) or not _facebook_cdn_image(image.get("contentUrl")):
                continue
            photo_url = image.get("url")
            if not isinstance(photo_url, str):
                continue
            photo = _facebook_post_url(photo_url)
            if photo and urlsplit(photo).path in {"/photo", "/photo.php"}:
                photos[photo] = image["contentUrl"]
    return "", list(photos.values())[:12]


def _resolve_facebook_post(url, *, try_story_permalink=True):
    """Follow public post links without going off Facebook or through a login."""
    from app.services.mobile_tuwen import _facebook_post_url

    post = ""
    for _ in range(4):
        try:
            parts = urlsplit(url)
        except ValueError:
            break
        if parts.scheme != "https" or parts.netloc.lower() not in _FACEBOOK_HOSTS:
            break
        section = parts.path.lstrip("/").partition("/")[0].lower()
        if section in {"login", "login.php", "checkpoint"}:
            if post:
                # Share links may require a login even when the same post has
                # a public permalink that redirects directly to its video.
                permalink = _facebook_story_permalink(urlsplit(post))
                if permalink and try_story_permalink:
                    try:
                        return _resolve_facebook_post(permalink, try_story_permalink=False)
                    except social_video.SocialVideoError:
                        pass
                video, pictures = _facebook_embedded_media(post)
                if video or pictures:
                    return video, pictures
            raise social_video.SocialVideoError(
                "Facebook 要求登录后才能查看这条帖子，服务器无法下载。", "login"
            )
        post = _facebook_post_url(url) or post
        try:
            with requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=(4, 6),
                              stream=True, allow_redirects=False) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status_code in (401, 403):
                    raise social_video.SocialVideoError("Facebook 限制了服务器查看这条帖子。", "blocked")
                if response.status_code == 200:
                    try:
                        source = prepare(url)
                    except ValueError:
                        break
                    if _facebook_post_url(source):
                        video, pictures = _facebook_embedded_media(source)
                        if video or pictures:
                            return video, pictures
                    return source, []
                if response.status_code == 404:
                    raise social_video.SocialVideoError("Facebook 找不到这条帖子。", "gone")
                raise social_video.SocialVideoError("Facebook 暂时无法打开这条帖子。", "network")
        except requests.RequestException as exc:
            raise social_video.SocialVideoError("Facebook 帖子读取失败，请稍后再试。", "network") from exc
    raise social_video.SocialVideoError("Facebook 分享链接无法定位原帖，请复制原帖链接。", "unsupported")


def _download_facebook_pictures(urls, folder):
    from hashlib import sha256
    from io import BytesIO

    from PIL import Image
    from starlette.exceptions import HTTPException

    from app.services import news, social_video_photos

    path = folder / "facebook-photos.zip"
    seen = set()
    total = 0
    with ZipFile(path, "w") as archive:
        for url in urls:
            try:
                data, _ = news._fetch(url, limit=15_000_000, timeout=(4, 6))
                ext = social_video_photos.image_ext(data[:40])
                with Image.open(BytesIO(data)) as image:
                    image.verify()
            except (news.NewsImportError, HTTPException, OSError, Image.DecompressionBombError) as exc:
                raise tools.ToolError("Facebook 图集中的照片暂时无法读取，请稍后再试。") from exc
            digest = sha256(data).digest()
            if digest in seen:
                continue
            total += len(data)
            if total > LIMIT:
                raise tools.ToolError("图集超过下载大小上限。")
            seen.add(digest)
            archive.writestr(f"{len(seen):02d}.{ext}", data)
    if path.stat().st_size > LIMIT:
        raise tools.ToolError("图集超过下载大小上限。")
    return path, {"photo_count": len(seen), "title": "Facebook 图集",
                  "description": "已打包 Facebook 公开预览提供的照片。原帖可能还有更多照片。"}


def _base():
    path = Path(os.environ["KPOS_DOWNLOAD_DIR"]).resolve()
    path.mkdir(mode=0o700, exist_ok=True, parents=True)
    return path


def save_completed_job(job_id, owner, result):
    folder = _base() / job_id
    if not _ID.fullmatch(job_id) or folder.is_symlink() or not folder.is_dir():
        raise OSError("Invalid completed download directory")
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump({"owner": owner, "expires_at": time() + DAY, "result": result}, handle, ensure_ascii=False)
            handle.close()
            temporary.replace(folder / "download-job.json")
        finally:
            temporary.unlink(missing_ok=True)


def completed_job(owner, job_id):
    if not _ID.fullmatch(job_id):
        return None
    try:
        folder = _base() / job_id
        checkpoint = folder / "download-job.json"
        if folder.is_symlink() or checkpoint.is_symlink():
            return None
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        if saved["owner"] != owner or saved["expires_at"] <= time():
            return None
        result = saved["result"]
        suffix = result["file_type"]
        if suffix not in {"mp4", "mov", "webm", "mkv", "zip"}:
            return None
        media = folder / f"media.{suffix}"
        if media.is_symlink() or not media.is_file() or media.stat().st_size != result["bytes"]:
            return None
        return {"job_id": job_id, "state": "done", "result": result}
    except (KeyError, OSError, TypeError, ValueError):
        return None


def _reuse_instagram(url, folder):
    """Reuse a completed public download before contacting a rate-limited host."""
    if social_video.platform_of(url) != "instagram":
        return None
    post = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    for previous in _base().iterdir():
        if previous == folder or not _ID.fullmatch(previous.name) or previous.is_symlink():
            continue
        target = None
        try:
            metadata = previous / "source.json"
            if metadata.is_symlink() or time() - metadata.stat().st_mtime > DAY:
                continue
            info = json.loads(metadata.read_text())
            source = info.get("url") or ""
            if (info.get("platform") != "instagram"
                    or info.get("quality_selection") != social_video.QUALITY_SELECTION_VERSION
                    or social_video.platform_of(source) != "instagram"
                    or urlsplit(source).path.rstrip("/").rsplit("/", 1)[-1] != post):
                continue
            for suffix in ("mp4", "mov", "webm", "mkv"):
                media = previous / f"media.{suffix}"
                if media.is_symlink() or not media.is_file():
                    continue
                size = media.stat().st_size
                if not 1000 <= size <= LIMIT or size != info.get("bytes"):
                    continue
                target = folder / f"reused.{suffix}"
                shutil.copyfile(media, target)
                if target.stat().st_size != size:
                    target.unlink(missing_ok=True)
                    continue
                result = {**info, "file": str(target), "url": url, "cached": True}
                (folder / "source.json").write_text(json.dumps(result, ensure_ascii=False))
                return result
        except (OSError, ValueError, TypeError, AttributeError):
            if target:
                target.unlink(missing_ok=True)
    return None


def _prune():
    """Caller holds _FOLDER_LOCK so concurrent workers cannot reserve the same slot."""
    now = time()
    folders = []
    with tools._LOCK:
        active = {key for key, job in tools._JOBS.items() if job["kind"] == "download"
                  and job["state"] in {"queued", "running"}}
    for path in _base().iterdir():
        try:
            if not _ID.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
                continue
            modified = path.stat().st_mtime
            if path.name not in active and now - modified > DAY:
                shutil.rmtree(path)
            else:
                folders.append((modified, path))
        except FileNotFoundError:
            continue
    for modified, path in sorted(folders):
        if len(folders) < MAX_FOLDERS or now - modified <= KEEP_AT_LEAST:
            break
        if path.name not in active and not any(path.glob("media.*")):
            try:
                shutil.rmtree(path)
            except FileNotFoundError:
                pass
            folders.remove((modified, path))
    if len(folders) >= MAX_FOLDERS:
        raise api.ApiError("下载暂存空间已满，请稍后再试。", 429)


def _instagram_fallback(source, folder, direct):
    from app.services import social_video_instagram as resolver

    try:
        return resolver.fetch(source, folder, timeout=120, max_bytes=LIMIT)
    except social_video.SocialVideoError as backup:
        if os.environ.get("KPOS_WORKSPACE") == "th" and backup.kind in {
                "gone", "not_video", "rate_limited", "failed", "network", "timeout"}:
            try:
                return resolver.fetch(source, folder, timeout=60, max_bytes=LIMIT, provider=resolver.SIPUTZX)
            except social_video.SocialVideoError as alternate:
                if alternate.kind == "too_large":
                    raise
        if backup.kind != "gone":
            raise
        if direct.kind == "rate_limited":
            message = "Instagram 暂时限制下载，备用通道也找不到这条视频。请稍后重新识别。"
        elif direct.kind in {"login", "blocked", "gone"}:
            message = "暂时无法读取这条 Instagram 视频。请在 Instagram 确认原帖仍可播放。"
        else:
            raise
        raise social_video.SocialVideoError(message, direct.kind) from backup


def _fetch(payload):
    import yt_dlp
    from starlette.exceptions import HTTPException
    from app.services import social_video_photos as photos

    job_id, url = payload["job_id"], payload["url"]
    folder = _base() / job_id
    with _FOLDER_LOCK:
        try:
            _prune()
        except api.ApiError as exc:
            raise tools.ToolError(str(exc)) from exc
        folder.mkdir(mode=0o700)
    try:
        platform = social_video.platform_of(url)
        source, facebook_pictures = url, []
        if platform == "tiktok":
            url = photos.canonical(url)
            source = url
        elif platform == "facebook":
            from app.services.mobile_tuwen import _facebook_post_url

            parts = urlsplit(url)
            if _FACEBOOK_SHORT_VIDEO.fullmatch(parts.path) or parts.hostname == "fb.watch":
                source = _resolve_facebook_video_share(url)
            elif _facebook_post_url(url):
                source, facebook_pictures = _resolve_facebook_post(url)
        if facebook_pictures:
            with social_video._slot():
                social_video._pace(platform)
                file, info = _download_facebook_pictures(facebook_pictures, folder)
            suffix = "zip"
        elif platform == "tiktok" and "/photo/" in url:
            with social_video._slot(), yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                                                        "socket_timeout": 12, "retries": 1}) as ydl:
                social_video._pace(platform)
                info = photos.photo_info(ydl, url)
                media = photos.download_photos(info, folder, limit=LIMIT)
            file = Path(media["path"])
            suffix = "zip"
        else:
            info = _reuse_instagram(source, folder)
            if info is None and platform == "tiktok" and os.environ.get("KPOS_WORKSPACE") == "th":
                from app.services.tiktok_monitor import reuse

                info = reuse(source, folder)
            if info is None:
                try:
                    info = social_video.fetch(source, folder, timeout=120, max_bytes=LIMIT)
                except social_video.SocialVideoError as exc:
                    if platform != "instagram" or exc.kind not in {
                            "rate_limited", "blocked", "login", "gone", "failed", "network", "timeout"}:
                        raise
                    info = _instagram_fallback(source, folder, exc)
            file = Path(info["file"])
            suffix = file.suffix.lower().removeprefix(".")
            if suffix not in {"mp4", "mov", "webm", "mkv"}:
                raise tools.ToolError("文件格式暂不支持。")
        target = folder / f"media.{suffix}"
        file.replace(target)
        target.chmod(0o600)
        # No direct file paths or media/CDN URLs are sent back to the App.
        return {"platform": social_video.NAMES[platform], "title": info.get("title") or "",
                "description": info.get("description") or "", "author": info.get("uploader") or "",
                "publisher_verified": info.get("publisher_verified") is True,
                "source_url": url, "published": info.get("upload_date") or "", "duration": info.get("duration"),
                "photo_count": info.get("photo_count") if suffix == "zip" else None,
                "file_type": suffix, "bytes": target.stat().st_size}
    except (social_video.SocialVideoError, HTTPException) as exc:
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(exc, social_video.SocialVideoError) and exc.kind == "login" and platform == "facebook":
            raise tools.ToolError("Facebook 把服务器转到了登录页，请复制视频打开后的原始链接再试。") from exc
        raise tools.ToolError(str(exc.detail if isinstance(exc, HTTPException) else exc)) from exc
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _fetch_article_video(payload):
    result = _fetch(payload)
    job_id = payload["job_id"]
    folder = _base() / job_id
    try:
        suffix = result["file_type"]
        if suffix == "zip":
            raise tools.ToolError("这条链接是图集，请选择一个视频加入文章。")
        name = f"media.{suffix}"
        with (folder / name).open("rb") as handle:
            receipt = api._stage_upload_file(name, handle, payload["owner"], job_id)
        if receipt["kind"] != "video":
            raise tools.ToolError("素材不是可用视频，请换一条。")
        return {**result, "upload_id": receipt["upload_id"]}
    except api.ApiError as exc:
        raise tools.ToolError(str(exc)) from exc
    except OSError as exc:
        raise tools.ToolError("下载后未能保存视频，请重试。") from exc


@api._endpoint
async def submit(request):
    owner = await owner_for(request)
    body = await api._json(request)
    url = prepare(tools._bounded(body.get("text"), "链接或分享文字", maximum=4096))
    def check_storage():
        with _FOLDER_LOCK:
            _prune()

    attach = body.get("attach_video") is True
    if attach and os.environ.get("KPOS_WORKSPACE") != "th":
        raise api.ApiError("当前工作区未开放文章视频素材。", 404)
    await run_in_threadpool(check_storage)
    return tools._enqueue(owner, "download", {"url": url, "owner": owner},
                          _fetch_article_video if attach else _fetch)


@api._endpoint
async def file(request):
    owner = await owner_for(request)
    job_id = request.path_params["job_id"]
    if not _ID.fullmatch(job_id):
        raise api.ApiError("下载任务不存在。", 404)
    job = tools.job_for(owner, "download", job_id)
    if job["state"] != "done":
        raise api.ApiError("下载还没有完成。", 409)
    suffix = job["result"]["file_type"]
    path = _base() / job_id / f"media.{suffix}"
    if not path.is_file():
        raise api.ApiError("文件已过期，请重新下载。", 404)
    media = {"zip": "application/zip", "mp4": "video/mp4", "mov": "video/quicktime",
             "webm": "video/webm", "mkv": "video/x-matroska"}
    return FileResponse(path, filename=f"素材-{job_id[:8]}.{suffix}", media_type=media[suffix])


routes = [
    Route(f"{api.PREFIX}/tools/download", submit, methods=["POST"]),
    Route(f"{api.PREFIX}/tools/download/{{job_id}}/file", file, methods=["GET"]),
]
