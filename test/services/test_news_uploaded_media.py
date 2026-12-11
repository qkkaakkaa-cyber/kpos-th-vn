import io
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from moviepy import VideoFileClip
import numpy as np
from PIL import Image
import pytest
from streamlit.testing.v1 import AppTest

from app.models.schema import MaterialInfo, VideoParams
from app.models.const import TASK_STATE_FAILED
from app.services import material_upload, news, news_reviewed_visuals as visuals, news_uploaded_media, video
from app.services.news_preparation import PreparationProgress, visible_steps
from app.ui import news as ui


class Upload(io.BytesIO):
    def __init__(self, path):
        super().__init__(path.read_bytes())
        self.name = path.name


def ffmpeg(*arguments):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *map(str, arguments)],
                   check=True, timeout=60)


def storage(root):
    def directory(name='', create=False):
        result = root / name
        if create:
            result.mkdir(parents=True, exist_ok=True)
        return str(result)
    return directory


def test_mixed_uploads_are_validated_and_failed_attempts_remove_their_files(tmp_path):
    local = tmp_path / 'local_videos'
    imports = tmp_path / 'news_imports'
    source = tmp_path / 'source.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=c=red:s=80x60:r=4:d=1', '-c:v', 'libx264', source)
    picture = tmp_path / 'photo.webp'
    Image.new('RGB', (100, 80), 'blue').save(picture)
    bad = Upload(source)
    bad.name = 'bad.mp4'
    bad.seek(0)
    bad.truncate()
    bad.write(b'not a video')
    bad.seek(0)
    with patch.object(ui.utils, 'storage_dir', side_effect=storage(tmp_path)):
        saved = news_uploaded_media.stage_uploads([Upload(source), Upload(picture)])
        assert [Path(row['url']).suffix for row in saved] == ['.mp4', '.jpg']
        assert Path(saved[0]['url']).parent == local
        assert Path(saved[1]['url']).parent.parent == imports
        previous = set(local.iterdir())
        with pytest.raises(material_upload.MaterialUploadError):
            news_uploaded_media.stage_uploads([Upload(source), bad])
        assert set(local.iterdir()) == previous


def test_manual_video_only_input_builds_a_card_and_keeps_source_audio_setting(tmp_path):
    local = tmp_path / 'local_videos'
    local.mkdir()
    source = local / 'source.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=c=red:s=80x60:r=4:d=1', '-c:v', 'libx264', source)
    params = VideoParams(
        video_subject='新闻测试标题', news_manual_upload=True, news_manual_rewrite=False,
        news_manual_text='这是编辑确认的新闻口播内容，按原文读出。', news_manual_signoff=False,
        news_source_audio_volume=2.0, video_materials=[MaterialInfo(provider='local', url=str(source))],
    )
    snapshots = []
    progress = PreparationProgress(lambda **status: snapshots.append(status), manual=True, uploaded_video=True)
    with (patch.object(ui.utils, 'storage_dir', side_effect=storage(tmp_path)),
          patch.object(news, '_card_title', return_value='新闻测试标题'),
          patch('app.services.news_upload_edit.analyse_video', return_value=[
              {'start': 0, 'end': 1, 'quote': '这是编辑确认的新闻口播内容', 'reason': '编辑确认'}]),
          patch.object(news.news_images, 'choose_cover_image', side_effect=lambda _title, _script, paths, **kwargs: paths)):
        result = news.prepare_manual_params(params, progress)
    progress.finish()
    by_message = {
        status['news_phase']: [step['state'] for step in status['news_preparation_steps']]
        for status in snapshots
    }
    assert by_message['正在分析第1个素材，按口播挑选视频片段…'] == [
        'done', 'running', 'pending', 'pending', 'pending',
    ]
    assert by_message['正在选择上传素材的封面…'] == ['done', 'done', 'running', 'pending', 'pending']
    assert by_message['正在生成短标题…'] == ['done', 'done', 'done', 'running', 'pending']
    assert by_message['正在准备新闻画面…'] == ['done', 'done', 'done', 'done', 'running']
    assert by_message[''] == ['done'] * 5
    assert result.news_source_audio_volume == 2.0
    assert result.video_script == params.news_manual_text
    assert len(result.video_materials) == 1
    info = result.video_materials[0].source_info
    assert info['manual_upload_asset'] is True and info['kind'] == 'video'
    assert info['file'] == str(source)
    assert info['end'] == pytest.approx(1)
    assert Path(result.video_materials[0].url).is_file()
    assert Path(result.news_cover_image).is_file()


def test_upload_controls_accept_videos_and_persist_independent_original_volume():
    source = (
        'import streamlit as st\n'
        'from app.ui.news import _render_upload_input\n'
        "st.session_state['upload'] = _render_upload_input()"
    )
    with patch.object(ui.config, 'ui', {}), patch.object(ui.config, 'try_save_config'):
        app = AppTest.from_string(source).run()
        assert not app.exception
        uploader = app.get('file_uploader')[0]
        assert '.mp4' in uploader.proto.type and '.mov' in uploader.proto.type
        assert app.slider(key='news_source_audio_percent').value == 10
        assert app.session_state['upload']['source_audio_volume'] == .1
        app.slider(key='news_source_audio_percent').set_value(0).run()
        assert app.session_state['upload']['source_audio_volume'] == 0
        app.slider(key='news_source_audio_percent').set_value(400).run()
        assert not app.exception
        assert app.session_state['upload']['source_audio_volume'] == 4
        assert ui.config.ui['news_source_audio_percent'] == 400
        reopened = AppTest.from_string(source).run()
        assert reopened.slider(key='news_source_audio_percent').value == 400


def test_mixed_timeline_preserves_upload_order_and_repeats_actual_motion():
    assets = [{'kind': 'image'}, {'kind': 'video', 'start': 0, 'end': 1},
              {'kind': 'video', 'start': 0, 'end': 2}]
    schedule = visuals.build_uploaded_schedule(assets, 8)
    assert [row['index'] for row in schedule[:3]] == [0, 1, 2]
    assert all(row['kind'] == 'video' for row in schedule[3:])
    assert sum(row['seconds'] for row in schedule) == pytest.approx(8)


def decode(path):
    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-ac', '1', '-ar', '44100', '-f', 'f32le', '-'])
    return np.frombuffer(raw, dtype='<f4')


def rms_at(samples, second):
    segment = samples[int((second - .1) * 44100):int((second + .1) * 44100)]
    return float(np.sqrt(np.mean(segment ** 2)))


def test_uploaded_clip_audio_stays_synced_and_final_gain_can_mute_or_amplify(tmp_path):
    materials = []
    for index, color in enumerate(['red', 'blue']):
        source = tmp_path / f'source-{index}.mp4'
        inputs = ['-f', 'lavfi', '-i', f'color=c={color}:s=96x64:r=4:d=2']
        if index == 0:
            inputs += ['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=2', '-c:a', 'aac']
        ffmpeg(*inputs, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', source)
        card = tmp_path / f'card-{index}.png'
        Image.new('RGB', (1080, 1920), (80, 30, 110)).save(card)
        materials.append(MaterialInfo(provider='local', url=str(card), source_info={
            'manual_upload_asset': True, 'kind': 'video', 'file': str(source), 'start': 0, 'end': 2,
        }))
    with (patch.object(visuals.utils, 'storage_dir', return_value=str(tmp_path)),
          patch.object(visuals.utils, 'task_dir', return_value=str(tmp_path)), patch.object(video, 'fps', 4)):
        footage = visuals.render_uploaded_visuals('fixture', materials, 4, threads=1)
        source_audio = decode(tmp_path / visuals.SOURCE_AUDIO_FILENAME)
        assert rms_at(source_audio, .5) > .05
        assert rms_at(source_audio, 2.5) < .00001
        with VideoFileClip(footage, audio=False) as clip:
            assert clip.get_frame(.5)[950, 540, 0] > 200
            assert clip.get_frame(2.5)[950, 540, 2] > 200
            np.testing.assert_allclose(clip.get_frame(.5)[200, 200], (80, 30, 110), atol=6)
        speech = tmp_path / 'silent.wav'
        ffmpeg('-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono', '-t', '4', speech)
        levels = []
        for gain in [0, .5, 4]:
            params = VideoParams(video_subject='新闻', news_manual_upload=True,
                                 news_source_audio_volume=gain, subtitle_enabled=False, bgm_type='', n_threads=1)
            output = tmp_path / f'final-{gain}.mp4'
            assert video.generate_video(footage, str(speech), '', str(output), params)
            samples = decode(output)
            assert np.max(np.abs(samples)) < 1
            assert rms_at(samples, 2.5) < .0001
            levels.append(rms_at(samples, .5))
        assert levels[0] < .00001
        assert 7.5 < levels[2] / levels[1] < 8.5


def test_oneclick_keeps_motion_and_original_audio_after_narration(tmp_path):
    from app.services import news_visuals

    source = tmp_path / 'source.mp4'
    ffmpeg(
        '-f', 'lavfi', '-i', 'color=red:s=96x64:r=30:d=1',
        '-f', 'lavfi', '-i', 'color=blue:s=96x64:r=30:d=2',
        '-f', 'lavfi', '-i', 'color=lime:s=96x64:r=30:d=2',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=4',
        '-filter_complex', '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v];[3:a]adelay=1000[a]',
        '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-c:a', 'aac', source,
    )
    card = tmp_path / 'card.png'
    Image.new('RGB', (1080, 1920), (80, 30, 110)).save(card)
    assets = [MaterialInfo(provider='local', url=str(card), source_info={
        'manual_upload_asset': True, 'kind': 'video', 'file': str(source), 'start': 1, 'end': 5,
    })]
    speech = tmp_path / 'speech.wav'
    ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=1000:sample_rate=44100:duration=1.5', speech)
    combined = tmp_path / 'combined.mp4'
    with (patch.object(visuals.utils, 'storage_dir', return_value=str(tmp_path)),
          patch.object(visuals.utils, 'task_dir', return_value=str(tmp_path))):
        with pytest.raises(ValueError, match='口播超过裁剪后的视频时长'):
            visuals.render_uploaded_visuals('fixture', assets, 5, preserve_source_duration=True)
        footage = visuals.render_uploaded_visuals(
            'fixture', assets, 1.5, threads=1, preserve_source_duration=True,
        )
        for gain in [0, 0.22]:
            params = VideoParams(video_subject='新闻', news_manual_upload=True, news_source_trim_start=1,
                                 news_source_audio_volume=gain, news_visual_effects=True,
                                 subtitle_enabled=False, bgm_type='custom', bgm_volume=0, n_threads=1)
            assert news_visuals.reuse_prepared_news_video('fixture', params, [footage], combined, 1.5)
            output = tmp_path / f'final-{gain}.mp4'
            assert video.generate_video(str(combined), str(speech), '', str(output), params)
            with VideoFileClip(str(output), audio=False) as clip:
                assert clip.duration == pytest.approx(4, abs=1 / 30)
                assert clip.get_frame(0.5)[950, 540, 2] > 200
                assert clip.get_frame(1.75)[950, 540, 2] > 200
                assert clip.get_frame(2.25)[950, 540, 1] > 200
            measured = rms_at(decode(output), 3)
            if gain:
                assert measured > 0.05
            else:
                assert measured < 0.0001


def test_manual_upload_accepts_many_photos_and_three_minutes(tmp_path):
    picture = tmp_path / 'photo.jpg'
    Image.new('RGB', (100, 80), 'blue').save(picture)
    with patch.object(ui.utils, 'storage_dir', side_effect=storage(tmp_path)):
        staged = news_uploaded_media.stage_uploads([Upload(picture) for _ in range(18)])
    assert len(staged) == 18
    assert all(Path(item['url']).is_file() for item in staged)
    assert VideoParams(video_subject='新闻', news_manual_upload=True,
                       news_duration_seconds=180).news_duration_seconds == 180
    app = AppTest.from_string(
        "from app.ui.news import render_target_duration\nrender_target_duration('upload')"
    ).run()
    assert '3分钟以内' in app.selectbox[0].options
    app.selectbox[0].set_value(180).run()
    assert not app.exception and app.selectbox[0].value == 180


def test_uploaded_photo_timeline_reaches_the_last_picture_after_three_minutes(tmp_path):
    from app.services.news_visuals import NewsPhotoTimeline

    box = (0, 0, 16, 12)
    paths = []
    for index in range(18):
        path = tmp_path / f'{index}.png'
        Image.new('RGB', (16, 12), (index * 10, 0, 0)).save(path)
        paths.append(path)
    with Image.open(paths[0]) as first:
        timeline = NewsPhotoTimeline([np.array(first)], 180, photo_box=box, photo_paths=paths, fps=24)
    assert len(timeline.scenes) == 18
    assert timeline.frame(179)[6, 8, 0] == 170


def test_uploaded_three_minute_content_schedule_uses_full_narration():
    from app.services.news_upload_edit import build_content_schedule

    script = '警方公布现场调查结果。工作人员随后清理现场。'
    assets = [{'kind': 'video', 'start': 0, 'end': 3,
               'segments': [{'start': 0, 'end': 3, 'quote': '工作人员随后清理现场'}]},
              {'kind': 'image'}]
    schedule = build_content_schedule(assets, 180.2, script)
    assert {row['kind'] for row in schedule} == {'image', 'video'}
    assert sum(row['seconds'] for row in schedule) == pytest.approx(180.2)


def test_long_uploaded_narration_revises_an_underlength_draft_using_only_source():
    article = {'title': '警方发布调查进展', 'text': '这是编辑上传的报道资料。' * 100}
    short = '警方公布调查进展。' * 40
    expanded = '警方根据已有资料说明调查的具体经过。' * 36
    with (patch.object(news, '_request_narration', side_effect=[short, expanded]) as request,
          patch.object(news, '_finalize_narration', side_effect=lambda text, _article, _date: text),
          patch('app.services.news_spoken_review.review', side_effect=lambda text, *_args, **_kwargs: text)):
        result = news.draft_script(article, 120, '2026-11-09',
                                   max_duration=180, upload_voice_rate=1.1)
    assert result == expanded
    assert request.call_count == 2
    assert '不得超过726字' in request.call_args_list[0].args[1]
    assert '不能补造、重复或查外部资料' in request.call_args_list[1].args[1]


def test_thai_manual_short_preset_revises_a_summary_before_final_review(monkeypatch):
    monkeypatch.setattr(news, 'SITE_HOST', 'thais.com')
    article = {'title': '球场噪音投诉', 'text': '住户投诉球场噪音，经营方回应，相关部门到场检查。' * 25}
    sentence = '双方就现场调查经过作了详细说明。'
    short, expanded = sentence * 5, sentence * 16
    with (patch.object(news, '_request_narration', side_effect=[short, expanded]) as request,
          patch.object(news, '_finalize_narration', side_effect=lambda text, *args: text),
          patch('app.services.news_spoken_review.review', return_value=expanded) as polish):
        assert news.draft_script(article, 45, '2026-11-17', upload_voice_rate=1.05) == expanded

    assert news._narration_budget(45) == (198, False)
    assert '不得超过284字' in request.call_args_list[0].args[1]
    assert '约40秒' in request.call_args_list[0].args[1]
    assert '补进被略掉的经过、回应和数据' in request.call_args_list[1].args[1]
    assert polish.call_args.kwargs['minimum_length'] == 242


def test_manual_auto_uses_text_and_voice_instead_of_a_fixed_time(monkeypatch):
    monkeypatch.setattr(news, 'SITE_HOST', 'thais.com')
    short, long = '资料内容。' * 15, '资料内容。' * 90
    assert news._estimate_manual_narration_duration(short, 1.05) == 15
    assert news._estimate_manual_narration_duration(long, 1.05) == 72
    assert news._estimate_manual_narration_duration(long, 1.2) == 63


def test_manual_selected_duration_keeps_a_short_source_short(monkeypatch):
    monkeypatch.setattr(news, 'SITE_HOST', 'thais.com')
    article = {'title': '球场噪音投诉', 'text': '一名住户反映球场噪音影响休息。'}
    narration = '一名住户反映球场噪音影响休息。'
    with (patch.object(news, '_request_narration', return_value=narration) as request,
          patch.object(news, '_finalize_narration', side_effect=lambda text, *args: text)):
        assert news._draft_script_core(article, 45, '2026-11-17', upload_voice_rate=1.05) == narration
    request.assert_called_once()


def test_unavailable_video_analysis_keeps_valid_photos_and_explains_video_only_failure(tmp_path):
    from app.services.news_upload_edit import VideoAnalysisUnavailable

    local = tmp_path / 'local_videos'
    local.mkdir()
    source = local / 'source.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=c=red:s=80x60:r=4:d=1', '-c:v', 'libx264', source)
    picture = tmp_path / 'photo.jpg'
    Image.new('RGB', (100, 80), 'blue').save(picture)
    progress = []
    snapshots = []
    video_only_progress = PreparationProgress(
        lambda **status: snapshots.append(status), manual=True, uploaded_video=True,
    )
    params = VideoParams(
        video_subject='新闻测试标题', news_manual_upload=True, news_manual_rewrite=False,
        news_manual_text='这是编辑确认的新闻口播内容，按原文读出。', news_manual_signoff=False,
        video_materials=[MaterialInfo(provider='local', url=str(source))],
    )
    with (patch.object(ui.utils, 'storage_dir', side_effect=storage(tmp_path)),
          patch('app.services.news_upload_edit.analyse_video',
                side_effect=VideoAnalysisUnavailable('视频暂时无法分析。')),
          patch.object(news.news_images, 'choose_cover_image', side_effect=lambda _title, _script, paths, **kwargs: paths)):
        cards, cover = news_uploaded_media.prepare_cards(
            [str(source), str(picture)], '新闻测试标题', '新闻口播文案。',
            '新闻测试标题', '2026-11-09', report_progress=progress.append,
        )
        with pytest.raises(ValueError, match='上传图片继续生成'):
            news.prepare_manual_params(params, video_only_progress)
    assert [card['source_info']['kind'] for card in cards] == ['image']
    assert Path(cover).is_file()
    assert any('继续使用已上传的图片' in message for message in progress)
    steps = visible_steps({**snapshots[-1], 'state': TASK_STATE_FAILED})
    assert [(step['name'], step['state']) for step in steps[:5]] == [
        ('撰写和核对口播', 'done'), ('分析上传视频', 'failed'), ('选择封面', 'pending'),
        ('生成短标题', 'pending'), ('准备新闻画面', 'pending'),
    ]
    assert all(step['state'] == 'pending' for step in steps[5:])
