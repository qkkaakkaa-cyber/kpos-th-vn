from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.services import news_handoff
from app.ui import news


TASK_ID = "a28fbc83-8ccf-48a8-8104-52f299be1f73"
TITLE_KEY = f"news_publication_title_{TASK_ID}"


def test_download_title_stays_editable_without_reading_or_submitting_to_publication():
    with (patch.object(news_handoff, "get_handoff_status") as status,
          patch.object(news_handoff, "submit_handoff") as submit):
        app = AppTest.from_string(
            "from app.ui.news import _render_video_download\n"
            f"_render_video_download('{TASK_ID}', '新闻原始标题')"
        ).run()
        assert not app.exception
        assert app.text_input(key=TITLE_KEY).value == "新闻原始标题 #泰国中文社"
        app.text_input(key=TITLE_KEY).set_value("我修改后的发布标题").run()
        assert not app.exception
        assert app.text_input(key=TITLE_KEY).value == "我修改后的发布标题"
        assert not app.button
        assert not app.info and not app.warning and not app.error
        status.assert_not_called()
        submit.assert_not_called()


def test_failed_generation_does_not_offer_video_download():
    with (patch.object(news, "_busy", return_value=False),
          patch.object(news, "_task_params", return_value={}),
          patch.object(news, "_task_state", return_value={"state": news.const.TASK_STATE_FAILED, "error": "口播生成失败"}),
          patch.object(news, "_render_task_logs"),
          patch.object(news, "_render_video_download") as download):
        app = AppTest.from_string(
            "from app.ui.news import _render_result\n"
            f"_render_result('{TASK_ID}', inline=True)"
        ).run()
        assert not app.exception
        assert any("口播生成失败" in item.value for item in app.error)
        download.assert_not_called()


@pytest.mark.parametrize("inline", [True, False])
def test_completed_video_keeps_title_preview_download_and_has_no_push(tmp_path, inline):
    (tmp_path / "final-1.mp4").write_bytes(b"mp4 fixture")
    with (patch.object(news, "_busy", return_value=False),
          patch.object(news, "_task_params", return_value={}),
          patch.object(news, "_task_state", return_value={"state": news.const.TASK_STATE_COMPLETE, "video_subject": "新闻成片标题"}),
          patch.object(news, "_render_task_logs"),
          patch.object(news.utils, "task_dir", return_value=str(tmp_path)),
          patch.object(news_handoff, "get_handoff_status") as status,
          patch.object(news_handoff, "submit_handoff") as submit):
        app = AppTest.from_string(
            "from app.ui.news import _render_result\n"
            f"_render_result('{TASK_ID}', inline={inline})"
        ).run()
        assert not app.exception
        assert not app.button
        assert app.text_input(key=TITLE_KEY).value == "新闻成片标题 #泰国中文社"
        assert app.get("download_button")[0].label == "下载新闻视频"
        assert not app.get("video")
        app.toggle(key=f"news_preview_{TASK_ID}").set_value(True).run()
        assert not app.exception
        assert len(app.get("video")) == 1
        assert not any("发布流" in item.value for item in app.caption)
        status.assert_not_called()
        submit.assert_not_called()
