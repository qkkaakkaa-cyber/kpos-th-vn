from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from app.config import config
from app.ui import news_audio
from app.ui.news_voice_catalog import (
    DEFAULT_NEWS_VOICE, NEWS_VOICE_CANDIDATES, NEWS_VOICE_DEFAULTS_VERSION,
)


def current_ui(**values):
    return {"news_voice_defaults_version": NEWS_VOICE_DEFAULTS_VERSION, **values}


def test_paid_voice_quality_has_its_own_audition_cache():
    name = "MiniMax · 新闻主播"
    with patch.object(config, "minimax_tts", {"model_id": "speech-2.8-hd"}):
        hd = news_audio.voice_preview_path(name)
    with patch.object(config, "minimax_tts", {"model_id": "speech-2.8-turbo"}):
        turbo = news_audio.voice_preview_path(name)
    assert hd != turbo


def test_paid_services_need_their_own_key_and_do_not_call_api_on_selection():
    with (
        patch.object(config, "ui", {}),
        patch.object(config, "minimax_tts", {}),
        patch.object(config, "elevenlabs", {}),
        patch.object(config, "try_save_config"),
        patch.object(news_audio.voice, "tts") as tts,
        patch.object(news_audio.voice, "get_elevenlabs_voices") as fetch,
    ):
        app = AppTest.from_string(
            "from app.ui.news_audio import render_voice_controls\nimport streamlit as st\nname, ready = render_voice_controls()\nst.button('generate', disabled=not ready)"
        ).run()
        assert not app.exception
        app.selectbox(key="news_tts_service").select("MiniMax 高清配音（付费）").run()
        assert not app.exception
        assert len(app.selectbox(key="news_voice").options) == len(NEWS_VOICE_CANDIDATES)
        assert app.button[-1].disabled
        assert app.text_input(key="news_minimax_key").value == ""
        app.selectbox(key="news_tts_service").select(
            "ElevenLabs 专业配音（付费）"
        ).run()
        assert not app.exception
        assert app.button[-1].disabled
        app.selectbox(key="news_tts_service").select("免费标准音色").run()
        assert not app.exception
        assert not app.button[-1].disabled
        tts.assert_not_called()
        fetch.assert_not_called()


def test_reopening_old_task_keeps_the_newly_selected_professional_voice():
    from app.models import const
    from app.ui import news as news_ui

    chosen = "minimax:Chinese (Mandarin)_Reliable_Executive"
    with (
        patch.object(config, "ui", current_ui(news_voice_name=chosen)),
        patch.object(config, "minimax_tts", {}),
        patch.object(config, "try_save_config"),
        patch.object(
            news_ui,
            "_task_params",
            return_value={
                "news_source_url": "https://thais.com/news-224309/",
                "voice_name": "zh-CN-YunyangNeural-Male",
            },
        ),
        patch.object(
            news_ui.state.state,
            "get_task",
            return_value={"state": const.TASK_STATE_PROCESSING},
        ),
    ):
        app = AppTest.from_string(
            "from app.ui.news import render_news_workspace\nrender_news_workspace()"
        )
        app.session_state["news_task_id"] = "84b14918-e959-49bc-844a-1960668a6e0c"
        app.run()
        assert not app.exception
        assert app.selectbox(key="news_voice").value == chosen
        assert not any("Key" in item.label for item in app.text_input)


def test_gallery_keeps_preview_separate_from_fixing_and_persists_choice():
    before = "minimax:Chinese (Mandarin)_Reliable_Executive"
    selected = "minimax:Chinese_calm_streamer_nv1"
    with (
        patch.object(config, "ui", current_ui(news_voice_name=before)),
        patch.object(config, "minimax_tts", {}),
        patch.object(config, "try_save_config") as save,
        patch.object(news_audio.voice, "tts") as tts,
    ):
        source = "from app.ui.news_audio import render_voice_gallery, render_voice_controls\nrender_voice_gallery()\nrender_voice_controls()"
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert config.ui["news_voice_name"] == before
        assert (
            len(
                [
                    item
                    for item in app.button
                    if str(item.key).startswith("news_fix_voice_")
                ]
            )
            == len(NEWS_VOICE_CANDIDATES)
        )
        app.button(key="news_fix_voice_3").click().run()
        assert not app.exception
        assert app.selectbox(key="news_voice").value == selected
        assert config.ui["news_voice_name"] == selected
        assert save.called
        reopened = AppTest.from_string(source).run()
        assert not reopened.exception
        assert reopened.selectbox(key="news_voice").value == selected
        tts.assert_not_called()


def test_adjustable_speed_reaches_generation_auditions_and_survives_reload(tmp_path):
    chosen = "minimax:Chinese_casual_instructor_nv1"

    def synthesize(text, identity, rate, output):
        from pathlib import Path

        assert identity == chosen
        assert rate == 1.25
        Path(output).write_bytes(b"audition")
        return ["generated"]

    with (
        patch.object(config, "ui", current_ui(news_voice_name=chosen)),
        patch.object(config, "try_save_config") as save,
        patch.object(news_audio.utils, "storage_dir", return_value=str(tmp_path)),
        patch.object(news_audio.voice, "get_minimax_tts_api_key", return_value="test"),
        patch.object(news_audio.voice, "tts", side_effect=synthesize) as tts,
    ):
        source = (
            "import streamlit as st\n"
            "from app.ui.news_audio import render_voice_speed, render_voice_gallery, voice_preview_path\n"
            "from app.ui.news import _video_params\n"
            "render_voice_speed()\n"
            "render_voice_gallery()\n"
            f"st.session_state['params'] = _video_params('https://thais.com/news-224309/', 45, {chosen!r}, 15)\n"
            f"st.session_state['audition_path'] = str(voice_preview_path({chosen!r}))\n"
        )
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert app.slider(key="news_voice_rate").value == 1.05
        previous_cache = app.session_state["audition_path"]

        app.slider(key="news_voice_rate").set_value(1.25).run()
        assert not app.exception
        assert app.session_state["params"].voice_rate == 1.25
        assert app.session_state["audition_path"] != previous_cache
        assert config.ui["news_voice_rate"] == 1.25
        assert save.called
        tts.assert_not_called()

        app.button(key="news_gallery_preview_2").click().run()
        assert not app.exception
        assert tts.call_count == 1
        app.run()
        assert not app.exception
        assert tts.call_count == 1

        reopened = AppTest.from_string(source).run()
        assert not reopened.exception
        assert reopened.slider(key="news_voice_rate").value == 1.25
        assert reopened.session_state["params"].voice_rate == 1.25
        assert tts.call_count == 1


def test_speed_control_is_disabled_while_generating():
    with patch.object(config, "ui", {}), patch.object(config, "try_save_config"):
        app = AppTest.from_string(
            "from app.ui.news_audio import render_voice_speed\nrender_voice_speed(disabled=True)"
        ).run()
        assert not app.exception
        assert app.slider(key="news_voice_rate").disabled


def test_activated_g_voice_is_selectable_without_another_activation_warning_or_call():
    selected = "minimax:ttv-voice-2026102403564926-kAH109V3"
    before = "minimax:Chinese_worker_male"
    with (
        patch.object(config, "ui", current_ui(news_voice_name=before)),
        patch.object(config, "try_save_config"),
        patch.object(news_audio.voice, "get_minimax_tts_api_key", return_value="test"),
        patch.object(news_audio.voice, "tts") as tts,
    ):
        app = AppTest.from_string(
            "from app.ui.news_audio import render_voice_controls,render_voice_gallery\n"
            "render_voice_gallery()\nrender_voice_controls(show_provider_settings=False)"
        ).run()
        assert not app.exception
        assert [tab.label for tab in app.tabs] == [
            f"{gender} · {sum(item['gender'] == gender for item in NEWS_VOICE_CANDIDATES)}个"
            for gender in ("女声", "男声")
        ]
        assert app.selectbox(key="news_voice").value == before
        app.button(key="news_fix_voice_16").click().run()
        assert not app.exception
        assert app.selectbox(key="news_voice").value == selected
        assert not any("首次正式合成另收3美元" in caption.value for caption in app.caption)
        tts.assert_not_called()


def test_s1_default_migrates_existing_page_once_and_preserves_later_manual_choice():
    old = "minimax:Chinese_worker_male"
    later = "minimax:ttv-voice-2026102403570226-SX9zEvOm"
    with (
        patch.object(config, "ui", {"news_voice_name": old}),
        patch.object(config, "try_save_config"),
        patch.object(news_audio.voice, "get_minimax_tts_api_key", return_value="test"),
        patch.object(news_audio.voice, "tts") as tts,
    ):
        source = "from app.ui.news_audio import render_voice_controls\nrender_voice_controls(show_provider_settings=False)"
        app = AppTest.from_string(source)
        app.session_state["news_voice"] = old
        app.run()
        assert not app.exception
        assert app.selectbox(key="news_voice").value == DEFAULT_NEWS_VOICE
        assert app.selectbox(key="news_voice").options[0] == "S1 · 干脆快讯"
        assert config.ui["news_voice_name"] == DEFAULT_NEWS_VOICE
        app.selectbox(key="news_voice").select(later).run()
        assert not app.exception
        assert app.selectbox(key="news_voice").value == later
        assert config.ui["news_voice_name"] == later
        app.run()
        assert app.selectbox(key="news_voice").value == later
        reopened = AppTest.from_string(source).run()
        assert not reopened.exception
        assert reopened.selectbox(key="news_voice").value == later
        tts.assert_not_called()


def test_narration_volume_defaults_louder_reaches_video_and_survives_reopening():
    with (
        patch.object(config, "ui", {}),
        patch.object(config, "try_save_config"),
        patch.object(news_audio.voice, "tts") as tts,
    ):
        source = (
            "import streamlit as st\n"
            "from app.ui.news_audio import render_voice_volume\n"
            "from app.ui.news import _video_params\n"
            "render_voice_volume()\n"
            "st.session_state['params'] = _video_params('https://thais.com/news-1/',45,'新闻男声 · 云扬',5)"
        )
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert app.slider(key="news_voice_volume_percent").value == 150
        assert app.session_state["params"].voice_volume == 1.5
        app.slider(key="news_voice_volume_percent").set_value(400).run()
        assert not app.exception
        assert app.session_state["params"].voice_volume == 4.0
        assert config.ui["news_voice_volume_percent"] == 400
        reopened = AppTest.from_string(source).run()
        assert not reopened.exception
        assert reopened.slider(key="news_voice_volume_percent").value == 400
        tts.assert_not_called()


def test_reloading_during_a_render_preserves_latest_audio_settings():
    selected_voice = "minimax:ttv-voice-2026102403570226-SX9zEvOm"
    source = """
from app.ui.news_audio import render_voice_controls, render_voice_speed, render_voice_volume
from app.ui.news_music import render_music_gallery, render_music_volume
render_voice_speed()
render_voice_volume()
render_voice_controls(show_provider_settings=False)
render_music_volume()
render_music_gallery()
"""
    original = current_ui(news_voice_name=DEFAULT_NEWS_VOICE, news_bgm_auto=True)
    with patch.object(config, "ui", original), patch.object(config, "save_config"):
        earlier_tab = AppTest.from_string(source).run()
        editing_tab = AppTest.from_string(source).run()
        with config.runtime_config_lock():
            editing_tab.slider(key="news_voice_rate").set_value(1.25).run()
            editing_tab.slider(key="news_voice_volume_percent").set_value(225).run()
            editing_tab.selectbox(key="news_voice").select(selected_voice).run()
            editing_tab.slider(key="news_bgm").set_value(0).run()
            editing_tab.selectbox(key="news_music_candidate").select("news-tech-flash.mp3").run()
            editing_tab.button(key="news_fix_music").click().run()
            assert not editing_tab.exception

            # An older tab can re-render without writing its old values back.
            earlier_tab.run()
            reopened = AppTest.from_string(source).run()
            assert not reopened.exception
            assert reopened.slider(key="news_voice_rate").value == 1.25
            assert reopened.slider(key="news_voice_volume_percent").value == 225
            assert reopened.selectbox(key="news_voice").value == selected_voice
            assert reopened.slider(key="news_bgm").value == 0
            assert not reopened.toggle(key="news_bgm_auto").value
            assert reopened.selectbox(key="news_music_candidate").value == "news-tech-flash.mp3"

        assert original["news_bgm_percent"] == 0
        assert original["news_voice_name"] == selected_voice

