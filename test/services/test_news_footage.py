import json
from unittest.mock import patch

import pytest
import requests

from app.services import news_footage as footage


ARTICLE = {
    "url": "https://thais.com/news-224309/",
    "title": "光伏补贴",
    "text": "财政部公布500亿泰铢光伏补贴计划。",
    "published_date": "2026-10-22",
}
URL = "https://www.facebook.com/thairath/videos/123456"


@pytest.mark.parametrize(
    "url",
    [
        "https://facebook.com.evil.test/thairath/videos/1",
        "http://www.facebook.com/thairath/videos/1",
        "https://user:secret@www.facebook.com/thairath/videos/1",
        "https://www.facebook.com/otherpublisher/videos/1",
        "https://www.facebook.com/thairathevil/videos/1",
    ],
)
def test_only_configured_facebook_publishers_are_accepted(url):
    assert footage.publisher_source(url) is None


def test_old_undated_and_invalid_dates_cannot_become_news_footage():
    info = {"duration": 30, "upload_date": "20261022"}
    assert footage.valid_metadata(info, URL, "2026-10-22")["publisher"] == "thairath"
    for change in (
        {"upload_date": "20251022"},
        {"upload_date": "20261399"},
        {"upload_date": ""},
        {"timestamp": 1e100},
    ):
        assert footage.valid_metadata({**info, **change}, URL, "2026-10-22") is None


def test_same_event_requires_explicit_boolean_true():
    with patch.object(
        footage.llm, "_generate_response", return_value='{"same_event": "true"}'
    ):
        assert not footage._same_event(ARTICLE, {}, 1)


def test_search_failure_preserves_original_image_workflow_and_records_status(tmp_path):
    with (
        patch.object(footage.utils, "task_dir", return_value=str(tmp_path)),
        patch.object(footage.utils, "storage_dir", return_value=str(tmp_path)),
        patch.dict(footage.config.app, {"moonshot_api_key": "test-only"}),
        patch.object(footage.llm, "_generate_response", return_value="ข่าวพลังงาน"),
        patch.object(
            footage.requests,
            "post",
            side_effect=requests.ConnectionError("unavailable"),
        ),
    ):
        result = footage.find_footage("test", ARTICLE)
    assert result["files"] == []
    assert "原文图片" in result["status"]
    assert json.loads((tmp_path / "facebook-materials.json").read_text())["files"] == []


def test_wrong_event_is_not_downloaded(tmp_path):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"search_results": [{"url": URL}]}).encode()
    with (
        patch.object(footage.utils, "task_dir", return_value=str(tmp_path)),
        patch.object(footage.utils, "storage_dir", return_value=str(tmp_path)),
        patch.dict(footage.config.app, {"moonshot_api_key": "test-only"}),
        patch.object(footage.llm, "_generate_response", return_value="ข่าวพลังงาน"),
        patch.object(footage.requests, "post", return_value=response),
        patch.object(
            footage,
            "_metadata",
            return_value={"duration": 30, "upload_date": "20261022"},
        ),
        patch.object(footage, "_same_event", return_value=False),
        patch.object(footage, "_run_downloader") as downloader,
    ):
        assert footage.find_footage("test", ARTICLE)["files"] == []
    downloader.assert_not_called()
