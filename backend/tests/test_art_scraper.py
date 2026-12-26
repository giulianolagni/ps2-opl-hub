"""Cascata de artes e `ArtService`, sem rede: tudo passa por `httpx.MockTransport`."""

import io
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr

from app.art import scraper as scraper_module
from app.art.image_processor import ArtSlot, ImageError, list_game_art
from app.art.scraper import ArtQuery, ArtScraper
from app.config import Settings
from app.db.database import Database
from app.db.models import Game, JobStatus
from app.services.art_service import ArtService
from app.services.inbox_processor import InboxProcessor
from tests.fixtures import iso_builder
from tests.fixtures.images import image_bytes

QUERY = ArtQuery("SLUS_203.12", "Final Fantasy X", "NTSC-U")
PNG = image_bytes(400, 600)
SECRETS = ("chave-sgdb-secreta", "segredo-igdb", "token-twitch")

Handler = Callable[[httpx.Request], httpx.Response | None]


class Web:
    """Internet falsa: o que o `handler` não responder é 404."""

    def __init__(self, handler: Handler | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.handler = handler
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._respond))

    def _respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.handler(request) if self.handler else None
        return response if response is not None else httpx.Response(404)

    @property
    def hosts(self) -> list[str]:
        return [request.url.host for request in self.requests]


def png(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=PNG)


def is_cover(data: bytes | None) -> bool:
    return data is not None and Image.open(io.BytesIO(data)).size == (140, 200)


def with_keys(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "steamgriddb_api_key": SecretStr("chave-sgdb-secreta"),
            "igdb_client_id": "cliente",
            "igdb_client_secret": SecretStr("segredo-igdb"),
        }
    )


async def test_cache_hit_needs_no_network(settings: Settings):
    cached = settings.art_cache_dir / QUERY.game_id / f"{QUERY.game_id}_COV.jpg"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(image_bytes(fmt="JPEG"))
    web = Web()

    data = await ArtScraper(settings, web.client).fetch(QUERY, ArtSlot.COV)

    assert is_cover(data) and web.requests == []


async def test_download_is_cached(settings: Settings):
    web = Web(png)
    scraper = ArtScraper(settings, web.client)

    assert is_cover(await scraper.fetch(QUERY, ArtSlot.COV))
    assert is_cover(await scraper.fetch(QUERY, ArtSlot.COV))

    assert [str(request.url) for request in web.requests] == [
        f"{scraper_module.OPL_ART_URL}/SLUS_203.12/SLUS_203.12_COV.png"
    ]


async def test_falls_back_to_ps2_covers_by_serial(settings: Settings):
    web = Web(lambda r: png(r) if "ps2-covers" in r.url.path else None)

    assert is_cover(await ArtScraper(settings, web.client).fetch(QUERY, ArtSlot.COV))
    assert web.requests[-1].url.path.endswith("/SLUS-20312.jpg")


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500),
        httpx.Response(200, content=b"<html>erro</html>"),
        httpx.Response(302, headers={"Location": "http://inseguro.test/x.png"}),
    ],
    ids=["http500", "nao-imagem", "redirect-http"],
)
async def test_failing_sources_fall_back_to_libretro(
    settings: Settings, failure: httpx.Response
):
    def handler(request: httpx.Request) -> httpx.Response:
        if "libretro" in request.url.path or request.url.host == "inseguro.test":
            return png(request)
        return httpx.Response(
            failure.status_code, headers=failure.headers, content=failure.content
        )

    web = Web(handler)

    assert is_cover(await ArtScraper(settings, web.client).fetch(QUERY, ArtSlot.COV))
    assert web.requests[-1].url.path.endswith("Named_Boxarts/Final Fantasy X (USA).png")


@pytest.mark.parametrize(
    ("down", "winner"),
    [(("Luden02",), "ps2-covers"), (("Luden02", "xlenore"), "libretro")],
)
async def test_timeout_in_one_source_does_not_abort_the_next(
    settings: Settings, down: tuple[str, ...], winner: str
):
    def handler(request: httpx.Request) -> httpx.Response:
        if any(name in request.url.path for name in down):
            raise httpx.ReadTimeout("lento", request=request)
        return png(request) if winner in request.url.path else httpx.Response(404)

    web = Web(handler)

    assert is_cover(await ArtScraper(settings, web.client).fetch(QUERY, ArtSlot.COV))
    assert winner in web.requests[-1].url.path


async def test_unreachable_source_is_not_retried_in_the_same_session(settings: Settings):
    def handler(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "raw.githubusercontent.com":
            raise httpx.ConnectError("sem rede", request=request)
        return steamgriddb(request)

    web = Web(handler)
    scraper = ArtScraper(with_keys(settings), web.client)
    session = scraper_module.ScrapeSession()

    assert is_cover(await scraper.fetch(QUERY, ArtSlot.COV, session))
    assert web.hosts.count("raw.githubusercontent.com") == 3  # uma vez por fonte
    assert await scraper.fetch(QUERY, ArtSlot.COV2, session) is not None
    assert web.hosts.count("raw.githubusercontent.com") == 3


def steamgriddb(request: httpx.Request) -> httpx.Response | None:
    path = request.url.path
    if "search/autocomplete" in path:
        return httpx.Response(200, json={"success": True, "data": [{"id": 7}]})
    if path.endswith("/grids/game/7"):
        return httpx.Response(200, json={"data": [{"url": "https://cdn2.steamgriddb.com/g.png"}]})
    if request.url.host == "cdn2.steamgriddb.com":
        return png(request)
    return None


async def test_steamgriddb_fallback_with_key(settings: Settings):
    web = Web(steamgriddb)

    assert is_cover(await ArtScraper(with_keys(settings), web.client).fetch(QUERY, ArtSlot.COV))

    api = [r for r in web.requests if r.url.host == "www.steamgriddb.com"]
    assert all(r.headers["Authorization"] == "Bearer chave-sgdb-secreta" for r in api)
    assert "Authorization" not in web.requests[-1].headers  # nada de chave no CDN


async def test_optional_apis_are_skipped_without_credentials(settings: Settings):
    web = Web()

    assert await ArtScraper(settings, web.client).fetch(QUERY, ArtSlot.COV) is None
    assert set(web.hosts) == {"raw.githubusercontent.com"}


async def test_rejects_unexpected_image_host(settings: Settings):
    def handler(request: httpx.Request) -> httpx.Response | None:
        if "/grids/" in request.url.path:
            return httpx.Response(200, json={"data": [{"url": "https://evil.test/g.png"}]})
        return steamgriddb(request)

    web = Web(handler)
    settings = with_keys(settings).model_copy(update={"igdb_client_id": None})

    assert await ArtScraper(settings, web.client).fetch(QUERY, ArtSlot.COV) is None
    assert "evil.test" not in web.hosts


def igdb(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host
    if host == "id.twitch.tv":
        return httpx.Response(200, json={"access_token": "token-twitch", "expires_in": 3600})
    if host == "api.igdb.com":
        return httpx.Response(200, json=[{"cover": {"image_id": "co1abc"}}])
    if host == "images.igdb.com":
        return png(request)
    return None


async def test_igdb_fallback_with_twitch_token(settings: Settings, caplog):
    caplog.set_level(logging.DEBUG, logger="httpx")
    caplog.set_level(logging.DEBUG, logger="app")

    def handler(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "www.steamgriddb.com":
            return httpx.Response(401)
        return igdb(request)

    web = Web(handler)
    scraper = ArtScraper(with_keys(settings), web.client)

    assert is_cover(await scraper.fetch(QUERY, ArtSlot.COV))
    assert is_cover(await scraper.fetch(QUERY, ArtSlot.COV2)) is False  # 242x344

    token = [r for r in web.requests if r.url.host == "id.twitch.tv"]
    assert len(token) == 1  # reaproveitado entre os slots
    assert token[0].url.query == b"" and b"segredo-igdb" in token[0].content
    query = next(r for r in web.requests if r.url.host == "api.igdb.com")
    assert query.headers["Authorization"] == "Bearer token-twitch"
    assert query.headers["Client-ID"] == "cliente"
    assert b'search "Final Fantasy X"; fields cover.image_id;' in query.content
    assert all(secret not in caplog.text for secret in SECRETS)


# --- ArtService ---


async def service_with_game(settings: Settings, web: Web, file_format: str = "iso"):
    database = Database(settings.database_path)
    await database.initialize()
    [row_id] = await database.add_games(
        [
            Game(
                game_id="SLUS_203.12",
                title="Meu Jogo",
                relative_path=f"DVD/Meu Jogo.{file_format}",
                media="DVD",
                format=file_format,
                size_bytes=1,
                file_size_bytes=1,
                vmode="NTSC",
            )
        ]
    )
    service = ArtService(settings, database, client=web.client)
    return service, database, await database.get_game(row_id)


async def test_all_sources_failing_leaves_art_pending(settings: Settings):
    web = Web(lambda r: httpx.Response(500))
    service, database, game = await service_with_game(with_keys(settings), web, "zso")

    result = await service.enrich_game(game)

    assert result.art_pending and not result.has_cover
    stored = await database.get_game(game.id)
    assert (stored.art_pending, stored.has_cover, stored.title) == (True, False, "Final Fantasy X")
    cfg = (settings.smb_dir / "CFG" / "SLUS_203.12.cfg").read_text(encoding="utf-8")
    assert "$Compatibility=1" in cfg


async def test_enrich_saves_every_slot(settings: Settings):
    service, database, game = await service_with_game(settings, Web(png))

    result = await service.enrich_game(game)

    assert set(list_game_art(settings.smb_dir, game.game_id)) == set(ArtSlot)
    assert result.has_cover and not result.art_pending
    assert (await database.get_game(game.id)).has_cover


async def test_manual_upload_clears_pending_and_survives_enrich(settings: Settings):
    service, database, game = await service_with_game(settings, Web(png))

    path = await service.upload_manual_art(
        game.game_id, ArtSlot.COV, image_bytes(color="blue", fmt="JPEG")
    )

    [stored] = await database.get_games_by_game_id(game.game_id)
    assert stored.has_cover and not stored.art_pending
    before = path.read_bytes()
    await service.enrich_game(stored)
    assert path.read_bytes() == before


async def test_manual_upload_of_other_slot_or_bad_data_keeps_pending(settings: Settings):
    service, database, game = await service_with_game(settings, Web())

    await service.upload_manual_art(game.game_id, ArtSlot.ICO, image_bytes())
    with pytest.raises(ImageError):
        await service.upload_manual_art(game.game_id, ArtSlot.COV, b"lixo")
    with pytest.raises(ValueError):
        await service.upload_manual_art("../x", ArtSlot.COV, image_bytes())

    assert (await database.get_game(game.id)).art_pending


async def test_database_filters(settings: Settings):
    _, database, game = await service_with_game(settings, Web(), "zso")

    assert await database.list_games(media="DVD", file_format="zso", art_pending=True) == [game]
    assert await database.list_games(search="meu") == [game]
    assert await database.list_games(search="SLUS_203") == [game]
    assert await database.list_games(search="%") == []
    assert await database.list_games(media="CD") == []
    assert await database.list_games(art_pending=False) == []
    assert await database.get_game(999) is None


# --- Integração com a inbox ---


async def inbox_processor(settings: Settings, service_factory) -> InboxProcessor:
    database = Database(settings.database_path)
    processor = InboxProcessor(settings, database, art_service=service_factory(database))
    await processor.prepare()
    return processor


async def test_inbox_processor_enriches_installed_game(settings: Settings):
    settings = settings.model_copy(update={"zso_auto_compress": True})
    web = Web(png)
    processor = await inbox_processor(
        settings, lambda db: ArtService(settings, db, client=web.client)
    )
    path = iso_builder.write_iso(settings.inbox_dir / "Meu Jogo.iso")

    result = await processor.process(path)

    [game] = result.games
    assert result.status is JobStatus.DONE
    assert (game.title, game.has_cover, game.art_pending) == ("Final Fantasy X", True, False)
    stored = await processor.database.get_game(game.id)
    assert (stored.title, stored.has_cover, stored.art_pending) == ("Final Fantasy X", True, False)
    assert (settings.smb_dir / "ART" / "SLUS_203.12_COV.jpg").is_file()
    cfg = (settings.smb_dir / "CFG" / "SLUS_203.12.cfg").read_text(encoding="utf-8")
    assert "$Compatibility=1" in cfg


async def test_art_failure_does_not_undo_the_install(settings: Settings):
    class Broken(ArtService):
        async def enrich_game(self, game: Game) -> Game:
            raise RuntimeError("boom")

    processor = await inbox_processor(settings, lambda db: Broken(settings, db))
    path = iso_builder.write_iso(settings.inbox_dir / "Meu Jogo.iso")

    result = await processor.process(path)

    assert result.status is JobStatus.DONE
    assert (settings.smb_dir / "DVD" / "Meu Jogo.iso").is_file()
    assert not (settings.inbox_dir / "erro").exists()
    [job] = await processor.database.list_jobs()
    assert job.status is JobStatus.DONE
