from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from streamlit.testing.v1 import AppTest

from app.ui import news, news_script


SCRIPT = "曼谷警方在公寓查获125罐笑气，并将涉案男子移交当地警察局继续处理。"


def _record(tmp_path, kind="same_event"):
    picture = tmp_path / "candidate.jpg"
    Image.new("RGB", (320, 180), "purple").save(picture)
    return {"id": str(uuid4()), "status": "ready", "script": SCRIPT,
            "digest": news_script.review.script_digest(SCRIPT), "event_date": "",
            "research_version": news_script.review.CASE_REVIEW_VERSION,
            "candidates": [{"id": uuid4().hex, "kind": "image", "platform": "新闻配图",
                            "title": "警方查获笑气", "source_url": "https://thais.com/news-1/",
                            "publisher": "泰国中文社", "date": "2026-10-21", "poster": str(picture),
                            "file": str(picture), "review": kind, "reason": "具体事件的关联核对。"}]}


def _app(record):
    app = AppTest.from_string("from app.ui.news import render_news_workspace\nrender_news_workspace()")
    app.session_state["news_employee_id"] = "employee-a"
    app.session_state["news_import_mode"] = "script"
    app.session_state["news_manual_review_id"] = record["id"]
    app.session_state["news_manual_script"] = SCRIPT
    return app


def test_one_click_uses_editor_selection_without_user_checkboxes(tmp_path):
    record = _record(tmp_path)
    with (patch.object(news_script.review, "get_review", return_value=record),
          patch.object(news_script.review, "searching", return_value=False),
          patch.object(news_script.review, "submit_automatic_generation") as submit,
          patch.object(news, "_load_feeds") as feeds,
          patch.object(news.config, "try_save_config")):
        app = _app(record).run()
        assert not app.exception
        assert app.button_group(key="news_import_mode").options == ["中文社模式", "公众号模式", "智能剪辑"]
        assert app.text_area(key="news_manual_clues").value == ""
        assert app.text_area(key="news_manual_video_links").value == ""
        assert app.selectbox(key="news_manual_duration").value == 60
        assert not app.checkbox and not app.radio
        submit.assert_not_called()
        app.button(key="news_manual_generate").click().run()
        assert not app.exception
        submit.assert_called_once()
        assert submit.call_args.args[1]["settings"]["news_duration_seconds"] == 60
        assert submit.call_args.args[1]["edit_mode"] == "图文剪辑"
        feeds.assert_not_called()


def test_changed_clues_trigger_new_research_instead_of_using_stale_materials(tmp_path):
    record = _record(tmp_path)
    with (patch.object(news_script.review, "get_review", return_value=record),
          patch.object(news_script.review, "searching", return_value=False),
          patch.object(news_script.review, "start_search", return_value=str(uuid4())) as search,
          patch.object(news_script.review, "submit_automatic_generation") as submit,
          patch.object(news.config, "try_save_config")):
        app = _app(record).run()
        app.text_area(key="news_manual_clues").set_value("查清警方追查供应链的起因").run()
        assert not app.exception
        assert any("输入已修改" in item.value for item in app.caption)
        app.button(key="news_manual_generate").click().run()
        assert not app.exception
        assert search.call_args.kwargs["research"] is True
        assert search.call_args.kwargs["clues"] == "查清警方追查供应链的起因"
        assert search.call_args.kwargs["generation_request"]["owner"] == "employee-a"
        submit.assert_not_called()


def test_wechat_and_news_modes_keep_the_original_url_input():
    with patch.object(news.config, "try_save_config"):
        app = AppTest.from_string("from app.ui.news import render_news_workspace\nrender_news_workspace()")
        app.session_state["news_import_mode"] = "wechat"
        app.run()
        assert not app.exception
        assert app.text_input(key="news_article_url").label == "公众号文章链接"
        assert app.button(key="news_generate_video")
        assert not app.text_area


def test_text_clues_and_three_platform_links_restore_with_the_review():
    identity = str(uuid4())
    record = {"id": identity, "script": SCRIPT, "input_script": "拉廊山洪男童遇难", "event_date": "",
              "clues": "查清事故时间和官方救援进展", "source_video_urls": ["https://x.com/ThaiPBS/status/123"]}
    with patch.object(news_script.review, "get_review", return_value=record):
        app = AppTest.from_string("from app.ui import news_script as ui\nui.restore()\nui.render_input()")
        app.query_params["news_review"] = identity
        app.session_state["news_employee_id"] = "employee-a"
        app.run()
        assert not app.exception
        assert app.text_area(key="news_manual_script").value == record["input_script"]
        assert app.text_area(key="news_manual_clues").value == record["clues"]
        assert app.text_area(key="news_manual_video_links").value == record["source_video_urls"][0]


def test_uncertain_materials_block_one_click_and_do_not_enter_generation(tmp_path):
    record = _record(tmp_path, "uncertain")
    with (patch.object(news_script.review, "get_review", return_value=record),
          patch.object(news_script.review, "searching", return_value=False),
          patch.object(news_script.review, "confirm_selection") as approve,
          patch.object(news.news_jobs, "submit_generation") as submit,
          patch.object(news.config, "try_save_config")):
        app = _app(record).run()
        assert not app.checkbox and not app.radio
        app.button(key="news_manual_generate").click().run()
        assert not app.exception
        assert any("没有通过内容与画面审核" in item.value for item in app.error)
        approve.assert_not_called()
        submit.assert_not_called()


def test_current_extraction_url_stays_readable_without_overwriting_user_input():
    original = "https://www.facebook.com/reel/1500557892132025"
    current = "https://x.com/ThaiPBS/status/123?tag=<news>"
    record = {"current_source_url": current}
    with (patch.object(news_script.review, "get_review", return_value=record),
          patch.object(news_script.st, "html") as html):
        app = AppTest.from_string("import streamlit as st\nfrom app.ui import news_script as ui\nui._render_video_links(st.session_state.get('busy',True))")
        app.session_state["news_employee_id"] = "employee-a"
        app.session_state["news_manual_review_id"] = str(uuid4())
        app.session_state["news_manual_video_links"] = original
        app.run()
        assert not app.exception
        markup = html.call_args.args[0]
        assert "当前提取链接" in markup and "&lt;news&gt;" in markup
        assert 'aria-readonly="true"' in markup
        assert app.session_state["news_manual_video_links"] == original
        app.session_state["busy"] = False
        app.run()
        assert app.text_area(key="news_manual_video_links").value == original


def test_search_to_video_handoff_updates_the_fragment_without_full_page_refresh():
    task_id, identity = str(uuid4()), str(uuid4())
    record = {"generation_task_id": task_id}
    with (patch.object(news_script.review, "get_review", return_value=record),
          patch.object(news, "_busy", return_value=True),
          patch.object(news, "_render_result") as render,
          patch.object(news_script.st, "rerun") as rerun):
        app = AppTest.from_string(f"from app.ui.news_script import _render_search_status\n_render_search_status('{identity}','employee-a')")
        app.run()
        assert not app.exception
        render.assert_called_once_with(task_id, inline=True)
        rerun.assert_not_called()
        assert app.session_state["news_task_id"] == task_id


def test_reviewed_video_generation_keeps_progress_after_material_search():
    with (patch.object(news, "_busy", return_value=True),
          patch.object(news, "_task_params", return_value={"news_review_id": "fixture"}),
          patch.object(news, "_task_state", return_value={"state": news.const.TASK_STATE_PROCESSING, "progress": 5}),
          patch.object(news, "_render_task_logs"),
          patch.object(news.news_jobs, "can_cancel", return_value=False),
          patch.object(news, "_render_generation_progress") as progress):
        app = AppTest.from_string("from app.ui.news import _render_result\n_render_result('fixture',inline=True)")
        app.run()
        assert not app.exception
        assert progress.call_args.args[0] == 47
