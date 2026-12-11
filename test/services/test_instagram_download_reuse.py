import json
import os
from pathlib import Path
import pytest
from app.services import mobile_download as download

URL = 'https://www.instagram.com/reel/Df9uBNRCVQ2/'


def seed(base, *, url=URL, age=0, bytes_value=2048):
    folder = base / ('a' * 32)
    folder.mkdir()
    (folder / 'media.mp4').write_bytes(b'v' * 2048)
    metadata = folder / 'source.json'
    # Normal downloads rename the media after social_video saves this stale path.
    metadata.write_text(json.dumps({'platform': 'instagram', 'url': url,
                                    'file': '/old/path/renamed.mp4', 'bytes': bytes_value,
                                    'quality_selection': download.social_video.QUALITY_SELECTION_VERSION,
                                    'title': 'Public video', 'uploader': 'author'}))
    os.utime(metadata, (download.time() - age, download.time() - age))
    return folder


def test_retry_uses_completed_file_without_contacting_instagram(tmp_path, monkeypatch):
    monkeypatch.setenv('KPOS_DOWNLOAD_DIR', str(tmp_path))
    seed(tmp_path)
    monkeypatch.setattr(download.social_video, 'fetch', lambda *a, **k: pytest.fail('must reuse the public file'))
    monkeypatch.setattr(download.social_video, '_pace', lambda *a, **k: pytest.fail('no platform request'))
    result = download._fetch({'job_id': 'b' * 32, 'url': URL})
    assert result['bytes'] == 2048 and result['title'] == 'Public video'
    assert result['source_url'] == URL and result['file_type'] == 'mp4'
    assert (tmp_path / ('b' * 32) / 'media.mp4').read_bytes() == b'v' * 2048
    # The reused task is itself reusable after the earlier folder is pruned.
    import shutil
    shutil.rmtree(tmp_path / ('a' * 32))
    assert download._fetch({'job_id': 'c' * 32, 'url': URL})['bytes'] == 2048


@pytest.mark.parametrize('failure', ['expired', 'different_post', 'partial', 'symlink', 'missing', 'bad_json', 'old_quality'])
def test_incomplete_or_wrong_cached_file_is_not_reused(tmp_path, monkeypatch, failure):
    monkeypatch.setenv('KPOS_DOWNLOAD_DIR', str(tmp_path))
    source = seed(tmp_path, url=URL.replace('Df9uBNRCVQ2', 'OtherPost') if failure == 'different_post' else URL,
                  age=download.DAY + 1 if failure == 'expired' else 0,
                  bytes_value=4096 if failure == 'partial' else 2048)
    media = source / 'media.mp4'
    if failure == 'symlink':
        outside = tmp_path / 'outside.mp4'; outside.write_bytes(media.read_bytes())
        media.unlink(); media.symlink_to(outside)
    if failure == 'missing':media.unlink()
    if failure == 'bad_json':(source / 'source.json').write_text('incomplete')
    if failure == 'old_quality':
        path = source / 'source.json'; info = json.loads(path.read_text())
        info.pop('quality_selection'); path.write_text(json.dumps(info))
    destination = tmp_path / ('b' * 32); destination.mkdir()
    assert download._reuse_instagram(URL, destination) is None
    assert not list(destination.iterdir())


def test_reel_and_post_links_identify_same_public_media(tmp_path, monkeypatch):
    monkeypatch.setenv('KPOS_DOWNLOAD_DIR', str(tmp_path)); seed(tmp_path)
    destination = tmp_path / ('b' * 32); destination.mkdir()
    assert download._reuse_instagram(URL.replace('/reel/', '/p/'), destination)['cached']
    assert download._reuse_instagram('https://www.facebook.com/reel/Df9uBNRCVQ2/', destination) is None


def test_account_reel_share_reaches_oneclick_confirmation(tmp_path, monkeypatch):
    from app.services import mobile_oneclick

    monkeypatch.setenv('KPOS_DOWNLOAD_DIR', str(tmp_path))
    seed(tmp_path)
    monkeypatch.setattr(download.social_video, 'fetch', lambda *a, **k: pytest.fail('must reuse the public file'))
    monkeypatch.setattr(mobile_oneclick, 'probe', lambda _: {
        'width': 720, 'height': 1280, 'duration': 24, 'has_audio': True,
    })
    shared = URL.replace('/reel/', '/account.name/reel/') + '?igsh=sample'
    url = download.prepare(f'看看这条影片 {shared}')
    script = ('曼谷一间音乐厅举办传统乐器演出，来自当地的三支乐团参与。'
              '主办方表示，这场音乐会持续近两个小时，演出曲目包括多首传统作品。')

    def register(path, owner):
        assert owner == 'employee-a'
        assert path.read_bytes() == b'v' * 2048
        return 'c' * 32

    result = mobile_oneclick._recognise(
        {'url': url, 'owner': 'employee-a', 'style': 'standard'},
        listen=lambda _: {'text': script, 'language': 'zh'},
        write=lambda _: {'title': '曼谷传统乐器演出', 'script': script, 'chars': len(script), 'seconds': 15, 'check': []},
        review=lambda draft, *_: draft,
        register=register,
        research=lambda *_: pytest.fail('must not look up supplemental sources'),
    )

    assert result['source_url'] == URL
    assert result['platform'] == 'Instagram'
    assert (result['layout'], result['frame_fit']) == ('fullscreen', 'cover')
    assert result['upload_id'] == 'c' * 32
