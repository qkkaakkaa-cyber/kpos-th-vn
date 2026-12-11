from datetime import datetime as RealDatetime, timezone
import json

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import editor_publication_copy as copy, mobile_editor_tools as tools
from app.services import mobile_api, mobile_tuwen_editorial as editorial
from app.services.news_auth import StaffStore


def finish(body, platform="xiaohongshu", ask=None, title="曼谷警方通报"):
    return copy.finish({"title": title, "text": body}, source=body, platform=platform,
                       day="2026-11-19", ask=ask or (lambda *_a, **_kw: pytest.fail("unnecessary retry")))


@pytest.mark.parametrize("platform", ["xiaohongshu", "channels"])
def test_exact_boundary_includes_title_spaces_footer_and_emoji(platform):
    title = "新闻😀"
    overhead = copy.count(title + "\n\n\n\n" + copy.footer("2026-11-19"))
    body = "文" * (1000 - overhead)
    result = finish(body, platform, title=title)
    assert result["publication_chars"] == 1000
    assert copy.count(result["title"] + "\n\n" + result["text"]) == 1000
    assert result["text"].endswith("泰国中文社11月19日报道 #泰国中文社")


def test_overflow_is_rewritten_with_original_facts_not_sliced():
    calls = []
    def ask(prompt, **_):
        calls.append(prompt)
        return {"title": "警方通报", "text": "警方称，涉案金额为133万元，案件仍在调查。"}
    result = finish("据警方通报。" * 220 + "涉案金额为133万元，案件仍在调查。", ask=ask)
    assert len(calls) == 1 and "133万元" in calls[0]
    assert "133万元" in result["text"] and "案件仍在调查。" in result["text"]
    assert result["publication_chars"] <= 1000


def test_publication_corrects_internal_attribution_and_keeps_named_source(monkeypatch):
    monkeypatch.setattr(copy, "SITE_HOST", "thais.com")
    calls = []

    def ask(prompt, **_):
        calls.append(prompt)
        return {"title": "堤坝检查", "text": "市政府表示，工作人员已检查12处堤坝。"}

    result = finish("据原视频配文，市政府表示，工作人员已检查12处堤坝。", ask=ask)
    assert len(calls) == 1 and "改成本站报道口吻" in calls[0]
    assert "原视频配文" not in result["text"] and "市政府表示" in result["text"]
    text = "警方发布的监控视频显示，水位仍在上升。"
    assert finish(text)["text"].startswith(text)
    with pytest.raises(ValueError, match="内部素材表述"):
        finish("據原影片配文，市政府表示已检查12处堤坝。", ask=lambda *_a, **_kw: {
            "title": "检查堤坝", "text": "原影片配文稱，市政府已检查12处堤坝。"
        })


def test_persistent_overflow_is_bounded_and_not_returned_as_success():
    calls = []
    def ask(*_, **__):
        calls.append(1)
        return {"title": "新闻", "text": "文" * 1001}
    with pytest.raises(ValueError, match="超过字数限制"):
        finish("文" * 1001, ask=ask)
    assert len(calls) == 2


def test_footer_is_replaced_once_without_rewriting_event_dates():
    result = finish("事件发生在2012年至2017年。泰国中文社11月18日报道。\n#泰国中文社\n"
                    "泰国中文社2026年11月18日报道。 #泰国中文社")
    assert result["text"] == "事件发生在2012年至2017年。\n\n泰国中文社11月19日报道 #泰国中文社"


def test_full_douyin_is_not_capped_or_truncated():
    source = "警方表示，调查仍在进行，现阶段未公布完整姓名。\n" * 65
    result = finish(source, "douyin")
    assert result["publication_chars"] > 1000
    assert copy.body_without_signoff(result["text"]) == source.strip()


def test_publication_day_uses_bangkok_midnight(monkeypatch):
    class FrozenDatetime(RealDatetime):
        @classmethod
        def now(cls, tz=None):
            return RealDatetime(2026, 11, 18, 17, 1, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(copy, "datetime", FrozenDatetime)
    assert copy.publication_date() == "2026-11-19"


@pytest.mark.parametrize("platform", ["xiaohongshu", "channels", "douyin"])
def test_rewrite_adds_platform_footer_and_keeps_real_number_warnings(monkeypatch, platform):
    prompts = []
    def ask(prompt, **_):
        prompts.append(prompt)
        return {"title": "堤坝检查", "text": "市政府称已检查15处堤坝。"}
    monkeypatch.setattr(editorial, "_ask", ask)
    result = tools._restyle({"text": "市政府称已检查12处堤坝，目前仍在继续排查。", "styles": ["standard"],
                             "form": "article", "platform": platform, "target_chars": 50,
                             "report_date": "2026-11-19"})["variants"][0]
    assert result["platform"] == platform
    assert result["text"].endswith(copy.footer("2026-11-19"))
    assert [issue["value"] for issue in result["check"]] == ["15"]
    if platform == "douyin":
        assert "正文控制在50字以内" not in prompts[0] and "不主动缩短" in prompts[0]


def test_existing_generic_rewrite_remains_unchanged(monkeypatch):
    monkeypatch.setattr(editorial, "_ask", lambda *_a, **_kw: {"title": "检查堤坝", "text": "市政府检查12处堤坝。"})
    [result] = tools._restyle({"text": "市政府检查12处堤坝，工作人员继续排查。", "styles": ["standard"], "form": "article"})["variants"]
    assert result["text"] == "市政府检查12处堤坝。"
    assert "platform" not in result and result["check"] == []


@pytest.mark.parametrize("platform", ["xiaohongshu", "channels", "douyin"])
def test_finished_draft_uses_same_guards_and_no_duplicate_tags(monkeypatch, platform):
    monkeypatch.setattr(editorial, "_ask", lambda *_a, **_kw: {
        "title": "检查堤坝", "text": "市政府检查12处堤坝。", "tags": ["泰国中文社", "泰国新闻"]})
    result = tools._platform({"title": "检查堤坝", "text": "市政府检查12处堤坝。", "platform": platform,
                              "report_date": "2026-11-19"})
    assert result["text"].count("#泰国中文社") == 1 and result["tags"] == []
    assert result["check"] == []
    assert result["publication_chars"] == copy.count(result["title"] + "\n\n" + result["text"])


def test_restyle_request_validates_platform_and_captures_server_date(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_EDITOR_TOOLS", "1")
    store = StaffStore(tmp_path / "staff.sqlite")
    store.configure_admin("mika", "test-password")
    store.create_staff("mika", employee_id="6612345")
    monkeypatch.setattr(mobile_api, "_store", lambda: store)
    monkeypatch.setattr(copy, "publication_date", lambda: "2026-11-19")
    monkeypatch.setattr(tools, "_enqueue", lambda owner, kind, payload, function: tools.JSONResponse(payload))
    with TestClient(Starlette(routes=[*mobile_api.routes, *tools.routes])) as client:
        token = client.post("/api/mobile/v1/login", json={"employee_id": "6612345"}).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        url = "/api/mobile/v1/tools/restyle"
        payload = {"text": "市政府称正在检查堤坝，工作人员持续排查。", "styles": ["standard"], "form": "article"}
        for bad in ["facebook", [], {"platform": "channels"}, 12]:
            assert client.post(url, json={**payload, "platform": bad}, headers=headers).status_code == 400
        response = client.post(url, json={**payload, "platform": "channels", "report_date": "1999-01-01"}, headers=headers)
        assert response.status_code == 200
        assert response.json()["report_date"] == "2026-11-19"
        assert response.json()["platform"] == "channels"
        assert client.post(url, json=payload).status_code == 401
