"""Pastas de backup versionadas com `manifest.json` de integridade.

Uma pasta só é um backup válido depois que o manifesto é gravado (por último e
atomicamente).
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from app.art.paths import write_atomic

MANIFEST_NAME = "manifest.json"
STAGING_PREFIX = ".tmp-"

_BACKUP_ID_RE = re.compile(r"([0-9]{8}T[0-9]{12}Z)(?:-([0-9]{1,4}))?")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_backup_id(value: str) -> bool:
    return _BACKUP_ID_RE.fullmatch(value) is not None


def backup_sort_key(backup_id: str) -> tuple[str, int]:
    """Ordem cronológica de IDs válidos."""
    match = _BACKUP_ID_RE.fullmatch(backup_id)
    return match[1], int(match[2] or 1)


def new_backup_id(parent: Path) -> tuple[str, str]:
    """`(backup_id, created_at)` ainda não usado em `parent`."""
    now = datetime.now(UTC)
    base = now.strftime("%Y%m%dT%H%M%S%fZ")
    candidate, number = base, 1
    # O relógio do Windows pode repetir o valor entre duas chamadas próximas.
    while (parent / candidate).exists() or (parent / f"{STAGING_PREFIX}{candidate}").exists():
        number += 1
        candidate = f"{base}-{number}"
    return candidate, now.isoformat()


def write_manifest(directory: Path, manifest: dict) -> None:
    text = json.dumps(manifest, indent=2, ensure_ascii=False)
    write_atomic(directory / MANIFEST_NAME, text.encode("utf-8"))
