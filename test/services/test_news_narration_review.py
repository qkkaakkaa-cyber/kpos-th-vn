import json
from types import SimpleNamespace

import pytest

from app.services import mobile_oneclick, news_link_narration as story, news_narration_review as review


def test_editor_draft_reviews_pasted_original_without_requiring_padding(tmp_path, monkeypatch):
    from app.services import news

    monkeypatch.setattr(news, "BRAND", "泰国中文社")
    body = "北码头下午两点加开一班渡轮。"
    title = "北码头加开渡轮"
    packets = []

    def approve(packet):
        packets.append(packet)
        return {"decision": review.PASS, "issues": [], "risks": [], "human_note": ""}

    approved_title, approved_script = review.review_article(
        {"text": body}, title, body, 60, "2026-12-03", None, root=tmp_path,
        editor_owner="staff", draft_body_limit=100, history=[], ask=approve,
    )
    assert approved_title == title
    assert approved_script.startswith(body)
    assert packets[0]["original"]["publisher"] == "编辑提供的原稿"
    [record] = list(tmp_path.glob("*.json"))
    assert json.loads(record.read_text())["owner"] == "staff"

NOW = 1796288400
FOOTER = "泰国中文社12月3日报道。"
TITLE = "公交新增周末班次"
SCRIPT = "公交公司宣布周六增开一班。新增班次下午两点从北门发车，票价照旧。"
FOUND = {"title": TITLE, "description": SCRIPT, "author": "公交公司", "publisher_verified": True,
         "published": "20261203"}
URL = "https://www.instagram.com/reel/ABC123/"


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    monkeypatch.setattr(story, "SITE_HOST", "thais.com")
    monkeypatch.setattr(review, "enabled", lambda: True)
    monkeypatch.setattr(review, "_root", lambda: tmp_path)
    monkeypatch.setattr(review, "source_links", lambda found: [])
    monkeypatch.setattr("app.services.news.report_footer", lambda day: FOOTER)
    return tmp_path


def draft(**extra):
    return {"should_generate_narration": True, "footage_type": "B", "title": TITLE, "script": SCRIPT,
            "caption": "", "review_items": [], **extra}


def run(generate, *, found=FOUND, history=(), stage=lambda _: None):
    seconds = len(review.spoken_script(draft(), FOOTER)) / 4
    data, *_ = story.write(found, {"duration": seconds}, {"text": ""}, {}, URL,
                           ask=generate, now=NOW, history=list(history), owner="editor", stage=stage)
    return data


def records(root):
    return [json.loads(path.read_text()) for path in root.glob("*.json")]


def test_separate_model_gets_source_draft_completed_history_and_terms(workflow, monkeypatch):
    def inspect(packet):
        assert packet["original"]["description"] == SCRIPT
        assert packet["draft"]["script"].endswith(FOOTER)
        assert packet["recent_completed"][0]["id"] == "prior"
        assert packet["translations"]["ชุดไทย"] == "泰服"
        assert "上一版" not in str(packet)
        return review.verdict(review.PASS)

    monkeypatch.setattr(review, "answer", inspect)
    data = run(lambda prompt, timeout: draft(), history=[{"id": "prior", "title": "以往稿件", "script": "已出片"}])
    assert data["should_generate_narration"]
    assert data["narration_review"]["decision"] == review.PASS
    assert records(workflow)[0]["final"] == "进入出片"


def test_human_decision_does_not_invoke_deepseek(workflow, monkeypatch):
    def unused(*args, **kwargs):
        pytest.fail("Human-authorized narration called the automatic reviewer")

    monkeypatch.setattr(review, "answer", unused)
    result, *_ = story.write(FOUND, {"duration": 25}, {"text": ""}, {}, URL,
                            ask=lambda *args, **kwargs: draft(), now=NOW, history=[], human_review=True)
    assert result["should_generate_narration"]
    assert not records(workflow)


def test_no_material_is_manual_without_either_model(workflow, monkeypatch):
    def unused(*args, **kwargs):
        pytest.fail("missing source called a model")

    monkeypatch.setattr(review, "answer", unused)
    result = run(unused, found={"publisher": "unknown"})
    assert not result["should_generate_narration"]
    assert result["narration_review"]["decision"] == review.MANUAL
    assert records(workflow)[0]["rounds"][0]["risks"] == [25]


def test_fail_after_two_rewrites_keeps_all_three_rounds(workflow, monkeypatch):
    messages = []

    def generate(prompt, timeout):
        messages.append(prompt)
        return draft()

    def inspect(packet):
        return review.verdict(review.REWRITE, [{"rule": 2, "sentence": TITLE,
            "evidence": "原始材料中没有", "problem": "测试中的来源不匹配。"}])

    monkeypatch.setattr(review, "answer", inspect)
    result = run(generate)
    assert len(messages) == 3 and "测试中的来源不匹配" in messages[1]
    assert result["narration_review"]["decision"] == review.MANUAL
    row, = records(workflow)
    assert row["final"] == review.MANUAL
    assert [attempt["decision"] for attempt in row["rounds"]] == [review.REWRITE] * 3


def test_risk_goes_to_manual_immediately_even_when_model_approves(workflow, monkeypatch):
    monkeypatch.setattr(review, "answer", lambda _: review.verdict(review.PASS))
    result = run(lambda *args, **kw: draft(), found={**FOUND, "publisher_verified": False})
    assert result["narration_review"]["decision"] == review.MANUAL
    assert result["narration_review"]["risks"] == [25]
    assert len(records(workflow)[0]["rounds"]) == 1


def test_invalid_model_output_fails_closed(workflow, monkeypatch):
    monkeypatch.setattr(review, "answer", lambda _: {**review.verdict(review.PASS), "rewritten_script": "新稿"})
    result = run(lambda *args, **kw: draft())
    assert result["narration_review"]["decision"] == review.MANUAL


def test_render_admission_uses_exact_reviewed_copy_and_owner(workflow, monkeypatch):
    monkeypatch.setattr(review, "answer", lambda _: review.verdict(review.PASS))
    result = run(lambda *args, **kw: draft())
    receipt = {"id": result["narration_review"]["id"], "footer": FOOTER,
               "identity": review.identity(TITLE, review.spoken_script(draft(), FOOTER))}
    params = SimpleNamespace(video_materials=[SimpleNamespace(source_info={"narration_review": receipt})],
        news_manual_text=SCRIPT, news_manual_rewrite=False, video_subject=TITLE, news_manual_signoff=True)
    params.model_copy = lambda update: SimpleNamespace(**{**vars(params), **update})
    checked = review.render_params(params, "editor")
    assert checked.news_manual_text.endswith(FOOTER) and not checked.news_manual_signoff
    with pytest.raises(ValueError, match="未通过审核"):
        review.render_params(params, "other")
    params.news_manual_text += "多一班。"
    with pytest.raises(ValueError, match="未通过审核"):
        review.render_params(params, "editor")


def test_style_agent_unavailable_still_stages_main_link(workflow, monkeypatch):
    monkeypatch.setattr(story, "describe_footage", lambda *_: {})
    monkeypatch.setattr(story, "completed_history", lambda _: [])
    monkeypatch.setattr(story, "remember", lambda *_: True)
    monkeypatch.setattr(review, "answer", lambda *_args, **_kw: {"decision": review.MANUAL})
    monkeypatch.setattr(mobile_oneclick, "_answer", lambda *args, **kw: draft())
    duration = len(review.spoken_script(draft(), FOOTER)) / 4
    result = mobile_oneclick._newsroom_story(workflow / "media.mp4", {"owner": "editor"},
        FOUND, {"duration": duration, "width": 1080, "height": 1920}, {"text": ""}, URL,
        lambda *_args: "upload", lambda _: None)
    assert result["upload_id"] == "upload" and result["script"] == SCRIPT + FOOTER
    assert result["style_check"] == {"status": "unavailable", "notes": []}


@pytest.mark.parametrize("risk", [19, 21, 22, 23, 24, 25, 26])
def test_every_reported_risk_routes_to_manual(workflow, monkeypatch, risk):
    monkeypatch.setattr(review, "answer", lambda _: review.verdict(review.MANUAL, risks=[risk], note="编辑核对风险。"))
    result = run(lambda *args, **kw: draft())
    assert not result["should_generate_narration"]
    assert result["narration_review"]["decision"] == review.MANUAL
    assert records(workflow)[0]["rounds"][0]["risks"] == [risk]


def test_main_monitor_caption_route_checks_only_style_before_staging(workflow, monkeypatch):
    from contextlib import contextmanager

    url = "https://www.tiktok.com/@verified/video/123456"
    duration = len(review.spoken_script(draft(), FOOTER)) / 4
    facts = {"duration": duration, "width": 1080, "height": 1920}
    approvals = []

    @contextmanager
    def prepared(*args):
        yield workflow / "clip.mp4", {**FOUND, "source_url": url}, facts, {"text": ""}

    def register(path, owner):
        approvals.append(owner)
        return "a" * 32

    monkeypatch.setattr(mobile_oneclick, "_prepared_source", prepared)
    monkeypatch.setattr(story, "describe_footage", lambda *_: {})
    monkeypatch.setattr(story, "completed_history", lambda _: [])
    monkeypatch.setattr(story, "remember", lambda *_: True)
    monkeypatch.setattr(mobile_oneclick, "_answer", lambda *args, **kw: draft())
    monkeypatch.setattr(review, "answer", lambda packet, **kw: {"notes": []} if set(packet) == {"script"} else pytest.fail(packet))
    result = mobile_oneclick._recognise({"owner": "tiktok-auto", "url": url, "style": "standard",
                                       "caption_only": True}, register=register)
    assert result["script_basis"] == "title_description"
    assert result["upload_id"] == "a" * 32
    assert approvals == ["tiktok-auto"]
    assert result["style_check"]["status"] == "passed"


def test_style_notes_preserve_official_footer_and_normal_scene_wording(workflow):
    script = "画面里，泰国旅游局公布注册日期。现场设有登记柜台。" + FOOTER
    rows = [
        {"rule": "wording", "quote": "画面里，泰国旅游局公布注册日期。", "note": "直接说主体和动作。"},
        {"rule": "wording", "quote": "现场设有登记柜台。", "note": "不要提现场。"},
        {"rule": "ending", "quote": FOOTER, "note": "删除报道两字。"},
    ]
    assert review.inspect_style(script, ask=lambda _: {"notes": rows}) == {
        "status": "notes", "notes": ["「画面里，泰国旅游局公布注册日期。」直接说主体和动作。"],
    }

def test_royalty_name_mention_does_not_create_a_review_block():
    title = "思蕊梵娜瓦瑞公主在厦门亮相"
    script = title + "。泰国国王之女身着泰服。"+FOOTER
    source = {"title": title, "description": script, "duration_seconds": len(script)/4,
              "publisher_verified": True}
    draft = {"title": title, "script": script}
    for response in (review.verdict(review.PASS),
                     review.verdict(review.MANUAL, risks=[20], note="涉及泰国王室")):
        assert review.inspect(source, draft, [], {}, FOOTER,
                              ask=lambda _: response)["decision"] == review.PASS


def test_person_name_mismatch_needs_verbatim_evidence_for_manual():
    title = "诗丽吉公主在厦门亮相"
    script = title + "。" + FOOTER
    source = {"title": "思蕊梵娜瓦瑞公主在厦门亮相", "duration_seconds": len(script)/4,
              "publisher_verified": True}
    draft = {"title": title, "script": script}
    issue = review._issue(20, "诗丽吉", "用错人名", "思蕊梵娜瓦瑞公主")
    result = review.inspect(source, draft, [], {}, FOOTER,
        ask=lambda _: review.verdict(review.MANUAL, [issue], note="姓名错误"))
    assert result["decision"] == review.MANUAL and "思蕊梵娜瓦瑞" in result["human_note"]
    result = review.inspect(source, draft, [], {}, FOOTER,
        ask=lambda _: review.verdict(review.MANUAL, [{**issue, "evidence": "王室相关"}], note="人名待定"))
    assert result["decision"] == review.PASS
