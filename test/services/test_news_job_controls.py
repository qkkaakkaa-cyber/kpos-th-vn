from concurrent.futures import Future
from unittest.mock import patch
from uuid import uuid4

from streamlit.testing.v1 import AppTest

from app.models import const
from app.ui import news


def test_running_job_shows_logs_disables_settings_and_cancellation_unlocks_page():
    identity = str(uuid4())
    snapshot = {"state": const.TASK_STATE_PROCESSING, "progress": 55,
                "news_source_url": "https://thais.com/news-1/", "news_phase": "正在合成"}
    feeds = Future()
    feeds.set_result({"hot": {"day": [], "week": []}, "latest": [], "huaren": []})

    def cancel(task_id, owner):
        assert task_id == identity and owner == "owner"
        snapshot.update(state=const.TASK_STATE_FAILED, cancelled=True)
        return True

    with (patch.object(news.news_jobs, "get_status", side_effect=lambda _: snapshot.copy()),
          patch.object(news.news_jobs, "get_logs", return_value=["原图已下载", "正在合成 sk-testsecretvalue"]),
          patch.object(news.news_jobs, "can_cancel", return_value=True),
          patch.object(news.news_jobs, "cancel_generation", side_effect=cancel) as stop,
          patch.object(news, "_load_feeds", return_value=feeds),
          patch.object(news, "_task_params", return_value={}),
          patch.object(news.config, "try_save_config")):
        app = AppTest.from_string("from app.ui.news import render_news_workspace\nrender_news_workspace()")
        app.session_state["news_task_id"] = identity
        app.session_state["news_employee_id"] = "owner"
        app.run()
        assert not app.exception
        assert app.text_input(key="news_article_url").disabled
        assert app.slider(key="news_voice_rate").disabled
        assert app.slider(key="news_voice_volume_percent").disabled
        assert app.slider(key="news_bgm").disabled
        assert app.button(key="news_generate_video").disabled
        assert all(button.disabled for button in app.button if button.key != "news_stop_generation")
        assert "原图已下载" in app.code[0].value
        assert "sk-testsecretvalue" not in app.code[0].value
        app.button(key="news_stop_generation").click().run()
        assert not app.exception
        stop.assert_called_once()
        assert "任务已终止" in app.info[0].value
        assert not app.text_input(key="news_article_url").disabled
        assert not app.slider(key="news_voice_rate").disabled
        assert not app.slider(key="news_voice_volume_percent").disabled
        assert "原图已下载" in app.code[0].value
