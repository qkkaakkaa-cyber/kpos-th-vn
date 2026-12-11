import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

import pytest
from app.models.schema import VideoParams
from app.services import news_quick_footage as footage


@pytest.mark.parametrize('url', [
    'https://127.0.0.1/clip.mp4', 'https://youtube.com.evil.test/watch?v=abcdefghijk',
    'https://user:pass@www.youtube.com/watch?v=abcdefghijk', 'https://youtube.com/playlist?list=x',
    'https://www.facebook.com/thairath/posts/123', 'http://youtu.be/abcdefghijk',
])
def test_only_individual_platform_videos_can_enter_downloader(url):
    assert footage.video_url(url) is None


def test_video_urls_are_normalized_without_tracking_or_playlist_parameters():
    assert footage.video_url('https://youtu.be/abcdefghijk?list=unrelated') == 'https://www.youtube.com/watch?v=abcdefghijk'
    assert footage.video_url('https://www.youtube.com/shorts/abcdefghijk') == 'https://www.youtube.com/watch?v=abcdefghijk'
    assert footage.video_url('https://www.facebook.com/thairath/videos/123/')


def test_newsroom_and_recent_date_are_required():
    article = {'published_date': '2026-11-08'}
    info = {'channel': 'THAIRATH TV', 'duration': 70, 'upload_date': '20261108'}
    assert footage._valid_metadata(info, article)
    for change in ({'channel': 'random vlog'}, {'upload_date': '20251108'}, {'upload_date': ''},
                   {'duration': float('nan')}, {'duration': True}):
        assert not footage._valid_metadata({**info, **change}, article)


def test_vision_requires_real_scene_and_literal_source_evidence():
    good = {'same_event': True, 'on_scene': True, 'start': 3, 'end': 9, 'evidence': '警方关闭四处路段'}
    assert footage.validated_range(good, 30, '曼谷警方关闭四处路段。') == (3, 9)
    for change in ({'same_event': 'true'}, {'on_scene': False}, {'evidence': '另一件事'},
                   {'start': -1}, {'end': 31}, {'end': 4}, {'start': float('nan')}):
        with pytest.raises(ValueError):
            footage.validated_range({**good, **change}, 30, '曼谷警方关闭四处路段。')


def test_quick_lookup_does_not_change_deep_manual_or_reviewed_workflows():
    params = VideoParams(video_subject='测试新闻', news_source_url='https://thais.com/news-1/', news_visual_effects=True)
    assert footage.eligible(params)
    for changes in ({'news_deep': True}, {'news_review_id': 'review'}, {'news_manual_upload': True},
                    {'news_footage_files': ['approved.mp4']}, {'news_visual_effects': False}):
        assert not footage.eligible(params.model_copy(update=changes))


def test_thai_production_sends_only_newsroom_originals_to_automatic_downloader(monkeypatch):
    from app.services import news, news_country, news_original_video

    raw = 'https://thais.com/wp-content/uploads/2026/12/newsroom.mp4'
    article_url = 'https://thais.com/news-1/'
    root = news._HTML('<video><source src="/wp-content/uploads/2026/12/newsroom.mp4"></video>'
                      '<iframe src="https://www.youtube.com/embed/abcdefghijk"></iframe>').root
    assert news_original_video.article_originals(root, article_url) == [raw]
    assert news_original_video.linked_originals('https://thais.com/wp-content/uploads/%2e%2e/elsewhere.mp4') == []
    monkeypatch.setattr(news_country, 'SITE_HOST', 'thais.com')
    called = []
    monkeypatch.setattr(footage, 'find', lambda task, article, *_a, **_kw: called.append(article) or {'files': ['approved']})
    watch = {'kind': 'video', 'url': 'https://youtu.be/abcdefghijk'}
    assert footage.for_production('job', {'url': article_url}, [watch], lambda _: None) == []
    assert not called
    leads = [{**watch, 'original_video_urls': [watch['url'], raw]}]
    assert footage.for_production('job', {'url': article_url}, leads, lambda _: None) == ['approved']
    assert called == [{'url': article_url, 'original_video_urls': [raw]}]


def test_daily_quick_footage_only_passes_authorized_or_reusable_youtube_results(monkeypatch):
    from app.services import news_country, news_material_search

    monkeypatch.setattr(news_country, 'SITE_HOST', 'thais.com')
    captured = []
    monkeypatch.setattr(footage, 'find', lambda task, article, *_a, **_kw:
                        captured.append(article) or {'files': ['approved.mp4']})
    article = {'url': 'https://thais.com/news-1/'}
    leads = [
        {'kind': 'video', 'url': 'https://youtu.be/abcdefghijk'},
        {'kind': 'video', 'url': 'https://youtu.be/lmnopqrstuv', 'reusable_youtube': True},
        {'kind': 'video', 'url': 'https://youtu.be/wtaDS-FAVKI',
         'youtube_channel_id': news_material_search.AUTHORIZED_FLASH_CHANNEL},
        {'kind': 'video', 'url': 'https://www.facebook.com/thaipbs/videos/123/', 'reusable_youtube': True},
    ]
    assert footage.for_production('job', article, leads, lambda _: None, allow_youtube=True) == ['approved.mp4']
    assert captured == [{**article, 'original_video_urls': [], 'prefer_full_footage': True,
                         'authorized_youtube_urls': ['https://www.youtube.com/watch?v=wtaDS-FAVKI'],
                         'reusable_youtube_urls': ['https://www.youtube.com/watch?v=lmnopqrstuv']}]


def test_wall_clock_timeout_stops_child_and_returns_images_with_explanation(tmp_path):
    real_popen = subprocess.Popen
    def hanging_worker(command, **kwargs):
        return real_popen([sys.executable, '-c', 'import time;time.sleep(20)'], **kwargs)
    with patch.object(footage.utils, 'task_dir', return_value=str(tmp_path)), \
         patch.object(footage.subprocess, 'Popen', side_effect=hanging_worker):
        # Avoid ps invoking our mocked worker too; the tested child has no descendants.
        with patch.object(footage, '_kill_tree', side_effect=lambda p: (p.kill(), p.wait())):
            began = time.monotonic()
            result = footage.find('test', {'title': '新闻', 'text': '原文'}, wait=0.3)
    assert time.monotonic() - began < 2
    assert result['files'] == [] and result['state'] == 'done'
    assert '上限' in result['status']
    assert json.loads((tmp_path / 'quick-footage.json').read_text())['files'] == []


@pytest.mark.parametrize("deep,expected", [(False, []), (True, ["approved-scene.mp4"])])
def test_only_deep_pipeline_reuses_previously_reviewed_external_footage(deep, expected):
    from app.services import task, news_visuals
    params = VideoParams(video_subject='测试新闻', video_source='local', news_source_url='https://thais.com/news-1/',
                         news_visual_effects=True, news_deep=deep, news_footage_files=["approved-scene.mp4"])
    with patch.object(news_visuals, 'render_news_visuals', return_value='timeline.mp4') as render:
        result = task.get_video_materials('test', params, [], 45)
    assert result == ['timeline.mp4']
    assert render.call_args.kwargs['footage_files'] == expected


def test_phone_progress_exposes_actual_footage_result_without_marking_quick_as_deep(tmp_path):
    from app.services import mobile_api
    status = {'state': 4, 'progress': 30, 'news_footage_state': 'done',
              'news_footage_detail': '未找到能核实的现场视频，使用原图',
              'news_preparation_done': True, 'news_preparation_progress': 100,
              'news_preparation_steps': [{'key': 'prepare_draft', 'name': '写稿', 'state': 'done', 'detail': ''}]}
    (tmp_path / 'news-job-request.json').write_text(json.dumps({'video_subject': '测试新闻'}))
    with patch.object(mobile_api.news_jobs, 'get_status', return_value=status), \
         patch.object(mobile_api.news_jobs, 'can_cancel', return_value=True):
        result = mobile_api._job(tmp_path, 'test-owner')
    assert result['deep'] is False
    step = next(step for step in result['steps'] if step['key'] == 'footage')
    assert step['state'] == 'done' and '使用原图' in step['detail']
    assert result['progress'] > 0
