import json
from concurrent.futures import Future
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from app.config import config


def test_auditioning_music_does_not_change_the_saved_soundtrack_until_fixed():
    with (
        patch.object(config, "ui", {
            "news_bgm_file": "news-daily-report.mp3", "news_bgm_auto": False,
        }),
        patch.object(config, "try_save_config") as save,
    ):
        source = """
from app.ui.news_music import render_music_gallery
from app.ui.news import _video_params
import streamlit as st
render_music_gallery()
params = _video_params('https://thais.com/news-224309/', 45, 'minimax:Chinese_worker_male', 15)
st.json({'file': params.bgm_file, 'volume': params.bgm_volume})
"""
        app = AppTest.from_string(source)
        app.session_state["news_music_candidate"] = "news-bed.wav"
        app.run()
        assert not app.exception
        assert app.selectbox(key="news_music_candidate").options[-5:] == [
            "音乐 1", "音乐 2", "音乐 3", "辞九门回忆 DJ（2:42）", "辞九门回忆 DJ（4:14）",
        ]
        assert not any(
            "原配乐" in label or "其他配乐" in label
            for label in app.selectbox(key="news_music_candidate").options
        )
        app.selectbox(key="news_music_candidate").select("news-tech-flash.mp3").run()
        assert not app.exception
        assert json.loads(app.json[0].value)["file"] == "news-daily-report.mp3"
        app.button(key="news_fix_music").click().run()
        assert not app.exception
        assert config.ui["news_bgm_file"] == "news-tech-flash.mp3"
        assert json.loads(app.json[0].value) == {
            "file": "news-tech-flash.mp3",
            "volume": 0.15,
        }
        assert save.called
        reopened = AppTest.from_string(source).run()
        assert not reopened.exception
        assert reopened.selectbox(key="news_music_candidate").value == "news-tech-flash.mp3"
        assert not reopened.toggle(key="news_bgm_auto").value


def test_automatic_music_is_default_despite_an_older_saved_fixed_track():
    with (
        patch.object(config, "ui", {"news_bgm_file": "news-bed.wav"}),
        patch.object(config, "try_save_config") as save,
    ):
        source = """
from app.ui.news_music import render_music_gallery
from app.ui.news import _video_params
import streamlit as st
render_music_gallery()
params = _video_params('https://thais.com/news-224309/', 45, 'minimax:Chinese_worker_male', 50)
st.json({'auto': params.news_bgm_auto, 'file': params.bgm_file, 'volume': params.bgm_volume})
"""
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert app.toggle(key="news_bgm_auto").value
        assert json.loads(app.json[0].value) == {
            "auto": True, "file": "", "volume": 0.5,
        }
        app.selectbox(key="news_music_candidate").select("news-tech-flash.mp3").run()
        assert not app.exception
        assert json.loads(app.json[0].value)["auto"]
        assert json.loads(app.json[0].value)["file"] == ""
        save.assert_not_called()

        app.button(key="news_fix_music").click().run()
        assert not app.exception
        assert config.ui["news_bgm_auto"] is False
        assert json.loads(app.json[0].value) == {
            "auto": False, "file": "news-tech-flash.mp3", "volume": 0.5,
        }
        app.toggle(key="news_bgm_auto").set_value(True).run()
        assert not app.exception
        assert config.ui["news_bgm_auto"] is True
        assert json.loads(app.json[0].value)["file"] == ""
        reopened = AppTest.from_string(source).run()
        assert not reopened.exception
        assert reopened.toggle(key="news_bgm_auto").value
        assert json.loads(reopened.json[0].value)["auto"]


def test_music_volume_caps_an_out_of_range_saved_setting():
    source = """
import streamlit as st
from app.ui.news_music import render_music_volume
from app.ui.news import _video_params
level = render_music_volume()
params = _video_params('https://thais.com/news-224309/', 45, 'minimax:Chinese_worker_male', level)
st.json({'volume': params.bgm_volume})
"""
    app = AppTest.from_string(source)
    app.session_state["news_bgm"] = 150
    app.run()
    assert not app.exception
    assert app.slider(key="news_bgm").label == "背景音乐音量"
    assert app.slider(key="news_bgm").value == 100
    assert json.loads(app.json[0].value)["volume"] == 1.0
    app.slider(key="news_bgm").set_value(2).run()
    assert not app.exception
    assert json.loads(app.json[0].value)["volume"] == 0.02
    app.slider(key="news_bgm").set_value(0).run()
    assert not app.exception
    assert json.loads(app.json[0].value)["volume"] == 0


def test_workspace_preserves_saved_volume_and_shows_automatic_music(caplog):
    from app.ui import news as news_ui
    from app.ui.news_audio import NEWS_AUDIO_DEFAULTS_VERSION

    feeds = Future()
    feeds.set_result({"hot": {"day": [], "week": []}, "latest": [], "huaren": []})
    with (
        patch.object(config, "ui", dict(config.ui, news_bgm_auto=True)),
        patch.object(config, "try_save_config"),
        patch.object(news_ui, "_load_feeds", return_value=feeds),
    ):
        app = AppTest.from_string(
            "from app.ui.news import render_news_workspace\nrender_news_workspace()"
        )
        app.session_state["news_bgm"] = 15
        app.session_state["news_audio_defaults_version"] = NEWS_AUDIO_DEFAULTS_VERSION
        app.run()
        assert not app.exception
        assert app.slider(key="news_bgm").value == 15
        assert app.slider(key="news_bgm").proto.max == 100
        assert app.toggle(key="news_bgm_auto").value
        assert not any(
            '"news_bgm"' in entry.message and "default value" in entry.message
            for entry in caplog.records
        )
