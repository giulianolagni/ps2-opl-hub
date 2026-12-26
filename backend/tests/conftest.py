"""Fixtures compartilhadas. Tudo é gerado em `tmp_path`."""

import os
from pathlib import Path

import pytest

from app.art.scraper import ArtScraper
from app.config import Settings, get_settings
from app.db.database import Database
from app.services.inbox_processor import InboxProcessor
from tests.fixtures import iso_builder


@pytest.fixture(autouse=True)
def isolated_settings_env(monkeypatch: pytest.MonkeyPatch):
    """Impede que o `.env` e as variáveis `PS2HUB_*` do desenvolvedor afetem os testes."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for key in list(os.environ):
        if key.upper().startswith("PS2HUB_"):
            monkeypatch.delenv(key)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def no_art_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Para testes que passam pelo `ArtService` da aplicação: nenhuma fonte tem a arte."""

    async def fetch(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(ArtScraper, "fetch", fetch)


@pytest.fixture(params=iso_builder.GAME_IDS)
def game_id(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture(params=list(iso_builder.Media))
def media(request: pytest.FixtureRequest) -> iso_builder.Media:
    return request.param


@pytest.fixture
def iso_path(tmp_path: Path, game_id: str, media: iso_builder.Media) -> Path:
    """ISO válida, para cada combinação de Game ID e mídia."""
    return iso_builder.write_iso(tmp_path / "game.iso", game_id, media=media)


@pytest.fixture(params=(1, 2), ids=("mode1", "mode2"))
def bin_mode(request: pytest.FixtureRequest) -> int:
    return request.param


@pytest.fixture
def bin_cue(tmp_path: Path, bin_mode: int) -> tuple[Path, Path]:
    return iso_builder.write_bin_cue(tmp_path, mode=bin_mode)


@pytest.fixture
def truncated_iso(tmp_path: Path) -> Path:
    return iso_builder.write_truncated_iso(tmp_path / "truncated.iso")


@pytest.fixture
def iso_without_cnf(tmp_path: Path) -> Path:
    return iso_builder.write_iso_without_cnf(tmp_path / "no_cnf.iso")


@pytest.fixture
def iso_with_malformed_cnf(tmp_path: Path) -> Path:
    return iso_builder.write_iso_with_malformed_cnf(tmp_path / "bad_cnf.iso")


@pytest.fixture
def random_file(tmp_path: Path) -> Path:
    return iso_builder.write_random_file(tmp_path / "random.iso")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Configuração com todos os diretórios dentro de `tmp_path`."""
    return Settings(
        inbox_dir=tmp_path / "inbox",
        smb_dir=tmp_path / "PS2SMB",
        backups_dir=tmp_path / "backups",
        database_path=tmp_path / "db" / "ps2hub.db",
        art_cache_dir=tmp_path / "cache" / "art",
        metadata_cache_dir=tmp_path / "cache" / "metadata",
        runtime_settings_path=tmp_path / "runtime_settings.json",
    )


@pytest.fixture
async def processor(settings: Settings) -> InboxProcessor:
    instance = InboxProcessor(settings, Database(settings.database_path))
    await instance.prepare()
    return instance
