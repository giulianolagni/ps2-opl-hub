"""Rotas da biblioteca de jogos."""

import asyncio
import logging
from dataclasses import replace
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_app_settings, get_art_service, get_database
from app.api.schemas import GameOut, game_out
from app.art.cfg import cfg_path, read_cfg, validate_cfg_key
from app.config import Settings
from app.db.database import Database
from app.db.models import Game
from app.services.art_service import ArtService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/games", tags=["games"])

MAX_TITLE_LENGTH = 255


class CfgOut(BaseModel):
    values: dict[str, str]
    text: str


class GameDetail(GameOut):
    cfg: CfgOut | None


class GamePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    cfg: dict[str, str | int | None] | None = None
    """Overrides do `.cfg`; `null` remove a chave."""


def _printable_utf8(text: str) -> str:
    """Bytes não UTF-8 do arquivo viram `U+FFFD` (surrogates quebrariam o JSON)."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _read_cfg(settings: Settings, game: Game) -> CfgOut | None:
    try:
        path = cfg_path(settings.smb_dir, game.game_id)
        if not path.is_file():
            return None
        cfg = read_cfg(path)
    except (OSError, ValueError) as exc:
        logger.warning("CFG de %s ilegível: %s", game.game_id, exc)
        return None
    return CfgOut(
        values={
            _printable_utf8(key): _printable_utf8(value) for key, value in cfg.as_dict().items()
        },
        text=_printable_utf8(cfg.serialize()),
    )


async def require_game(game_pk: int, database: Database = Depends(get_database)) -> Game:
    # IDs fora do INTEGER do SQLite causariam OverflowError.
    game = await database.get_game(game_pk) if 0 < game_pk < 2**63 else None
    if game is None:
        raise HTTPException(404, "jogo não encontrado")
    return game


@router.get("", response_model=list[GameOut])
async def list_games(
    media: Literal["CD", "DVD"] | None = None,
    file_format: Literal["iso", "zso"] | None = Query(None, alias="format"),
    art_pending: bool | None = None,
    q: str | None = Query(None, max_length=200),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_app_settings),
) -> list[GameOut]:
    games = await database.list_games(
        media=media, file_format=file_format, art_pending=art_pending, search=q
    )
    return await asyncio.to_thread(lambda: [game_out(settings, game) for game in games])


def _detail(settings: Settings, game: Game) -> GameDetail:
    return GameDetail(**game_out(settings, game).model_dump(), cfg=_read_cfg(settings, game))


@router.get("/{game_pk}", response_model=GameDetail)
async def get_game(
    game: Game = Depends(require_game), settings: Settings = Depends(get_app_settings)
) -> GameDetail:
    return await asyncio.to_thread(_detail, settings, game)


def _check_text(value: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise HTTPException(400, "texto com caracteres inválidos") from exc


@router.patch("/{game_pk}", response_model=GameDetail)
async def patch_game(
    patch: GamePatch,
    game: Game = Depends(require_game),
    database: Database = Depends(get_database),
    art_service: ArtService = Depends(get_art_service),
    settings: Settings = Depends(get_app_settings),
) -> GameDetail:
    # Tudo é validado antes de alterar o banco.
    overrides: dict[str, object] = dict(patch.cfg or {})
    for key, value in overrides.items():
        _check_text(key)
        _check_text(str(value))
        try:
            validate_cfg_key(key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    title = patch.title if patch.title is not None else overrides.get("Title")
    if title is not None:
        title = str(title).strip()
        _check_text(title)
        if not title or not title.isprintable() or len(title) > MAX_TITLE_LENGTH:
            raise HTTPException(400, "título inválido")
        overrides["Title"] = title

    updated = replace(game, title=title) if title is not None else game
    # O CFG é por Game ID: se alguma imagem dele é ZSO, o bit de compatibilidade fica.
    siblings = await database.get_games_by_game_id(game.game_id)
    if any(sibling.format == "zso" for sibling in siblings):
        updated_for_cfg = replace(updated, format="zso")
    else:
        updated_for_cfg = updated
    try:
        await art_service.regenerate_cfg(updated_for_cfg, overrides)
    except ValueError as exc:
        raise HTTPException(409, f"não foi possível gravar o CFG: {exc}") from exc
    if title is not None:
        await database.update_game(game.id, title=title)
        updated = await database.get_game(game.id)
    return await asyncio.to_thread(_detail, settings, updated)


def _image_file(settings: Settings, game: Game) -> Path:
    """Imagem do jogo, que precisa estar em `CD/` ou `DVD/` dentro da biblioteca."""
    root = settings.smb_dir.resolve()
    target = (root / game.relative_path).resolve()
    if target.parent not in (root / "CD", root / "DVD"):
        raise HTTPException(409, "caminho do jogo fora da biblioteca; arquivo não removido")
    return target


@router.delete("/{game_pk}", status_code=204)
async def delete_game(
    delete_file: bool = False,
    game: Game = Depends(require_game),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Artes e CFG ficam: outra imagem pode ter o mesmo Game ID."""
    if delete_file:
        # Antes do registro: se o arquivo estiver preso, nada fica órfão.
        try:
            _image_file(settings, game).unlink(missing_ok=True)
        except OSError as exc:
            raise HTTPException(409, f"não foi possível remover o arquivo: {exc.strerror}") from exc
    await database.delete_game(game.id)
    return Response(status_code=204)


@router.post("/{game_pk}/refresh-art", response_model=GameOut)
async def refresh_art(
    game: Game = Depends(require_game),
    art_service: ArtService = Depends(get_art_service),
    settings: Settings = Depends(get_app_settings),
) -> GameOut:
    try:
        game = await art_service.enrich_game(game, keep_title=True)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, f"não foi possível atualizar as artes: {exc}") from exc
    return await asyncio.to_thread(game_out, settings, game)
