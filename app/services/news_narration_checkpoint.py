"""Small, private draft checkpoints for resuming a news narration request."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from uuid import uuid4


MAX_CHECKPOINT_BYTES = 256 * 1024
MAX_CANDIDATES = 3
MAX_CANDIDATE_CHARS = 16000
_FIELDS = {"schema_version", "fingerprint", "candidates", "updated_at_utc"}


def _valid_candidates(candidates):
    return (
        isinstance(candidates, list)
        and len(candidates) <= MAX_CANDIDATES
        and all(isinstance(value, str) and value.strip()
                and len(value) <= MAX_CANDIDATE_CHARS for value in candidates)
    )


class NarrationCheckpoint:
    def __init__(self, folder: Path | str, fingerprint: str):
        if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            raise ValueError("Narration checkpoint fingerprint must be a SHA256 hex digest")
        self.folder = Path(folder)
        self.fingerprint = fingerprint
        self.path = self.folder / f"{fingerprint}.json"

    def load_candidates(self) -> list[str]:
        try:
            if self.folder.is_symlink() or self.path.is_symlink():
                return []
            with self.path.open("rb") as handle:
                raw = handle.read(MAX_CHECKPOINT_BYTES + 1)
            if len(raw) > MAX_CHECKPOINT_BYTES:
                return []
            payload = json.loads(raw)
            if not isinstance(payload, dict) or set(payload) != _FIELDS:
                return []
            if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
                return []
            if payload["fingerprint"] != self.fingerprint or not _valid_candidates(payload["candidates"]):
                return []
            timestamp = payload["updated_at_utc"]
            if not isinstance(timestamp, str) or len(timestamp) > 80:
                return []
            if datetime.fromisoformat(timestamp).tzinfo is None:
                return []
            return list(payload["candidates"])
        except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
            return []

    def save_candidates(self, candidates: list[str]) -> None:
        if not _valid_candidates(candidates):
            raise ValueError("Narration checkpoints require at most three nonempty draft strings")
        payload = {
            "schema_version": 1,
            "fingerprint": self.fingerprint,
            "candidates": list(candidates),
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        if len(raw) > MAX_CHECKPOINT_BYTES:
            raise ValueError("Narration checkpoint exceeds its size limit")
        if self.folder.is_symlink():
            raise ValueError("Narration checkpoint folder must not be a symlink")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        temporary = self.folder / f".{self.fingerprint}.{uuid4().hex}.tmp"
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
