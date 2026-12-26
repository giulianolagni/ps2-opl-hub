"""Ajustes operacionais feitos pela interface, persistidos em um JSON local.

Só os campos de `RUNTIME_FIELDS` são lidos ou gravados: segredos e diretórios de
dados continuam vindo exclusivamente do ambiente/`.env`.
"""

import json
import logging
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from app.art.paths import write_atomic
from app.config import Settings

logger = logging.getLogger(__name__)

RUNTIME_FIELDS = (
    "ps2_ip",
    "ps2_ftp_port",
    "naming_format",
    "zso_auto_compress",
    "smb_share_name",
    "smb_port",
    "smb_username",
    "smb_advertise_host",
    "mx4sio_mount_dir",
)


def with_changes(settings: Settings, changes: Mapping[str, Any]) -> Settings:
    """Nova instância **validada** (`model_copy` não valida)."""
    return Settings(_env_file=None, **{**settings.model_dump(), **changes})


def _read(settings: Settings) -> dict[str, Any]:
    path = settings.runtime_settings_path
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("esperado um objeto JSON")
    except (OSError, ValueError, RecursionError) as exc:
        logger.warning("%s ignorado: %s", path.name, type(exc).__name__)
        return {}
    return {key: value for key, value in data.items() if key in RUNTIME_FIELDS}


def load(settings: Settings) -> Settings:
    """`settings` com os ajustes persistidos; um valor inválido é ignorado."""
    for key, value in _read(settings).items():
        try:
            settings = with_changes(settings, {key: value})
        except ValidationError:
            logger.warning("ajuste inválido ignorado: %s", key)
    return settings


def save(updated: Settings, changed: Mapping[str, Any]) -> None:
    """Acrescenta ao arquivo os valores (já validados) dos campos alterados."""
    values = updated.model_dump(mode="json", include=set(changed))
    data = {**_read(updated), **values}
    text = json.dumps(data, indent=2, ensure_ascii=False)
    write_atomic(updated.runtime_settings_path, text.encode("utf-8"))
