import json
from pathlib import Path
import shutil
import subprocess
import time

import pytest

from app.services import mobile_download as download
from app.services import social_video_instagram as embed

URL = "https://www.instagram.com/reel/DfdZQb8RsSP/"
MEDIA = "https://vxinstagram.com/media/public.mp4"


class Response:
    def __init__(self, body=b"", *, status=200, **headers):
        self.body, self.status_code, self.headers = body, status, headers

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, size):
        for index in range(0, len(self.body), size):
            yield self.body[index:index + size]


class Session:
    def __init__(self, responses):
        self.responses, self.calls, self.headers = list(responses), [], {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, url, **kwargs):
        self.calls.append(url)
        return self.responses.pop(0)


def page(code="DfdZQb8RsSP", media=MEDIA):
    return Response((f'<meta property="og:url" content="https://www.instagram.com/p/{code}/">'
                     f'<meta property="og:video:secure_url" content="{media}">'
                     '<meta property="og:title" content="Source name (@source.name)">'
                     '<meta property="og:description" content="Original caption &amp; ไทย">').encode())


@pytest.fixture(autouse=True)
def isolated_queue(tmp_path, monkeypatch):
    queue = tmp_path / "queue"
    queue.mkdir()
    monkeypatch.setattr(embed.social, "_root", lambda: queue)


@pytest.fixture
def movie(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg and ffprobe required")
    path = tmp_path / "fixture.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=360x640:rate=10", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "0.6", "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", str(path)],
                   check=True, capture_output=True)
    return path.read_bytes()


def use_session(monkeypatch, responses):
    session = Session(responses)
    monkeypatch.setattr(embed.requests, "Session", lambda: session)
    return session


def test_real_mp4_is_validated_and_source_metadata_survives(tmp_path, monkeypatch, movie):
    session = use_session(monkeypatch, [page(), Response(movie, **{
        "Content-Type": "video/mp4", "Content-Length": str(len(movie))})])
    info = embed.fetch(URL, tmp_path / "result")
    assert info["provider"] == "vxinstagram" and info["bytes"] == len(movie)
    assert (info["width"], info["height"]) == (360, 640)  # Actual file, not claimed OG dimensions.
    assert info["duration"] > 0 and info["codec"] == "h264"
    assert info["description"] == "Original caption & ไทย" and info["uploader_id"] == "source.name"
    assert "vxinstagram" not in info["url"] and info["quality_selection"] == 2
    assert Path(info["file"]).read_bytes() == movie and len(session.calls) == 2
    assert not list((tmp_path / "result").glob("*.part"))


@pytest.mark.parametrize("target", ["http://vxinstagram.com/media/a.mp4", "https://127.0.0.1/a",
    "https://vxinstagram.com.evil.test/a", "https://user@vxinstagram.com/a",
    "https://vxinstagram.com:443/a", "https://vxinstagram.com\\@evil.test/a"])
def test_untrusted_media_or_redirect_is_never_requested(target):
    session = Session([Response(status=302, Location=target)])
    with pytest.raises(embed.social.SocialVideoError):
        embed._read(session, MEDIA, 1000, time.monotonic() + 10, media=True)
    assert session.calls == [MEDIA]


def test_provider_limit_has_its_own_cooldown():
    with pytest.raises(embed.social.SocialVideoError, match="繁忙"):
        embed._read(Session([Response(status=429)]), MEDIA, 1000, time.monotonic() + 10)
    with embed.social._state() as state:
        assert state["cooldown:" + embed._KEY] > time.time()
        assert "cooldown:instagram" not in state
    with pytest.raises(embed.social.SocialVideoError, match="繁忙"):
        embed._pace()


def test_provider_distinguishes_missing_post_from_transient_failure(monkeypatch):
    monkeypatch.setattr(embed.time, "sleep", lambda _: None)
    session = Session([Response(status=503), Response(b"post")])
    assert embed._read(session, MEDIA, 1000, time.monotonic() + 10) == b"post"
    assert session.calls == [MEDIA, MEDIA]
    for status in (404, 410):
        session = Session([Response(status=status)])
        with pytest.raises(embed.social.SocialVideoError) as failure:
            embed._read(session, MEDIA, 1000, time.monotonic() + 10)
        assert failure.value.kind == "gone"
        assert session.calls == [MEDIA]


def test_instagram_cooldown_with_missing_fallback_explains_both(tmp_path, monkeypatch):
    monkeypatch.delenv("KPOS_WORKSPACE", raising=False)
    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(download, "_prune", lambda: None)

    def limited(*args, **kwargs):
        raise embed.social.SocialVideoError("direct cooldown", "rate_limited")

    monkeypatch.setattr(download.social_video, "fetch", limited)
    session = use_session(monkeypatch, [Response(status=404)])
    with pytest.raises(download.tools.ToolError, match="限制下载，备用通道也找不到"):
        download._fetch({"job_id": "e" * 32, "url": URL})
    assert len(session.calls) == 1
    assert not (tmp_path / "downloads" / ("e" * 32)).exists()


def test_thailand_tries_documented_resolver_after_embed_miss(tmp_path, monkeypatch, movie):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(download, "_prune", lambda: None)

    def limited(*args, **kwargs):
        raise embed.social.SocialVideoError("direct cooldown", "rate_limited")

    monkeypatch.setattr(download.social_video, "fetch", limited)
    media_url = "https://media.sssinstagram.com/get?signature=example"
    metadata = Response(json.dumps({"status": True, "data": {
        "source": URL, "title": "Original caption", "username": "original.poster",
        "takenAt": "2026-11-24T17:09:17Z", "media": [
            {"type": "mp4", "quality": 720, "url": "https://untrusted.test/get"},
            {"type": "mp4", "quality": 1080, "url": "https://media.sssinstagram.com/get?quality=1080"},
            {"type": "mp4", "quality": 540, "url": media_url},
        ],
    }}).encode())
    session = use_session(monkeypatch, [Response(status=404), metadata,
                                      Response(movie, **{"Content-Type": "video/mp4"})])
    result = download._fetch({"job_id": "e" * 32, "url": URL})
    assert result["author"] == "original.poster"
    assert result["description"] == "Original caption" and result["published"] == "20261124"
    assert result["bytes"] == len(movie) and result["source_url"] == URL
    assert session.calls[1].startswith("https://api.siputzx.my.id/api/d/sssinstagram?url=")
    assert session.calls[2:] == [media_url]


def test_documented_resolver_rejects_mismatched_source(tmp_path, monkeypatch):
    data = Response(json.dumps({"status": True, "data": {
        "source": "https://www.instagram.com/reel/AnotherVideo/", "media": [],
    }}).encode())
    session = use_session(monkeypatch, [data])
    with pytest.raises(embed.social.SocialVideoError, match="未能确认"):
        embed.fetch(URL, tmp_path / "result", provider=embed.SIPUTZX)
    assert len(session.calls) == 1
    assert not list((tmp_path / "result").iterdir())


@pytest.mark.parametrize("failure", ["length", "stream_limit", "truncated", "html", "bad_mp4", "wrong_post"])
def test_failed_or_incorrect_downloads_are_not_saved(tmp_path, monkeypatch, failure):
    body = b"\x00\x00\x00\x20ftypisom" + b"x" * 3000
    meta = page("OtherPost" if failure == "wrong_post" else "DfdZQb8RsSP")
    headers = {"Content-Type": "text/html" if failure == "html" else "video/mp4"}
    if failure in {"length", "truncated"}:
        headers["Content-Length"] = str(len(body) + 1)
    use_session(monkeypatch, [meta, Response(body, **headers)])
    limit = 1000 if failure in {"length", "stream_limit"} else 10000
    with pytest.raises(embed.social.SocialVideoError):
        embed.fetch(URL, tmp_path / "result", max_bytes=limit)
    assert not list((tmp_path / "result").iterdir())


def test_instagram_direct_cooldown_automatically_uses_fallback(tmp_path, monkeypatch, movie):
    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(download, "_prune", lambda: None)
    monkeypatch.setattr(download.social_video, "fetch", lambda *a, **k: (_ for _ in ()).throw(
        embed.social.SocialVideoError("direct cooldown", "rate_limited")))
    session = use_session(monkeypatch, [page(), Response(movie, **{"Content-Type": "video/mp4"})])
    result = download._fetch({"job_id": "b" * 32, "url": URL})
    assert result["bytes"] == len(movie) and result["source_url"] == URL
    assert result["platform"] == "Instagram" and result["file_type"] == "mp4"
    assert not any(key in result for key in ("file", "provider", "video_url"))
    # A second request reuses the completed file without contacting either service.
    assert download._fetch({"job_id": "c" * 32, "url": URL})["bytes"] == len(movie)
    assert len(session.calls) == 2


@pytest.mark.parametrize("url,kind", [(URL, "too_large"), (URL, "busy"),
    ("https://x.com/user/status/1234", "rate_limited")])
def test_limits_and_other_platforms_never_invoke_instagram_fallback(tmp_path, monkeypatch, url, kind):
    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(download, "_prune", lambda: None)
    monkeypatch.setattr(download.social_video, "fetch", lambda *a, **k: (_ for _ in ()).throw(
        embed.social.SocialVideoError("expected failure", kind)))
    monkeypatch.setattr(embed, "fetch", lambda *a, **k: pytest.fail("must not fall back"))
    with pytest.raises(download.tools.ToolError, match="expected failure"):
        download._fetch({"job_id": "d" * 32, "url": url})
    assert not (tmp_path / "downloads" / ("d" * 32)).exists()
