"""Rotas do cartão SD do MX4SIO (montado no computador, não no console)."""

from dataclasses import asdict

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import get_mx4sio_service
from app.services.mx4sio_sync import Mx4sioSyncService

router = APIRouter(prefix="/api/mx4sio", tags=["mx4sio"])


class SyncRequest(BaseModel):
    game_ids: list[int] = Field(min_length=1, max_length=10_000)
    """IDs dos registros no catálogo (o campo `id` de `/api/games`)."""
    mount_path: str | None = None


@router.get("/status")
async def status(
    mount_path: str | None = None,
    service: Mx4sioSyncService = Depends(get_mx4sio_service),
) -> dict[str, object]:
    return asdict(await service.get_status(mount_path))


@router.post("/sync")
async def sync(
    body: SyncRequest, service: Mx4sioSyncService = Depends(get_mx4sio_service)
) -> dict[str, object]:
    game_ids = [pk for pk in body.game_ids if 0 < pk < 2**63]
    if len(game_ids) != len(body.game_ids):
        game_ids = [0]  # fora do intervalo do SQLite: vira "jogo não encontrado"
    return asdict(await service.sync(game_ids, body.mount_path))


@router.get("/vmc-backups")
async def vmc_backups(
    service: Mx4sioSyncService = Depends(get_mx4sio_service),
) -> list[dict[str, object]]:
    return [asdict(backup) for backup in service.list_vmc_backups()]
