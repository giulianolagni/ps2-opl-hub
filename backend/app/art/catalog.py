"""Catálogo local de metadados por Game ID.

A base embarcada (`catalog_data.json`) pode ser enriquecida ou sobreposta, campo a
campo, por arquivos `*.json` em `metadata_cache_dir`, lidos em ordem alfabética.
Formato: `{"games": [{"game_id": "SLUS_203.12", "title": "..."}]}` (ou só a lista).
"""

import json
import logging
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from app.art.paths import validate_game_id
from app.core import iso_reader

logger = logging.getLogger(__name__)

BUNDLED_CATALOG = Path(__file__).with_name("catalog_data.json")
_MAX_INDEX_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class GameMetadata:
    game_id: str
    title: str
    region: str | None = None
    genre: str | None = None
    developer: str | None = None
    release: str | None = None
    players: int | None = None
    vmode: str | None = None
    description: str | None = None


_FIELDS = tuple(field.name for field in fields(GameMetadata) if field.name != "game_id")


def _clean_entry(raw: dict[str, Any]) -> dict[str, Any]:
    """Só os campos conhecidos e com o tipo esperado."""
    entry: dict[str, Any] = {}
    for name in _FIELDS:
        value = raw.get(name)
        if name == "players":
            if type(value) is int and value > 0:
                entry[name] = value
        elif isinstance(value, str) and value.strip():
            entry[name] = value.strip()
    return entry


def _load(path: Path) -> dict[str, dict[str, Any]]:
    if path.stat().st_size > _MAX_INDEX_BYTES:
        raise ValueError("índice grande demais")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    games = data.get("games") if isinstance(data, dict) else data
    if not isinstance(games, list):
        raise ValueError("esperada uma lista de jogos")

    entries: dict[str, dict[str, Any]] = {}
    for raw in games:
        try:
            game_id = validate_game_id(raw["game_id"])
        except (KeyError, TypeError, ValueError):
            logger.warning("entrada sem Game ID válido ignorada em %s", path.name)
            continue
        entries[game_id] = _clean_entry(raw)
    return entries


class GameCatalog:
    def __init__(self, overlay_dir: Path | None = None) -> None:
        self.overlay_dir = overlay_dir
        self._entries: dict[str, dict[str, Any]] | None = None

    def _all(self) -> dict[str, dict[str, Any]]:
        if self._entries is None:
            entries = _load(BUNDLED_CATALOG)
            overlays: list[Path] = []
            if self.overlay_dir is not None and self.overlay_dir.is_dir():
                overlays = sorted(self.overlay_dir.glob("*.json"))
            for path in overlays:
                try:
                    extra = _load(path)
                except (OSError, ValueError, RecursionError) as exc:
                    logger.warning("índice de metadados ignorado %s: %s", path.name, exc)
                    continue
                for game_id, values in extra.items():
                    entries[game_id] = {**entries.get(game_id, {}), **values}
            self._entries = entries
        return self._entries

    def lookup(self, game_id: str) -> GameMetadata | None:
        entry = self._all().get(game_id)
        if entry is None or "title" not in entry:
            return None
        return GameMetadata(game_id=game_id, **entry)

    def resolve(self, game_id: str, filename_title: str) -> GameMetadata:
        """Metadados do catálogo ou, sem eles, o título derivado do nome do arquivo."""
        found = self.lookup(game_id)
        if found is not None:
            return found
        title = iso_reader.sanitize_title(iso_reader.title_from_filename(filename_title))
        return GameMetadata(**{**self._all().get(game_id, {}), "game_id": game_id,
                               "title": title or game_id})
