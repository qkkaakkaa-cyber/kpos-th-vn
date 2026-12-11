"""Expire uploaded works and their staging files without touching generated jobs."""

import fcntl
import hashlib
from pathlib import Path
import re
import shutil
import time
from uuid import UUID

from app.services import mobile_works as works

SECONDS = works.UPLOAD_KEEP_DAYS * 86400
PARTIAL_TTL = 24 * 60 * 60
_RECEIPT_NAME = re.compile(r"[a-f0-9]{32}\.json")
_MATERIAL_NAME = re.compile(r"[a-f0-9]{32}\.[a-z0-9]+")
_JOB_NAME = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def _upload_source(record, material_root):
    material = record.get("material")
    if not isinstance(material, dict) or material.get("provider") != "local":
        return None
    path = Path(str(material.get("url") or ""))
    if path.parent == material_root and _MATERIAL_NAME.fullmatch(path.name) and not path.is_symlink():
        return path
    return None


def _referenced_materials(folders, candidates):
    """Legacy receipts could be reused for a manual edit; preserve those inputs."""
    if not candidates:
        return set()
    pinned = set()
    for folder in folders:
        if works.is_uploaded_work(folder):
            continue
        for name in ("news-job-request.json", "mobile-manual-request.json", "script.json"):
            document = works._read(folder / name)
            params = document.get("params", document)
            materials = params.get("video_materials") if isinstance(params, dict) else None
            for material in materials if isinstance(materials, list) else []:
                if not isinstance(material, dict):
                    continue
                path = Path(str(material.get("url") or ""))
                if path in candidates:
                    pinned.add(path)
    return pinned


def cleanup_expired(tasks_root, uploads_root, material_root, *, now=None, apply=False):
    """Preview by default. The maintenance job calls this with apply=True."""
    now = time.time() if now is None else now
    root, uploads_root, material_root = map(Path, (tasks_root, uploads_root, material_root))
    folders = [p for p in root.iterdir() if _JOB_NAME.fullmatch(p.name) and not p.is_symlink() and p.is_dir()]
    uploaded = {}
    for folder in folders:
        if not works.is_uploaded_work(folder):
            continue
        started = works._uploaded_at(folder, works._read(folder / works.WORK))
        if not started:
            try:
                started = (folder / "news-job-request.json").stat().st_mtime
            except FileNotFoundError:
                continue
        uploaded[folder.name] = started

    legacy = set()
    candidates = []
    if uploads_root.is_dir() and not uploads_root.is_symlink():
        for receipt in uploads_root.iterdir():
            if not _RECEIPT_NAME.fullmatch(receipt.name) or receipt.is_symlink():
                continue
            try:
                if receipt.stat().st_mtime + SECONDS > now:
                    continue
            except FileNotFoundError:
                continue
            record = works._read(receipt)
            source = _upload_source(record, material_root)
            if source is None or record.get("kind") != "video":
                continue
            digest = hashlib.sha256(f"finished-work|{record.get('owner')}|{receipt.stem}".encode()).digest()[:16]
            linked_since = uploaded.get(str(UUID(bytes=digest, version=4)))
            dedicated = record.get("finished_work") is True
            if not dedicated and linked_since is None:
                continue
            if not dedicated:
                legacy.add(source)
            candidates.append((receipt, source, record))
    pinned = _referenced_materials(folders, legacy)

    counts = {"uploaded_works": 0, "staged_uploads": 0, "shared_sources_preserved": len(pinned)}
    for receipt, source, record in candidates:
        if source in pinned:
            continue
        if apply:
            with (uploads_root / f".receipt-{receipt.stem[:2]}.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                if works._read(receipt) != record or source.is_symlink():
                    continue
                source.unlink(missing_ok=True)
                receipt.unlink(missing_ok=True)
        counts["staged_uploads"] += 1

    for name, started in uploaded.items():
        if started + SECONDS > now:
            continue
        folder = root / name
        if apply:
            if folder.is_symlink() or not works.is_uploaded_work(folder):
                continue
            shutil.rmtree(folder)
        counts["uploaded_works"] += 1
    scratch = [(root, ".finished-work-*")]
    scratch.extend((root / name, ".share-covers-*") for name in uploaded)
    counts["stale_scratch"] = 0
    for parent, pattern in scratch:
        for path in parent.glob(pattern):
            try:
                if path.is_symlink() or not path.is_dir() or path.stat().st_mtime + PARTIAL_TTL > now:
                    continue
                if apply:
                    shutil.rmtree(path)
                counts["stale_scratch"] += 1
            except FileNotFoundError:
                continue
    return counts


def cleanup_parts(root, active_id=None, *, now=None):
    cutoff = (time.time() if now is None else now) - PARTIAL_TTL
    for path in root.glob(".work-upload-*.part"):
        upload_id = path.stem.removeprefix(".work-upload-")
        if path.is_symlink() or upload_id == active_id or not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            continue
        try:
            if path.stat().st_mtime >= cutoff:
                continue
            with (root / f".receipt-{upload_id[:2]}.lock").open("a") as mutex:
                fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if path.stat().st_mtime < cutoff:
                    path.with_suffix(".meta").unlink(missing_ok=True)
                    path.unlink(missing_ok=True)
        except (FileNotFoundError, BlockingIOError):
            continue
