import asyncio
from io import BytesIO
from pathlib import Path
import shutil
import subprocess

import httpx
import pytest
from starlette.applications import Starlette

from app.services import material_upload, mobile_api, mobile_works, news_country


@pytest.fixture
def access(tmp_path, monkeypatch):
    from app.utils import utils
    def storage(sub_dir='', create=False):
        target = tmp_path / sub_dir
        if create:
            target.mkdir(parents=True, exist_ok=True)
        return str(target)
    async def user(request):
        return {'employee_id': request.headers.get('X-Test-Owner', 'ordinary'), 'role': 'editor'}
    monkeypatch.setattr(utils, 'storage_dir', storage)
    monkeypatch.setattr(mobile_api, '_user', user)
    monkeypatch.setattr(mobile_works, 'can_share', lambda user, root: user['employee_id'] == 'sharing')
    monkeypatch.setattr(news_country, 'SITE_HOST', 'thais.com')


def test_only_server_authorized_share_accounts_get_size_exemption(access, monkeypatch):
    monkeypatch.setattr(mobile_api, '_options', lambda: {'upload_limits': {'video_mb': 200}})
    privileged = mobile_api._options_for_user({'employee_id': 'sharing'})['upload_limits']
    ordinary = mobile_api._options_for_user({'employee_id': 'ordinary'})['upload_limits']
    assert privileged['unrestricted_video_size'] is True
    assert ordinary['unrestricted_video_size'] is False
    assert ordinary['video_mb'] == privileged['video_mb'] == 200  # Older clients still decode.
    assert ordinary['video_chunk_upload'] is True


def test_exemption_does_not_change_other_newsrooms(access, monkeypatch):
    monkeypatch.setattr(news_country, 'SITE_HOST', 'yuenan.com')
    assert mobile_api._unrestricted_video_upload({'employee_id': 'sharing'}) is False


def test_video_exemption_keeps_image_size_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(material_upload, 'uploaded_material_dir', lambda **kwargs: str(tmp_path))
    monkeypatch.setattr(material_upload, 'MAX_IMAGE_MATERIAL_UPLOAD_BYTES', 8)
    with pytest.raises(material_upload.MaterialUploadError, match='image material exceeds'):
        material_upload._stage_material_upload('image.jpg', BytesIO(b'x' * 16), unrestricted_video_size=True)


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='requires FFmpeg')
@pytest.mark.parametrize('kind', ['material', 'work'])
def test_five_minute_original_resumes_over_normal_size_cap_for_share_account(access, tmp_path, monkeypatch, kind):
    sample = tmp_path / 'five-minutes.mp4'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                    '-i', 'color=s=160x90:r=2:d=300', '-c:v', 'libx264', '-preset', 'ultrafast',
                    '-movflags', '+faststart', str(sample)], check=True)
    payload = sample.read_bytes()
    # Lower the ordinary cap to exercise both gates without a 200 MB test fixture.
    monkeypatch.setattr(material_upload, 'MAX_VIDEO_MATERIAL_UPLOAD_BYTES', len(payload) // 2)
    part_size = max(4096, (len(payload) + 2) // 3)
    monkeypatch.setattr(mobile_api, '_WORK_UPLOAD_PART_BYTES', part_size)
    path = f'{mobile_api.PREFIX}/uploads/{kind}-parts/' + 'c' * 64
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=Starlette(routes=mobile_api.routes)), base_url='http://test') as client:
            async def send(offset, owner):
                return await client.post(path, headers={'X-Test-Owner': owner,
                    'X-KPOS-Upload-Size': str(len(payload)), 'X-KPOS-Upload-Offset': str(offset),
                    'X-KPOS-Unrestricted': 'true'}, files={'file': ('five-minutes.mp4', payload[offset:offset+part_size], 'video/mp4')})
            denied = await send(0, 'ordinary')
            assert denied.status_code == 413
            first = await send(0, 'sharing')
            assert first.status_code == 200, first.text
            assert (await send(0, 'sharing')).json() == first.json()
            for offset in range(part_size, len(payload), part_size):
                response = await send(offset, 'sharing')
                assert response.status_code == 200, response.text
            receipt = response.json()['receipt']
            assert receipt['duration'] >= 299.9
            private = await client.get(path, headers={'X-Test-Owner': 'ordinary'})
            assert private.json() == {'offset': 0, 'receipt': None}
            import json
            saved = json.loads((tmp_path/'mobile_uploads'/(receipt['upload_id']+'.json')).read_text())
            assert Path(saved['material']['url']).read_bytes() == payload
            assert saved.get('finished_work', False) == (kind == 'work')
    asyncio.run(exercise())
