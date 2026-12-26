"""Orquestra metadados, artes e CFG dos jogos da biblioteca."""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import httpx

from app.art.catalog import GameCatalog, GameMetadata
from app.art.cfg import write_game_cfg
from app.art.image_processor import ArtSlot, list_game_art, save_art, write_rendered
from app.art.paths import validate_game_id
from app.art.scraper import ArtQuery, ArtScraper, ScrapeSession
from app.config import Settings
from app.db.database import Database
from app.db.models import Game

logger = logging.getLogger(__name__)


class ArtService:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        client: httpx.AsyncClient | None = None,
        catalog: GameCatalog | None = None,
    ) -> None:
        self.database = database
        self.smb_dir = settings.smb_dir.resolve()
        self.catalog = catalog or GameCatalog(settings.metadata_cache_dir)
        self.scraper = ArtScraper(settings, client)

    def _metadata(self, game: Game) -> GameMetadata:
        return self.catalog.resolve(game.game_id, game.title)

    async def enrich_game(self, game: Game, *, keep_title: bool = False) -> Game:
        """Grava o CFG, baixa as artes que faltam e atualiza o catálogo SQLite."""
        metadata = await asyncio.to_thread(self._metadata, game)
        if keep_title:  # o título pode ter sido editado pelo usuário
            metadata = replace(metadata, title=game.title)
        # O CFG vem antes da rede: um ZSO não pode ficar sem `$Compatibility`.
        await self.regenerate_cfg(game)
        if game.id is not None and metadata.title != game.title:
            await self.database.update_game(game.id, title=metadata.title)
        game = replace(game, title=metadata.title)

        query = ArtQuery(game.game_id, metadata.title, metadata.region)
        session = ScrapeSession()
        existing = list_game_art(self.smb_dir, game.game_id)
        for slot in ArtSlot:
            if slot in existing:  # não sobrescreve um envio manual
                continue
            data = await self.scraper.fetch(query, slot, session)
            if data is None:
                continue
            try:
                await asyncio.to_thread(
                    write_rendered, self.smb_dir, game.game_id, slot, data, overwrite=False
                )
            except OSError as exc:
                logger.warning("não foi possível gravar a arte %s: %s", slot.value, exc)

        has_cover = ArtSlot.COV in list_game_art(self.smb_dir, game.game_id)
        await self.database.set_art_status(
            game.game_id, has_cover=has_cover, art_pending=not has_cover
        )
        return replace(game, has_cover=has_cover, art_pending=not has_cover)

    async def upload_manual_art(self, game_id: str, slot: ArtSlot, image_bytes: bytes) -> Path:
        """Salva uma imagem enviada pelo usuário no slot (substitui a existente)."""
        validate_game_id(game_id)
        path = await asyncio.to_thread(
            save_art, self.smb_dir, game_id, ArtSlot(slot), image_bytes
        )
        if slot == ArtSlot.COV:
            await self.database.set_art_status(game_id, has_cover=True, art_pending=False)
        return path

    async def regenerate_cfg(
        self, game: Game, overrides: Mapping[str, object] | None = None
    ) -> Path:
        metadata = await asyncio.to_thread(self._metadata, game)
        return await asyncio.to_thread(
            write_game_cfg, self.smb_dir, game, metadata, overrides
        )
