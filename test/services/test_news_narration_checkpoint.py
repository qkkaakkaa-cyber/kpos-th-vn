from datetime import datetime, timezone
from hashlib import sha256
import json

import pytest

from app.services import news_narration_checkpoint as checkpoints


FINGERPRINT = sha256(b"article, date, duration and editorial requirements").hexdigest()


@pytest.fixture
def checkpoint(tmp_path):
    return checkpoints.NarrationCheckpoint(tmp_path / "drafts", FINGERPRINT)


def write_payload(checkpoint, **changes):
    payload = {
        "schema_version": 1, "fingerprint": FINGERPRINT,
        "candidates": ["警方通报案件进展。"],
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload.update(changes)
    checkpoint.folder.mkdir(exist_ok=True)
    checkpoint.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_missing_checkpoint_has_no_draft_and_does_not_create_a_directory(checkpoint):
    assert checkpoint.load_candidates() == []
    assert not checkpoint.folder.exists()


def test_checkpoint_preserves_each_completed_stage_with_private_permissions(checkpoint):
    initial = "警方通报，两名中国公民已获救。"
    rewrite = "两名中国公民获救，警方正追查案件。"
    checkpoint.save_candidates([initial])
    assert checkpoint.load_candidates() == [initial]
    checkpoint.save_candidates([initial, rewrite])
    assert checkpoint.load_candidates() == [initial, rewrite]
    assert checkpoint.path.name == FINGERPRINT + ".json"
    assert checkpoint.path.stat().st_mode & 0o777 == 0o600
    assert checkpoint.folder.stat().st_mode & 0o777 == 0o700
    assert list(checkpoint.folder.iterdir()) == [checkpoint.path]
    payload = json.loads(checkpoint.path.read_text())
    assert set(payload) == {"schema_version", "fingerprint", "candidates", "updated_at_utc"}
    assert datetime.fromisoformat(payload["updated_at_utc"]).tzinfo is not None


@pytest.mark.parametrize("fingerprint", ["../outside", "a" * 63, "A" * 64, "g" * 64, "a" * 64 + "/file", None])
def test_fingerprint_cannot_select_an_arbitrary_file(tmp_path, fingerprint):
    with pytest.raises(ValueError, match="fingerprint"):
        checkpoints.NarrationCheckpoint(tmp_path, fingerprint)


@pytest.mark.parametrize("candidates", [
    "not a list", {"api_key": "do-not-save-this-secret"}, [""], ["  \n"],
    [None], [123], ["有效稿", {"api_key": "do-not-save-this-secret"}],
    ["稿件"] * 4, ["字" * (checkpoints.MAX_CANDIDATE_CHARS + 1)],
])
def test_invalid_drafts_and_metadata_are_not_written(checkpoint, candidates):
    with pytest.raises(ValueError):
        checkpoint.save_candidates(candidates)
    assert not checkpoint.path.exists()
    assert not checkpoint.folder.exists()


@pytest.mark.parametrize("changes", [
    {"schema_version": 2}, {"schema_version": True}, {"fingerprint": "b" * 64},
    {"candidates": [""]}, {"candidates": [None]}, {"candidates": ["稿件"] * 4},
    {"candidates": ["字" * (checkpoints.MAX_CANDIDATE_CHARS + 1)]},
    {"updated_at_utc": "invalid"}, {"updated_at_utc": "2026-10-26T10:00:00"},
    {"api_key": "untrusted-metadata-must-not-be-returned"},
])
def test_stale_or_malformed_records_are_never_returned_as_narration(checkpoint, changes):
    write_payload(checkpoint, **changes)
    assert checkpoint.load_candidates() == []


@pytest.mark.parametrize("contents", [
    b"not-json", b"[1,2]", b"null", b"\xff\xff", b"{}", b"[" * 2000 + b"]" * 2000,
])
def test_corrupted_or_incomplete_files_are_ignored(checkpoint, contents):
    checkpoint.folder.mkdir()
    checkpoint.path.write_bytes(contents)
    assert checkpoint.load_candidates() == []


def test_oversized_file_is_not_loaded(checkpoint):
    checkpoint.folder.mkdir()
    checkpoint.path.write_bytes(b" " * (checkpoints.MAX_CHECKPOINT_BYTES + 1))
    assert checkpoint.load_candidates() == []


def test_failed_atomic_replace_keeps_the_previous_draft_and_cleans_temp(checkpoint, monkeypatch):
    checkpoint.save_candidates(["已有可恢复初稿。"])
    previous = checkpoint.path.read_bytes()

    def fail_replace(_source, _target):
        raise OSError("fixture interrupted write")

    monkeypatch.setattr(checkpoints.os, "replace", fail_replace)
    with pytest.raises(OSError, match="interrupted"):
        checkpoint.save_candidates(["新的改稿。"])
    assert checkpoint.path.read_bytes() == previous
    assert list(checkpoint.folder.iterdir()) == [checkpoint.path]


def test_the_maximum_three_unicode_drafts_fit_and_round_trip(checkpoint):
    candidates = ["图" * 16000, "a" * 16000, "🙂" * 16000]
    checkpoint.save_candidates(candidates)
    assert checkpoint.path.stat().st_size <= checkpoints.MAX_CHECKPOINT_BYTES
    assert checkpoint.load_candidates() == candidates


def test_symlink_checkpoint_does_not_read_an_unrelated_file(checkpoint, tmp_path):
    target = tmp_path / "unrelated.json"
    target.write_text('{"api_key":"unrelated-secret"}')
    checkpoint.folder.mkdir()
    checkpoint.path.symlink_to(target)
    assert checkpoint.load_candidates() == []
    checkpoint.save_candidates(["新的安全稿件。"])
    assert not checkpoint.path.is_symlink()
    assert target.read_text() == '{"api_key":"unrelated-secret"}'


def test_symlink_folder_is_not_used_for_checkpoint_writes(checkpoint, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    checkpoint.folder.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        checkpoint.save_candidates(["稿件。"])
    assert checkpoint.load_candidates() == []
    assert list(target.iterdir()) == []
