import asyncio
from pathlib import Path
import subprocess

import httpx
import pytest
import shutil
from starlette.applications import Starlette

from app.services import mobile_api


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg and ffprobe")
def test_receipt_survives_lost_response_and_is_owner_scoped(tmp_path, monkeypatch):
    asyncio.run(exercise_upload(tmp_path, monkeypatch))


async def exercise_upload(tmp_path, monkeypatch):
    from app.utils import utils

    def storage(sub_dir="", create=False):
        target = tmp_path / sub_dir
        if create:
            target.mkdir(parents=True, exist_ok=True)
        return str(target)

    async def user(request):
        return {"employee_id": request.headers["x-test-owner"]}

    monkeypatch.setattr(utils, "storage_dir", storage)
    monkeypatch.setattr(mobile_api, "_user", user)
    video = tmp_path / "sample.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", "color=s=160x90:d=2", "-c:v", "libx264", str(video)], check=True)
    payload = video.read_bytes()
    key = "6" * 64
    headers = {"X-KPOS-Upload-Key": key, "X-Test-Owner": "test-a"}
    path = mobile_api.PREFIX + "/uploads"
    status = f"{path}/receipts/{key}"
    routes = [r for r in mobile_api.routes if r.path.startswith(path)]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=Starlette(routes=routes)),
                                 base_url="http://test") as client:
        assert (await client.get(status, headers=headers)).json() == {"state": "waiting", "receipt": None}
        async def send():
            return await client.post(path, headers=headers, files={"file": ("material.mp4", payload, "video/mp4")})
        first, retry = await asyncio.gather(send(), send())
        assert first.status_code == retry.status_code == 201, (first.text, retry.text)
        assert first.json() == retry.json()
        receipt = (await client.get(status, headers=headers)).json()
        assert receipt == {"state": "received", "receipt": first.json()}
        assert receipt["receipt"]["width"] == 160
        assert receipt["receipt"]["duration"] == 2
        assert (await client.get(status, headers={**headers, "X-Test-Owner": "test-b"})).json()["state"] == "waiting"
        assert (await client.get(f"{path}/receipts/bad", headers=headers)).status_code == 400
        assert len(list((tmp_path / "mobile_uploads").glob("*.json"))) == 1
        legacy = await client.post(path, headers={"X-Test-Owner": "test-a"},
                                   files={"file": ("material.mp4", payload, "video/mp4")})
        assert legacy.status_code == 201 and legacy.json()["upload_id"] != first.json()["upload_id"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg and ffprobe")
@pytest.mark.parametrize("finished_work", [True, False])
def test_video_parts_resume_and_deliver_the_same_movie(tmp_path, monkeypatch, finished_work):
    from app.services.material_upload import MAX_VIDEO_MATERIAL_UPLOAD_BYTES
    from app.utils import utils

    def storage(sub_dir="", create=False):
        target = tmp_path / sub_dir
        if create:
            target.mkdir(parents=True, exist_ok=True)
        return str(target)

    async def user(request):
        return {"employee_id": request.headers["x-test-owner"]}

    source = tmp_path / "sample.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", "color=s=160x90:d=1", "-c:v", "libx264", str(source)], check=True)
    payload = source.read_bytes()
    part_size = (len(payload) + 3) // 4
    monkeypatch.setattr(utils, "storage_dir", storage)
    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "_WORK_UPLOAD_PART_BYTES", part_size)
    kind = "work" if finished_work else "material"
    path = f"{mobile_api.PREFIX}/uploads/{kind}-parts/" + "a" * 64

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=Starlette(routes=mobile_api.routes)),
                                     base_url="http://test") as client:
            async def send(offset, total=len(payload)):
                return await client.post(path, headers={"X-Test-Owner": "test-a",
                    "X-KPOS-Upload-Size": str(total), "X-KPOS-Upload-Offset": str(offset)},
                    files={"file": ("sample.mp4", payload[offset:offset + part_size], "video/mp4")})

            async def status(owner="test-a"):
                return (await client.get(path, headers={"X-Test-Owner": owner})).json()

            assert (await send(0, MAX_VIDEO_MATERIAL_UPLOAD_BYTES + 1)).status_code == 413
            assert (await send(part_size)).status_code == 409
            first = await send(0)
            assert first.status_code == 200, first.text
            assert first.json() == (await send(0)).json() == await status() == {
                "offset": part_size, "receipt": None}
            assert await status("test-b") == {"offset": 0, "receipt": None}
            for offset in range(part_size, len(payload), part_size):
                last = await send(offset)
                assert last.status_code == 200, last.text
            receipt = last.json()["receipt"]
            assert receipt["width"] == 160
            assert (await send(offset)).json()["receipt"] == (await status())["receipt"] == receipt
            assert not list((tmp_path / "mobile_uploads").glob(".work-upload-*"))
            other = "material" if finished_work else "work"
            assert (await client.get(path.replace(f"/{kind}-parts/", f"/{other}-parts/"),
                                     headers={"X-Test-Owner": "test-a"})).json() == {"offset": 0, "receipt": None}
            if not finished_work:
                [material] = mobile_api._uploaded_materials([receipt["upload_id"]], {"employee_id": "test-a"})
                assert Path(material["url"]).read_bytes() == payload
                return
            with pytest.raises(mobile_api.ApiError):
                mobile_api._uploaded_materials([receipt["upload_id"]], {"employee_id": "test-a"})
            monkeypatch.setattr(mobile_api.mobile_works, "enqueue", lambda _: None)
            work = await client.post(f"{mobile_api.PREFIX}/jobs/import", headers={"X-Test-Owner": "test-a"},
                                     json={"upload_id": receipt["upload_id"]})
            assert work.status_code == 201, work.text
            assert (tmp_path / "tasks" / work.json()["id"] / "final-1.mp4").read_bytes() == payload

    asyncio.run(exercise())
