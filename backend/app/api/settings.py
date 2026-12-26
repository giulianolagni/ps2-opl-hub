"""Configurações visíveis e editáveis pela interface. Segredos nunca saem daqui."""

import socket
from typing import get_args

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from app.api.deps import get_app_settings, get_ps2_service
from app.config import Settings
from app.services import runtime_settings
from app.services.ps2_ftp_service import Ps2FtpService

router = APIRouter(prefix="/api/settings", tags=["settings"])

# Derivado dos tipos: um segredo novo em `Settings` já nasce fora da resposta.
SECRET_FIELDS = frozenset(
    name
    for name, info in Settings.model_fields.items()
    if SecretStr in (info.annotation, *get_args(info.annotation))
)


class SettingsPatch(BaseModel):
    """Só o que for enviado muda; `null` limpa campos opcionais."""

    model_config = ConfigDict(extra="forbid")

    ps2_ip: str | None = None
    ps2_ftp_port: int | None = None
    naming_format: str | None = None
    zso_auto_compress: bool | None = None
    smb_share_name: str | None = None
    smb_port: int | None = None
    smb_username: str | None = None
    smb_advertise_host: str | None = None
    mx4sio_mount_dir: str | None = None


def local_ip(peer: str | None) -> str:
    """IP da interface que alcança `peer`. Um `connect` UDP não envia pacotes."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((peer or "192.0.2.1", 9))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def public_settings(settings: Settings) -> dict[str, object]:
    ps2_ip = str(settings.ps2_ip) if settings.ps2_ip is not None else None
    return {
        **settings.model_dump(mode="json", exclude=set(SECRET_FIELDS)),
        "smb_password_configured": settings.smb_password is not None,
        "ps2_ftp_password_configured": settings.ps2_ftp_password is not None,
        "steamgriddb_configured": settings.steamgriddb_api_key is not None,
        "igdb_configured": bool(settings.igdb_client_id and settings.igdb_client_secret),
        "opl_network_card": {
            "server_ip": settings.smb_advertise_host or local_ip(ps2_ip),
            "smb_port": settings.smb_port,
            "share_name": settings.smb_share_name,
            "username": settings.smb_username,
            "password_configured": settings.smb_password is not None,
            "ps2_ip": ps2_ip,
            "ps2_ftp_port": settings.ps2_ftp_port,
        },
    }


@router.get("")
async def read_settings(settings: Settings = Depends(get_app_settings)) -> dict[str, object]:
    return public_settings(settings)


@router.patch("")
async def update_settings(
    patch: SettingsPatch,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    ps2: Ps2FtpService = Depends(get_ps2_service),
) -> dict[str, object]:
    changes = {
        key: None if value == "" else value
        for key, value in patch.model_dump(exclude_unset=True).items()
    }
    try:
        updated = runtime_settings.with_changes(settings, changes)
    except ValidationError as exc:
        errors = [f"{error['loc'][0]}: {error['msg']}" for error in exc.errors()]
        raise HTTPException(422, "; ".join(errors)) from exc

    # Sem `await` daqui até o fim: nada muda entre a conferência e a aplicação.
    ps2.check_reconfigure(updated)
    try:
        runtime_settings.save(updated, changes)
    except OSError as exc:
        raise HTTPException(507, f"não foi possível salvar: {exc.strerror}") from exc
    ps2.reconfigure(updated)
    state = request.app.state
    state.settings = updated
    for name in ("inbox_processor", "mx4sio_service"):
        getattr(state, name).settings = updated
    return public_settings(updated)
