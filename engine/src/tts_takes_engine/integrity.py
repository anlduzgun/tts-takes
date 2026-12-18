"""Verify managed weights in both the Studio and an isolated engine process."""

import hashlib
from pathlib import Path


def verify_snapshot(folder, models):
    """Check every listed file before deserialization. HF snapshots can link to shared cache blobs."""
    expected = models.get('sha256')
    if expected is None:
        return
    for name in models['files']:
        digest = hashlib.sha256()
        path = Path(folder) / name
        with path.open('rb') as data:
            while chunk := data.read(4 * 1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != expected.get(name):
            raise SystemExit(f'{path}: SHA-256 mismatch. Restore the trusted model files before loading this engine.')
