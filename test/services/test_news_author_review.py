from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models import const
from app.models.schema import VideoParams
from app.services import news, news_author_review as author, news_jobs, news_narration_review as review


def test_approval_and_render_are_separate_owned_actions(monkeypatch, tmp_path):
    task_id = str(uuid4())
    folder = tmp_path / task_id
    folder.mkdir()
    draft = {"title": "公主在厦门展示泰服", "script": "这是一条需要作者确认的口播稿。",
             "notes": ["核对人物姓名。"], "report_date": "2026-12-03", "confirmed": False}
    (folder / "news-owner").write_text("editor")
    original = VideoParams(video_subject="https://thais.com/news-123/", news_source_url="https://thais.com/news-123/",
                           news_author_review=True)
    (folder / "news-job-request.json").write_text(original.model_dump_json())
    author.write(folder, draft)
    monkeypatch.setattr(news_jobs, "_folder", lambda _: folder)
    monkeypatch.setattr(news_jobs, "_jobs", {})
    status = {"state": const.TASK_STATE_AWAITING_REVIEW}
    monkeypatch.setattr(news_jobs, "get_status", lambda _: status)
    monkeypatch.setattr(news_jobs, "_save", lambda task, fields: status.update(fields))
    monkeypatch.setattr(news, "report_footer", lambda date: "泰国中文社12月3日报道。")
    queued, charged = [], []
    monkeypatch.setattr(news_jobs.webui_task._task_manager, "add_task", lambda *args: queued.append(args))
    monkeypatch.setattr("app.services.mobile_generation_points.charge", lambda *args: charged.append(args))

    with pytest.raises(ValueError, match="请先确认"):
        news_jobs.render_author_review(task_id, "editor")
    with pytest.raises(ValueError, match="不存在"):
        news_jobs.author_review(task_id, "other", title=draft["title"], script=draft["script"])

    news_jobs.author_review(task_id, "editor", title="公主在厦门亮相", script=draft["script"])
    assert not queued and not charged
    assert author.read(folder)["confirmed"] is True
    assert status["state"] == const.TASK_STATE_AWAITING_REVIEW
    news_jobs.render_author_review(task_id, "editor")
    news_jobs.render_author_review(task_id, "editor")
    assert len(queued) == len(charged) == 1
    confirmed = author.apply_confirmed(folder, original)
    assert confirmed.video_subject == "公主在厦门亮相"
    assert confirmed.video_script == draft["script"] + "泰国中文社12月3日报道。"
    assert confirmed.news_author_approved and not confirmed.news_author_review


def test_confirmed_upload_rebuilds_cards_from_edited_title_and_script(tmp_path):
    author.write(tmp_path, {"confirmed": True, "title": "核对后的标题",
                           "script": "核对后的口播。泰国中文社12月3日报道。", "report_date": "2026-12-03"})
    original = VideoParams(video_subject="原标题", news_manual_upload=True,
                           news_manual_text="原材料", news_manual_rewrite=True,
                           news_author_review=True, news_upload_preparation_id=str(uuid4()))

    confirmed = author.apply_confirmed(tmp_path, original)

    assert confirmed.video_subject == confirmed.news_manual_card_title == "核对后的标题"
    assert confirmed.news_manual_text == "核对后的口播。泰国中文社12月3日报道。"
    assert not confirmed.video_script and not confirmed.news_upload_preparation_id
    assert not confirmed.news_manual_rewrite and not confirmed.news_manual_signoff



@pytest.mark.parametrize("subject", ["公主在厦门展示泰服", "中国政府发布通知"])
def test_author_draft_waits_for_confirmation_with_only_style_notes(tmp_path, monkeypatch, subject):
    source = {"title": subject, "text": subject + "，原文给出了明确消息。"}
    params = SimpleNamespace(news_source_url="https://thais.com/news-123/", news_min_images=1,
                             news_script_style="standard", news_duration_seconds=45,
                             news_fixed_narration=None, video_script="")
    monkeypatch.setattr(news, "extract_article", lambda *a, **kw: source)
    monkeypatch.setattr(news, "translate_article", lambda article, *a, **kw: article)
    monkeypatch.setattr(news, "with_story_background", lambda article, params: article)
    monkeypatch.setattr(news, "report_footer", lambda date: "泰国中文社12月3日报道。")
    monkeypatch.setattr(news, "_display_news_title", lambda source, script: source["title"])
    monkeypatch.setattr(author.utils, "task_dir", lambda _: str(tmp_path))
    drafts = []

    def write(*args, **kwargs):
        drafts.append(args)
        assert kwargs["defer_review"]
        return "这是作者要看到的原始口播草稿。"

    def reject_audit(*args, **kwargs):
        pytest.fail("Writing an author draft called automatic narration review")

    monkeypatch.setattr(news, "draft_script", write)
    monkeypatch.setattr(review, "inspect", reject_audit)
    monkeypatch.setattr(review, "enabled", lambda: True)

    def style_check(packet, **kwargs):
        assert set(packet) == {"script"}
        assert kwargs["timeout"] == 20
        return {"notes": [{"rule": "opening", "quote": "这是作者要看到的原始口播草稿。",
                            "note": "请在第一句直接说出最新变化。"}]}

    monkeypatch.setattr(review, "answer", style_check)
    result = author.prepare("test", params, lambda _: None)
    assert result["state"] == const.TASK_STATE_AWAITING_REVIEW
    assert author.read(tmp_path)["notes"] == ["「这是作者要看到的原始口播草稿。」请在第一句直接说出最新变化。"]
    assert len(drafts) == 1


def test_manual_news_text_does_not_call_the_old_review_gate(monkeypatch):
    original = "男子在泰国被捕。他原获准停留至2570年11月4日。资料列明费用2500泰铢。"
    title = "一名男子在泰国被捕"
    recorded = []
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news, "translate_article", lambda article, *a: article)
    monkeypatch.setattr(news, "_validated_article", lambda article: article)

    def draft(article, seconds, report_date, **kwargs):
        assert article["text"] == original.replace("2570年", "2027年")
        assert kwargs["defer_review"]
        return "一名男子在泰国被捕，他原本获准停留至2027年11月4日。"

    def blocked(*args, **kwargs):
        pytest.fail("Pasted news text reached the retired manual-review gate")

    monkeypatch.setattr(news, "draft_script", draft)
    monkeypatch.setattr(review, "article_enabled", lambda: True)
    monkeypatch.setattr(review, "review_article", blocked)
    params = VideoParams(video_subject=title, news_manual_text=original, news_manual_upload=True,
                         news_manual_rewrite=True, news_duration_seconds=45)
    script, actual_title = news.draft_manual_text(params, save_draft=recorded.append)
    assert actual_title == title and script == recorded[0]
    assert params.news_manual_text == original


def test_existing_author_draft_hides_superseded_audit_notices(tmp_path):
    author.write(tmp_path, {"notes": ["口播句子过长或含括注外文。", "请核对人物姓名。"]})
    assert author.read(tmp_path)["notes"] == []


@pytest.mark.parametrize(("kind", "checked"), [("brief", True), ("deep", False)])
def test_one_minute_video_checks_style_and_full_depth_skips(kind, checked, monkeypatch):
    from app.services import news_deep, webui_task

    script = "泰国旅游局公布旅游券开放日期。泰国中文社12月3日报道。"
    params = VideoParams(video_subject="泰国旅游券", news_source_url="https://thais.com/news-123/",
                         news_deep=True, news_deep_kind=kind)
    monkeypatch.setattr(news_deep, "prepare_deep_params", lambda params, *args, **kwargs:
                       (params.model_copy(update={"video_script": script}), {}))
    monkeypatch.setattr(webui_task.tm, "start", lambda **kwargs: {"script": kwargs["params"].video_script})
    monkeypatch.setattr(review, "enabled", lambda: True)
    calls = []

    def inspect_style(script, *, style):
        calls.append((script, style))
        return {"status": "passed", "notes": []}

    monkeypatch.setattr(review, "inspect_style", inspect_style)
    assert webui_task._run_generation("style-check-" + kind, params, False) == {"script": script}
    assert calls == ([(script, "standard")] if checked else [])


def test_recovery_expires_legacy_auto_drafts_using_first_submission_time(tmp_path, monkeypatch):
    import json
    import os

    from app.services import automation_review

    now = news_jobs.time.time()
    cutoff = now - automation_review.WINDOW_SECONDS
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(news_jobs, "_folder", lambda task_id: tmp_path / task_id)
    monkeypatch.setattr(news_jobs.time, "time", lambda: now)

    def draft(*, automatic, confirmed=False):
        folder = tmp_path / str(uuid4())
        folder.mkdir()
        request = folder / "news-job-request.json"
        request.write_text("{}")
        os.utime(request, (cutoff, cutoff))
        (folder / "news-job-status.json").write_text(json.dumps({"state": const.TASK_STATE_AWAITING_REVIEW}))
        author.write(folder, {"automatic": automatic, "confirmed": confirmed})
        assert (folder / author.DRAFT_FILE).stat().st_mtime > cutoff
        return folder

    expired = draft(automatic=True)
    manual = draft(automatic=False)
    confirmed = draft(automatic=True, confirmed=True)
    news_jobs.expire_pending_author_reviews(tmp_path)

    status = news_jobs.get_status(expired.name)
    assert status["state"] == const.TASK_STATE_FAILED and status["cancelled"] and status["author_abandoned"]
    for folder in (manual, confirmed):
        assert news_jobs.get_status(folder.name)["state"] == const.TASK_STATE_AWAITING_REVIEW
