"""Rotas das artes do OPL."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.api.deps import get_app_settings, get_art_service, get_database
from app.api.schemas import GameOut, game_out
from app.art.image_processor import MAX_IMAGE_BYTES, ArtSlot, ImageError, art_path
from app.art.paths import validate_game_id
from app.config import Settings
from app.db.database import Database
from app.services.art_service import ArtService

router = APIRouter(prefix="/api/art", tags=["art"])

_MEDIA_TYPES = {".jpg": "image/jpeg", ".png": "image/png"}


def _validate(game_id: str, slot: str) -> ArtSlot:
    try:
        validate_game_id(game_id)
        return ArtSlot(slot)
    except ValueError as exc:
        raise HTTPException(400, "Game ID ou slot inválido") from exc


@router.get("/pending", response_model=list[GameOut])
async def pending_art(
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_app_settings),
) -> list[GameOut]:
    games = await database.list_games(art_pending=True)
    return await asyncio.to_thread(lambda: [game_out(settings, game) for game in games])


@router.get("/{game_id}/{slot}", response_class=FileResponse)
async def get_art(
    game_id: str, slot: str, settings: Settings = Depends(get_app_settings)
) -> FileResponse:
    path = art_path(settings.smb_dir, game_id, _validate(game_id, slot))
    if not path.is_file():
        raise HTTPException(404, "arte não encontrada")
    return FileResponse(
        path, media_type=_MEDIA_TYPES[path.suffix], headers={"Cache-Control": "no-cache"}
    )


@router.post("/{game_id}/{slot}", status_code=201)
async def upload_art(
    game_id: str,
    slot: str,
    file: UploadFile,
    database: Database = Depends(get_database),
    art_service: ArtService = Depends(get_art_service),
) -> dict[str, str]:
    art_slot = _validate(game_id, slot)
    if not await database.get_games_by_game_id(game_id):
        raise HTTPException(404, "nenhum jogo com esse Game ID")
    data = await file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "imagem grande demais")
    try:
        await art_service.upload_manual_art(game_id, art_slot, data)
    except ImageError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"game_id": game_id, "slot": art_slot.value, "url": f"/api/art/{game_id}/{slot}"}
