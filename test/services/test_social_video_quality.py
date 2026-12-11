import time
import pytest
import yt_dlp
from app.services import social_video as social


def choose(tmp_path, sizes):
    formats = [{'format_id': 'audio', 'url': 'https://example.test/audio.m4a', 'ext': 'm4a',
                'vcodec': 'none', 'acodec': 'mp4a.40.2', 'abr': 96}]
    for name, width, height, bitrate, codec in sizes:
        formats.append({'format_id': name, 'url': f'https://example.test/{name}.mp4', 'ext': 'mp4',
                        'width': width, 'height': height, 'vcodec': codec, 'acodec': 'none', 'tbr': bitrate})
    options = social._options('instagram', tmp_path, time.monotonic() + 30, 720)
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.process_ie_result({'id': 'fixture', 'title': 'fixture', 'formats': formats}, download=False)
    return next(f for f in info['requested_formats'] if f['vcodec'] != 'none')['format_id']


@pytest.mark.parametrize('portrait', [True, False])
def test_resolution_limit_applies_to_short_dimension(tmp_path, portrait):
    sizes = [('360', 360, 640, 150, 'h264'), ('720-low', 720, 1280, 500, 'vp9'),
             ('720-best', 720, 1280, 2200, 'vp9'), ('1080', 1080, 1920, 4000, 'h264')]
    if not portrait:sizes = [(n, h, w, b, c) for n, w, h, b, c in sizes]
    assert choose(tmp_path, sizes) == '720-best'


def test_better_quality_is_not_invented_when_only_small_video_exists(tmp_path):
    assert choose(tmp_path, [('only-source', 360, 640, 150, 'h264')]) == 'only-source'
