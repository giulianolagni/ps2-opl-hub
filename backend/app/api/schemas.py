"""Modelos de resposta compartilhados entre as rotas."""

from dataclasses import asdict

from pydantic import BaseModel

from app.api.deps import art_slots
from app.config import Settings
from app.db.models import Game


class GameOut(BaseModel):
    id: int
    game_id: str
    title: str
    relative_path: str
    media: str
    format: str
    size_bytes: int
    file_size_bytes: int
    vmode: str
    version: str | None
    has_cover: bool
    art_pending: bool
    job_id: int | None
    created_at: str | None
    updated_at: str | None
    art_slots: list[str]
    cover_url: str | None


def game_out(settings: Settings, game: Game) -> GameOut:
    slots = art_slots(settings, game)
    cover = f"/api/art/{game.game_id}/COV" if "COV" in slots else None
    return GameOut(**asdict(game), art_slots=slots, cover_url=cover)
