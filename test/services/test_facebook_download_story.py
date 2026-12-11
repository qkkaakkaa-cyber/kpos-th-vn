from urllib.parse import urlsplit

import pytest

from app.services import mobile_download as download


STORY = "https://www.facebook.com/story.php?id=12345&story_fbid=67890"
POST = "https://www.facebook.com/12345/posts/67890/"
VIDEO = "https://www.facebook.com/12345/videos/%E0%B8%95/67890/"
REDIRECT = "/login/?next=post"


class Response:
    def __init__(self, location=None):
        self.is_redirect = location is not None
        self.status_code = 302 if self.is_redirect else 200
        self.headers = {"Location": location} if self.is_redirect else {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_legacy_story_retry_resolves_public_video(monkeypatch, tmp_path):
    requests = []
    responses = {STORY: Response(REDIRECT), POST: Response(VIDEO), VIDEO: Response()}

    def get(url, **kwargs):
        requests.append(url)
        assert kwargs.get("allow_redirects") is False
        return responses[url]

    def fetch(url, folder, **kwargs):
        assert url == VIDEO
        file = folder / "video.mp4"
        file.write_bytes(b"video")
        return {"file": file}

    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(download.requests, "get", get)
    monkeypatch.setattr(download.social_video, "fetch", fetch)
    result = download._fetch({"job_id": "a" * 32, "url": download.prepare(STORY)})

    assert requests == [STORY, POST, VIDEO]
    assert result["source_url"] == STORY
    assert result["file_type"] == "mp4"
    assert (tmp_path / ("a" * 32) / "media.mp4").read_bytes() == b"video"


def test_login_retry_preserves_legacy_embed_and_never_requests_login(monkeypatch):
    requests = []
    responses = {STORY: Response(REDIRECT), POST: Response(STORY)}

    def get(url, **kwargs):
        requests.append(url)
        return responses[url]

    monkeypatch.setattr(download.requests, "get", get)
    monkeypatch.setattr(download, "_facebook_embedded_media", lambda _: ("", []))
    with pytest.raises(download.social_video.SocialVideoError) as error:
        download._resolve_facebook_post(STORY)
    assert error.value.kind == "login"
    assert requests == [STORY, POST, STORY]

    monkeypatch.setattr(download, "_facebook_embedded_media", lambda url: (VIDEO, []) if url == STORY else ("", []))
    assert download._resolve_facebook_post(STORY) == (VIDEO, [])


@pytest.mark.parametrize("query", ["story_fbid=67890", "id=12345&story_fbid=%2Flogin", "id=abc&story_fbid=67890"])
def test_story_permalink_requires_numeric_owner_and_valid_post(query):
    assert not download._facebook_story_permalink(urlsplit(f"https://www.facebook.com/story.php?{query}"))
