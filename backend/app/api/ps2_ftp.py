"""Rotas do PS2 via FTP. As exceções viram status HTTP em `app.api.errors`."""

from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel

from app.api.deps import get_ps2_service
from app.ps2 import mc_backup, snapshots
from app.ps2.mc_backup import McBackup
from app.ps2.opl_updater import CONFIG_ENCODING, CONFIG_ERRORS, MAX_CONFIG_BYTES, MAX_ELF_BYTES
from app.ps2.paths import validate_ps2_path
from app.services.ps2_ftp_service import Ps2FtpService

router = APIRouter(prefix="/api/ps2/ftp", tags=["ps2-ftp"])


class Ps2StatusResponse(BaseModel):
    configured: bool
    online: bool
    ip: str | None
    port: int
    latency_ms: float | None
    banner: str | None
    error: str | None


class RestoreRequest(BaseModel):
    # `Any`: um `bool` do Pydantic aceitaria "true" e 1.
    confirm: Any = None


class OplConfig(BaseModel):
    content: str
    encoding: Literal["utf-8", "latin-1"] = "utf-8"
    """`latin-1` quando o arquivo tem bytes que não são UTF-8 (preserva-os)."""


def _slot(slot: str) -> str:
    try:
        return mc_backup.normalize_slot(slot)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _summary(backup: McBackup) -> dict[str, object]:
    return {
        name: getattr(backup, name)
        for name in ("backup_id", "slot", "created_at", "ps2_ip", "total_files", "total_bytes")
    }


@router.get("/status", response_model=Ps2StatusResponse)
async def ftp_status(service: Ps2FtpService = Depends(get_ps2_service)) -> Ps2StatusResponse:
    return Ps2StatusResponse(**asdict(await service.get_status()))


@router.get("/list")
async def list_dir(
    path: str, service: Ps2FtpService = Depends(get_ps2_service)
) -> dict[str, object]:
    remote = validate_ps2_path(path)  # recusa o MX4SIO mesmo sem PS2 configurado
    entries = await service.list_dir(remote)
    return {"path": remote, "entries": [asdict(entry) for entry in entries]}


@router.get("/backups")
async def list_backups(
    slot: str | None = None, service: Ps2FtpService = Depends(get_ps2_service)
) -> list[dict[str, object]]:
    slot = None if slot is None else _slot(slot)
    return [_summary(backup) for backup in service.list_memory_card_backups(slot)]


@router.post("/backup/{slot}", status_code=201)
async def backup(
    slot: str, service: Ps2FtpService = Depends(get_ps2_service)
) -> dict[str, object]:
    return _summary(await service.backup_memory_card(_slot(slot)))


@router.post("/restore/{slot}/{backup_id}")
async def restore(
    slot: str,
    backup_id: str,
    body: RestoreRequest | None = None,
    service: Ps2FtpService = Depends(get_ps2_service),
) -> dict[str, object]:
    slot = _slot(slot)
    if not snapshots.is_backup_id(backup_id):
        raise HTTPException(400, "backup_id inválido")
    confirm = body.confirm if body else None
    return _summary(await service.restore_memory_card(slot, backup_id, confirm=confirm))


@router.get("/opl/config", response_model=OplConfig)
async def read_config(service: Ps2FtpService = Depends(get_ps2_service)) -> OplConfig:
    data = (await service.read_opl_config()).encode(CONFIG_ENCODING, CONFIG_ERRORS)
    try:
        return OplConfig(content=data.decode("utf-8"))
    except UnicodeDecodeError:
        return OplConfig(content=data.decode("latin-1"), encoding="latin-1")


@router.put("/opl/config")
async def update_config(
    config: OplConfig, service: Ps2FtpService = Depends(get_ps2_service)
) -> dict[str, object]:
    try:
        data = config.content.encode(config.encoding)
    except UnicodeEncodeError as exc:
        raise HTTPException(400, f"conteúdo não representável em {config.encoding}") from exc
    if not data or len(data) > MAX_CONFIG_BYTES:
        raise HTTPException(400, f"a configuração deve ter de 1 a {MAX_CONFIG_BYTES} bytes")
    return asdict(await service.update_opl_config(data))


@router.post("/opl/elf")
async def update_elf(
    file: UploadFile, service: Ps2FtpService = Depends(get_ps2_service)
) -> dict[str, object]:
    # Um byte além do limite basta para `validate_elf` recusar.
    data = await file.read(MAX_ELF_BYTES + 1)
    return asdict(await service.update_opl_elf(data))
