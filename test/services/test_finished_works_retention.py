import hashlib
import json
import os
from uuid import UUID, uuid4

from app.services import finished_works_retention as retention
from app.services import mobile_works as works

NOW = 2_000_000
OWNER = "MK-6612345"


def write(path, values):
    path.write_text(json.dumps(values), encoding="utf-8")


def test_expires_upload_wall_clock_and_clears_only_its_server_files(tmp_path):
    tasks, uploads, materials = (tmp_path / name for name in ("tasks", "receipts", "local_videos"))
    for path in (tasks, uploads, materials):
        path.mkdir()

    def stage(when, *, imported=False, dedicated=False):
        upload_id = uuid4().hex
        receipt = uploads / (upload_id + ".json")
        movie = materials / (uuid4().hex + ".mp4")
        movie.write_bytes(b"source")
        write(receipt, {"owner": OWNER, "kind": "video", "finished_work": dedicated,
                        "material": {"url": str(movie), "provider": "local"}})
        os.utime(receipt, (when, when))
        folder = None
        if imported:
            digest = hashlib.sha256(f"finished-work|{OWNER}|{upload_id}".encode()).digest()[:16]
            folder = tasks / str(UUID(bytes=digest, version=4))
            folder.mkdir()
            (folder / "final-1.mp4").write_bytes(b"work")
            (folder / "cover.jpg").write_bytes(b"cover")
            write(folder / "news-job-request.json", {"news_finished_work": True})
            works.register(folder, now=when)
        return folder, receipt, movie

    cutoff = NOW - retention.SECONDS
    expired, old_receipt, old_source = stage(cutoff, imported=True)
    shared, shared_receipt, shared_source = stage(cutoff, imported=True)
    recent, fresh_receipt, fresh_source = stage(cutoff + 1, imported=True, dedicated=True)
    _, orphan_receipt, orphan_source = stage(cutoff - 1, dedicated=True)
    _, unrelated_receipt, unrelated_source = stage(cutoff - 5)
    pushed = tasks / str(uuid4())
    pushed.mkdir()
    movie = pushed / "final-1.mp4"
    movie.write_bytes(b"generated")
    os.utime(movie, (cutoff - 86400, cutoff - 86400))
    write(pushed / works.WORK, {"pushed": True, "uploaded_at": cutoff - 86400})
    write(pushed / "news-job-request.json", {"params": {"video_materials": [{"url": str(shared_source)}]}})

    assert works.upload_expired(expired, now=NOW)
    assert not works.upload_expired(recent, now=NOW)
    assert works._expires_at(pushed, {"pushed": True, "uploaded_at": cutoff - 86400}) > NOW
    scratch = recent / ".share-covers-stranded"
    scratch.mkdir()
    (scratch / "temp.jpg").write_bytes(b"temporary")
    os.utime(scratch, (cutoff, cutoff))
    active = recent / ".share-covers-active"
    active.mkdir()
    os.utime(active, (NOW, NOW))
    interrupted = uploads / f".work-upload-{uuid4().hex}.part"
    interrupted.write_bytes(b"partial")
    interrupted.with_suffix(".meta").write_text("{}")
    os.utime(interrupted, (cutoff, cutoff))
    expected = {"uploaded_works": 2, "staged_uploads": 2, "shared_sources_preserved": 1, "stale_scratch": 1}
    assert retention.cleanup_expired(tasks, uploads, materials, now=NOW) == expected
    assert expired.exists() and old_source.exists()
    assert retention.cleanup_expired(tasks, uploads, materials, now=NOW, apply=True) == expected
    assert all(not p.exists() for p in (expired, shared, old_receipt, old_source, orphan_receipt, orphan_source, scratch))
    assert all(p.exists() for p in (recent, recent / "cover.jpg", fresh_receipt, fresh_source,
                                    pushed, shared_receipt, shared_source, unrelated_receipt, unrelated_source))
    assert active.exists()
    retention.cleanup_parts(uploads, now=NOW)
    assert not interrupted.exists() and not interrupted.with_suffix(".meta").exists()
