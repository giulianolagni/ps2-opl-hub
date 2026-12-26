"""Validação de Game ID, destinos seguros dentro da biblioteca e escrita atômica."""

import os
import re
import uuid
from pathlib import Path

_GAME_ID_RE = re.compile(r"[A-Z]{4}_[0-9]{3}\.[0-9]{2}")


def validate_game_id(game_id: str) -> str:
    # `fullmatch`: com `$`, um "\n" no final passaria.
    if not _GAME_ID_RE.fullmatch(game_id):
        raise ValueError(f"Game ID inválido: {game_id[:40]!r}")
    return game_id


def library_target(smb_dir: Path, folder: str, filename: str) -> Path:
    """Caminho resolvido de `smb_dir/folder/filename`, que não pode escapar da pasta."""
    root = smb_dir.resolve()
    base = (root / folder).resolve()
    target = (base / filename).resolve()
    if not base.is_relative_to(root) or target.parent != base:
        raise ValueError(f"destino fora de {folder}/: {filename!r}")
    return target


def write_atomic(path: Path, data: bytes) -> None:
    """Grava por um temporário na mesma pasta, para o OPL nunca ver meio arquivo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{uuid.uuid4().hex}.part")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
