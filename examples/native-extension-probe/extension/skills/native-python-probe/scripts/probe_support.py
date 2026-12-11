"""A sibling import and deterministic challenge for the native extension probe."""
import hashlib
from pathlib import Path


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def challenge_sha256(run_id: str) -> str:
    return hashlib.sha256(('native-import:' + run_id).encode('utf-8')).hexdigest()
