import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from moviepy import VideoFileClip
import numpy as np
from PIL import Image
import pytest

from app.models.schema import MaterialInfo
from app.services import news_upload_edit as edit, news_reviewed_visuals as visuals, video
from app.services.news_video_frame import trim_black_borders
from test.services.test_news_uploaded_media import ffmpeg, decode, rms_at, storage


def test_black_bars_are_removed_without_cropping_visible_people_or_dark_scenes():
    frame = np.zeros((1280, 720, 3), dtype=np.uint8)
    frame[440:840] = (160, 90, 50)
    result = np.asarray(trim_black_borders(frame))
    assert result.shape[1] == 720
    assert 400 <= result.shape[0] < 430
    assert (result[:, :, 0] == 160).sum() == 400 * 720
    # No bars: a dark scene and a fully black fade keep their original size.
    for color in [(5, 5, 5), (0, 0, 0), (200, 40, 10)]:
        plain = np.full((100, 200, 3), color, dtype=np.uint8)
        assert trim_black_borders(plain).size == (200, 100)


def test_scanning_covers_video_ending_and_rejects_invented_ranges_or_quotes():
    windows = edit.scan_windows(108.8)
    assert len(windows) == edit.MAX_WINDOWS
    assert windows[0]['start'] == 0 and windows[-1]['end'] == pytest.approx(108.8)
    assert all(row['end'] - row['start'] <= 6.000001 for row in windows)
    script = '警方核对护照。房内发现玻璃管。'
    payload = {'segments': [
        {'window': 0, 'start': 1, 'end': 5, 'quote': '警方核对护照'},
        {'window': 0, 'start': 1, 'end': 5, 'quote': '警方核对护照'},
        {'window': 0, 'start': 5, 'end': 10, 'quote': '房内发现玻璃管'},
        {'window': 0, 'start': 2, 'end': 4, 'quote': '嫌疑人已被判刑'},
        {'window': 0, 'start': float('nan'), 'end': 5, 'quote': '警方核对护照'},
    ]}
    assert len(edit.validate_segments(payload, windows, script)) == 1
    assert edit.validate_segments({'segments': []}, windows, script) == []
    with pytest.raises(ValueError, match='无效'):
        edit.validate_segments({'segments': payload['segments'][2:]}, windows, script)


def test_analysis_uses_frames_at_both_ends_and_caches_only_the_validated_plan(tmp_path):
    source = tmp_path / 'input.mp4'
    source.write_bytes(b'fake source; frames come from the test reader')
    clip = MagicMock(duration=20)
    clip.get_frame.return_value = np.full((100, 160, 3), 80, dtype=np.uint8)
    provider = SimpleNamespace(adapter='openai_compatible', provider_id='test',
        config_key=lambda field: field, resolve_base_url=lambda _: 'https://test.invalid/v1',
        resolve_model_name=lambda _: 'test-vision')
    response = SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
        content=json.dumps({'segments': [{'window': 0, 'start': 1, 'end': 4, 'quote': '警方核对护照'}]})))])
    with (patch.object(edit.config, 'app', {'api_key': 'test-only'}),
          patch.object(edit, 'get_llm_provider', return_value=provider),
          patch.object(edit.utils, 'storage_dir', side_effect=storage(tmp_path)),
          patch.object(edit, 'OpenAI'), patch.object(edit, 'trace_sdk_call', return_value=response) as call):
        first = edit.analyse_video(source, clip, '警方核对护照。')
        assert max(args.args[0] for args in clip.get_frame.call_args_list) > 19
        assert len([row for row in call.call_args.kwargs['messages'][1]['content']
                    if row['type'] == 'image_url']) == 12
        second = edit.analyse_video(source, clip, '警方核对护照。')
        assert first == second and call.call_count == 1
        edit.analyse_video(source, clip, '警方核对护照。另有新进展。')
        assert call.call_count == 2  # Changed narration cannot reuse a stale edit.


def test_narration_order_and_real_caption_times_override_upload_order(tmp_path):
    script = '警方核对护照。房内发现玻璃管。'
    captions = tmp_path / 'subtitle.srt'
    captions.write_text('1\n00:00:00,000 --> 00:00:02,000\n警方核对护照\n\n'
                        '2\n00:00:05,000 --> 00:00:08,000\n房内发现玻璃管\n')
    assets = [
        {'kind': 'video', 'start': 0, 'end': 100, 'segments': [
            {'start': 70, 'end': 74, 'quote': '房内发现玻璃管'}]},
        {'kind': 'video', 'start': 0, 'end': 100, 'segments': [
            {'start': 30, 'end': 34, 'quote': '警方核对护照'}]},
    ]
    result = edit.build_content_schedule(assets, 10, script, str(captions))
    motion = [row for row in result if row['kind'] == 'video']
    assert [(row['index'], row['source_start'], row['at'], row['seconds']) for row in motion] == [
        (1, 30, 0, 4), (1, 30, 4, 1), (0, 70, 5, 4), (0, 70, 9, 1)]
    assert sum(row['seconds'] for row in result) == 10
    assert len(motion) == 4
    assert all(row['kind'] == 'video' for row in result)
    with pytest.raises(ValueError, match='依据'):
        edit.build_content_schedule(assets, 10, '不相关的其他新闻。')


def test_real_output_crops_bars_cuts_source_offsets_and_keeps_the_same_audio(tmp_path):
    source = tmp_path / 'padded.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=red:s=160x90:r=4:d=2',
           '-f', 'lavfi', '-i', 'color=blue:s=160x90:r=4:d=2',
           '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=2',
           '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono:d=2',
           '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0,pad=160:288:0:99:black[v];'
                              '[2:a][3:a]concat=n=2:v=0:a=1[a]',
           '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-c:a', 'aac', source)
    card = tmp_path / 'card.png'
    Image.new('RGB', (1080, 1920), (80, 30, 110)).save(card)
    script = '先展示蓝色画面。再展示红色画面。'
    materials = [MaterialInfo(provider='local', url=str(card), source_info={
        'manual_upload_asset': True, 'content_edit': True, 'kind': 'video',
        'file': str(source), 'start': 0, 'end': 4, 'segments': [
            {'start': 2.5, 'end': 3.5, 'quote': '先展示蓝色画面'},
            {'start': .5, 'end': 1.5, 'quote': '再展示红色画面'}]})]
    with (patch.object(visuals.utils, 'storage_dir', return_value=str(tmp_path)),
          patch.object(visuals.utils, 'task_dir', return_value=str(tmp_path)), patch.object(video, 'fps', 4)):
        output = visuals.render_uploaded_visuals('fixture', materials, 3.8, threads=1, script=script)
    with VideoFileClip(output, audio=False) as clip:
        first, second = clip.get_frame(.5), clip.get_frame(2.5)
        assert first[950, 540, 2] > 200 and second[950, 540, 0] > 200
        # The middle window's top used to be baked-in black letterboxing.
        assert first[700, 540, 2] > 100
        np.testing.assert_allclose(first[200, 200], (80, 30, 110), atol=6)
    audio = decode(tmp_path / visuals.SOURCE_AUDIO_FILENAME)
    assert rms_at(audio, .5) < .0001  # Blue excerpt was silent in the original.
    assert rms_at(audio, 2.5) > .05   # Red excerpt retains the red scene's sound.
    assert rms_at(audio, 3.5) > .05  # The short red excerpt and its sound repeat together.


def test_mixed_upload_replaces_replays_with_a_selection_of_uploaded_photos():
    script = '警方核对护照。随后公布查获的物品。'
    photos = [{'kind': 'image'} for _ in range(13)]
    video_asset = {'kind': 'video', 'start': 0, 'end': 60, 'segments': [
        {'start': 20, 'end': 25, 'quote': '警方核对护照'},
        {'start': 40, 'end': 44, 'quote': '随后公布查获的物品'},
    ]}
    result = edit.build_content_schedule([*photos, video_asset], 120, script)
    images = [row for row in result if row['kind'] == 'image']
    assert len({row['index'] for row in images}) >= 3
    assert images[0]['at'] > 0 and images[-1]['at'] > 60
    assert result[0]['source_start'] == 20 and result[0]['seconds'] == 5
    assert sum(row['seconds'] for row in result) == pytest.approx(120)
    for first, second in zip(result, result[1:]):
        assert first['at'] + first['seconds'] == pytest.approx(second['at'])


def test_mixed_upload_reserves_a_photo_even_without_replay_gaps():
    script = '警方核对护照。'
    video_asset = {'kind': 'video', 'start': 0, 'end': 40, 'segments': [
        {'start': 20, 'end': 26, 'quote': '警方核对护照'},
    ]}
    result = edit.build_content_schedule([video_asset, {'kind': 'image'}], 6, script)
    assert [row['kind'] for row in result] == ['video', 'image', 'video']
    assert result[-1]['source_start'] == pytest.approx(20 + result[-1]['at'])
    assert sum(row['seconds'] for row in result) == pytest.approx(6)


def test_video_analysis_retries_with_fewer_frames_after_timeout(tmp_path):
    import httpx
    from openai import APITimeoutError

    source = tmp_path / 'long.mp4'
    source.write_bytes(b'test source')
    clip = MagicMock(duration=900)
    clip.get_frame.return_value = np.full((100, 160, 3), 80, dtype=np.uint8)
    provider = SimpleNamespace(adapter='openai_compatible', provider_id='test',
        config_key=lambda field: field, resolve_base_url=lambda _: 'https://test.invalid/v1',
        resolve_model_name=lambda _: 'test-vision')
    final_window = edit.scan_windows(900)[-1]
    segment = {'window': final_window['id'], 'start': final_window['start'] + 1,
               'end': final_window['start'] + 4, 'quote': '警方核对护照'}
    response = SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
        content=json.dumps({'segments': [segment]})))])
    progress = []
    with (patch.object(edit.config, 'app', {'api_key': 'test-only'}),
          patch.object(edit, 'get_llm_provider', return_value=provider),
          patch.object(edit.utils, 'storage_dir', side_effect=storage(tmp_path)),
          patch.object(edit, 'OpenAI') as client,
          patch.object(edit, 'trace_sdk_call', side_effect=[
              APITimeoutError(request=httpx.Request('POST', 'https://test.invalid/v1')), response,
          ]) as call):
        result = edit.analyse_video(source, clip, '警方核对护照。', report_progress=progress.append)
        assert edit.analyse_video(source, clip, '警方核对护照。') == result
    assert result[0]['start'] == pytest.approx(segment['start'])
    assert call.call_count == 2 and '重试一次' in progress[0]
    picture_counts = [sum(row['type'] == 'image_url' for row in step.kwargs['messages'][1]['content'])
                      for step in call.call_args_list]
    assert picture_counts == [36, 6]
    assert [step.kwargs['timeout'] for step in client.call_args_list] == list(edit.ANALYSIS_TIMEOUTS)
    with pytest.raises(ValueError, match='无效'):
        edit.validate_segments({'segments': [segment]}, edit.scan_windows(900)[:2], '警方核对护照。')
