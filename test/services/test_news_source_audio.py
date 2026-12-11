from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.services import news_source_audio as original, news_audio_mix
from app.ui import news as ui
from test.services.test_news_uploaded_media import Upload, ffmpeg, storage, decode, rms_at


def test_original_sound_is_extracted_once_and_volume_preview_never_changes_the_source(tmp_path):
    source = tmp_path / 'with-audio.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=red:s=80x60:r=4:d=2',
           '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2',
           '-c:v', 'libx264', '-c:a', 'aac', source)
    upload = Upload(source)
    with patch.object(original.utils, 'storage_dir', side_effect=storage(tmp_path)):
        first = original.upload_audio(upload)
        assert upload.tell() == 0 and first.is_file()
        encoded = first.read_bytes()
        original_level = rms_at(decode(first), .5)
        with patch.object(original.material_upload, 'save_material_upload') as save:
            assert original.upload_audio(upload) == first
            save.assert_not_called()
        muted = news_audio_mix.prepare_preview_volume(first, 0)
        louder = news_audio_mix.prepare_preview_volume(first, 4)
        assert rms_at(decode(muted), .5) < .00001
        assert 3.7 < rms_at(decode(louder), .5) / original_level < 4.3
        assert first.read_bytes() == encoded
        assert not list((tmp_path / 'local_videos').iterdir())


def test_no_audio_is_reported_without_an_empty_or_broken_player(tmp_path):
    source = tmp_path / 'silent.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=blue:s=80x60:r=4:d=1', '-c:v', 'libx264', source)
    with patch.object(original.utils, 'storage_dir', side_effect=storage(tmp_path)):
        assert original.upload_audio(Upload(source)) is None
        assert not list((tmp_path / 'news_source_audio_previews').glob('*.mp3'))
        assert not list((tmp_path / 'local_videos').iterdir())
    bad = tmp_path / 'broken.mp4'
    bad.write_bytes(b'not a video')
    with patch.object(original.utils, 'storage_dir', side_effect=storage(tmp_path)):
        with pytest.raises(ValueError):
            original.upload_audio(Upload(bad))


def test_upload_player_follows_selected_video_and_gain_without_reextracting(tmp_path):
    sample = tmp_path / 'sample.mp3'
    sample.write_bytes(b'fake audio; UI backend mocked')
    a, b = tmp_path / 'a.mp4', tmp_path / 'b.mp4'
    a.write_bytes(b'a')
    b.write_bytes(b'b')
    uploads = [Upload(a), Upload(b)]
    app_source = (
        'import streamlit as st\n'
        'from app.ui.news import _render_uploaded_source_audio\n'
        "volume = st.slider('Test gain', 0, 400, 100, key='gain') / 100\n"
        "_render_uploaded_source_audio(st.session_state['files'], volume)"
    )
    app = AppTest.from_string(app_source)
    app.session_state['files'] = uploads
    with (patch.object(original, 'upload_audio', return_value=sample) as extract,
          patch.object(news_audio_mix, 'prepare_preview_volume', return_value=sample) as gain):
        app.run()
        assert not app.exception and not app.get('audio')
        app.button(key='news_preview_uploaded_audio').click().run()
        assert not app.exception and len(app.get('audio')) == 1
        assert extract.call_args.args[0] is uploads[0]
        app.slider(key='gain').set_value(400).run()
        assert extract.call_count == 1 and gain.call_args.args[1] == 4
        app.selectbox(key='news_source_preview_selection').select_index(1).run()
        assert not app.get('audio')  # Never play the previously selected video's sound.
        extract.return_value = None
        app.button(key='news_preview_uploaded_audio').click().run()
        assert not app.exception and not app.get('audio')
        assert '没有音轨' in app.info[0].value


def test_completed_video_exposes_only_the_original_track_with_its_own_preview_gain(tmp_path):
    track = tmp_path / 'news-source-audio.wav'
    ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', track)
    source = "from app.ui.news import _render_result_source_audio\n_render_result_source_audio('fixture')"
    with (patch.object(ui.utils, 'task_dir', return_value=str(tmp_path)),
          patch.object(ui, '_task_params', return_value={'news_source_audio_volume': .5})):
        app = AppTest.from_string(source).run()
        assert not app.exception and len(app.get('audio')) == 1
        assert app.slider(key='news_result_original_volume_fixture').value == 50
        app.slider(key='news_result_original_volume_fixture').set_value(0).run()
        assert not app.exception and len(app.get('audio')) == 1
