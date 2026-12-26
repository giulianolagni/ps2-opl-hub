"""Busca artes em cascata: cache local, fontes abertas e APIs opcionais.

Toda imagem é validada e convertida antes de ser aceita; o que não passa conta
como falha da fonte. Os logs citam só a fonte e o tipo do erro: URLs, cabeçalhos
e respostas de chamadas autenticadas não são registrados. Segredos vão apenas em
cabeçalhos ou no corpo (o httpx registra URLs no nível INFO).
"""

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.art.image_processor import MAX_IMAGE_BYTES, ArtSlot, ImageError, art_filename, render
from app.art.paths import write_atomic
from app.config import Settings

logger = logging.getLogger(__name__)

OPL_ART_URL = "https://raw.githubusercontent.com/Luden02/psx-ps2-opl-art-database/main/PS2"
PS2_COVERS_URL = "https://raw.githubusercontent.com/xlenore/ps2-covers/main/covers/default"
LIBRETRO_URL = (
    "https://raw.githubusercontent.com/libretro-thumbnails/Sony_-_PlayStation_2/master"
)
STEAMGRIDDB_URL = "https://www.steamgriddb.com/api/v2"
STEAMGRIDDB_HOSTS = frozenset(("cdn.steamgriddb.com", "cdn2.steamgriddb.com"))
TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_GAMES_URL = "https://api.igdb.com/v4/games"
IGDB_IMAGE_URL = "https://images.igdb.com/igdb/image/upload"
IGDB_PS2_PLATFORM = 8

_COVERS = (ArtSlot.COV, ArtSlot.COV2)
_OPL_ART_SUFFIXES = {
    ArtSlot.COV: "COV",
    ArtSlot.COV2: "COV2",
    ArtSlot.ICO: "ICO",
    ArtSlot.LGO: "LGO",
    ArtSlot.BG: "BG_00",
    ArtSlot.SCR: "SCR_00",
}
_LIBRETRO_FOLDERS = {
    ArtSlot.COV: "Named_Boxarts",
    ArtSlot.COV2: "Named_Boxarts",
    ArtSlot.SCR: "Named_Snaps",
}
_LIBRETRO_REGIONS = {"NTSC-U": "USA", "PAL": "Europe", "NTSC-J": "Japan"}
_LIBRETRO_INVALID_RE = re.compile(r'[&*/:`<>?\\|"]')
_STEAMGRIDDB_KINDS = {
    ArtSlot.COV: "grids",
    ArtSlot.COV2: "grids",
    ArtSlot.BG: "heroes",
    ArtSlot.LGO: "logos",
    ArtSlot.ICO: "icons",
}
_IGDB_FIELDS = {
    ArtSlot.COV: ("cover", "t_cover_big"),
    ArtSlot.COV2: ("cover", "t_cover_big"),
    ArtSlot.BG: ("artworks", "t_720p"),
    ArtSlot.SCR: ("screenshots", "t_screenshot_med"),
}
_IGDB_IMAGE_ID_RE = re.compile(r"[a-z0-9_]+")


@dataclass(frozen=True)
class ArtQuery:
    game_id: str
    title: str
    region: str | None = None


@dataclass
class ScrapeSession:
    """Estado compartilhado entre os slots de um mesmo jogo."""

    unreachable: set[str] = field(default_factory=set)
    """Fontes que falharam na rede: não são tentadas de novo para este jogo.

    Por fonte, e não por host: várias delas ficam no mesmo host.
    """


class ArtScraper:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.cache_dir = settings.art_cache_dir.resolve()
        self._client = client
        self._token: tuple[str, float] | None = None  # (token IGDB, expira em)

    @asynccontextmanager
    async def _http(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._client is not None:  # quem injetou o cliente é quem o fecha
            yield self._client
            return
        async with httpx.AsyncClient(timeout=self.settings.http_timeout_seconds) as client:
            yield client

    async def fetch(
        self, query: ArtQuery, slot: ArtSlot, session: ScrapeSession | None = None
    ) -> bytes | None:
        """Imagem já no formato do slot, ou `None` se nenhuma fonte tiver."""
        session = session or ScrapeSession()
        cached = self.cache_dir / query.game_id / art_filename(query.game_id, slot)
        data = await asyncio.to_thread(self._read_cache, cached, slot)
        if data is not None:
            return data

        sources: tuple[tuple[str, Callable[..., Awaitable[bytes | None]]], ...] = (
            ("opl-art", self._from_opl_art),
            ("ps2-covers", self._from_ps2_covers),
            ("libretro", self._from_libretro),
            ("steamgriddb", self._from_steamgriddb),
            ("igdb", self._from_igdb),
        )
        async with self._http() as client:
            for name, source in sources:
                if name in session.unreachable:
                    continue
                try:
                    data = await source(client, query, slot)
                except httpx.TransportError as exc:
                    session.unreachable.add(name)
                    logger.warning("fonte %s inacessível: %s", name, type(exc).__name__)
                    continue
                except (
                    httpx.HTTPError,
                    httpx.InvalidURL,
                    ValueError,
                    KeyError,
                    TypeError,
                    IndexError,
                    AttributeError,
                ) as exc:
                    logger.warning("fonte %s falhou: %s", name, type(exc).__name__)
                    continue
                if data is None:
                    continue
                try:
                    await asyncio.to_thread(write_atomic, cached, data)
                except OSError as exc:
                    logger.warning("não foi possível gravar o cache de artes: %s", exc)
                return data
        return None

    @staticmethod
    def _read_cache(path: Path, slot: ArtSlot) -> bytes | None:
        try:
            if not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
                return None
            return render(path.read_bytes(), slot)
        except (OSError, ImageError) as exc:
            logger.warning("cache de arte ignorado %s: %s", path.name, exc)
            return None

    # --- HTTP ---

    async def _request(
        self, client: httpx.AsyncClient, method: str, url: str, **options: Any
    ) -> httpx.Response:
        response = await client.request(
            method, url, timeout=self.settings.http_timeout_seconds, **options
        )
        response.raise_for_status()
        return response

    async def _image(
        self, client: httpx.AsyncClient, url: str, slot: ArtSlot
    ) -> bytes | None:
        """Baixa (sem credenciais, com limite de tamanho) e converte uma imagem."""
        body = bytearray()
        async with client.stream(
            "GET", url, timeout=self.settings.http_timeout_seconds, follow_redirects=True
        ) as response:
            if response.status_code == httpx.codes.NOT_FOUND:
                return None
            response.raise_for_status()
            if response.url.scheme != "https":
                raise ValueError("redirecionamento inseguro")
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_IMAGE_BYTES:
                    raise ValueError("download maior que o limite")
        try:
            return await asyncio.to_thread(render, bytes(body), slot)
        except ImageError as exc:
            logger.warning("imagem rejeitada de %s: %s", httpx.URL(url).host, exc)
            return None

    # --- Fontes ---

    async def _from_opl_art(
        self, client: httpx.AsyncClient, query: ArtQuery, slot: ArtSlot
    ) -> bytes | None:
        name = f"{query.game_id}_{_OPL_ART_SUFFIXES[slot]}.png"
        return await self._image(client, f"{OPL_ART_URL}/{query.game_id}/{name}", slot)

    async def _from_ps2_covers(
        self, client: httpx.AsyncClient, query: ArtQuery, slot: ArtSlot
    ) -> bytes | None:
        if slot not in _COVERS:
            return None
        serial = query.game_id.replace("_", "-").replace(".", "")
        return await self._image(client, f"{PS2_COVERS_URL}/{serial}.jpg", slot)

    async def _from_libretro(
        self, client: httpx.AsyncClient, query: ArtQuery, slot: ArtSlot
    ) -> bytes | None:
        folder = _LIBRETRO_FOLDERS.get(slot)
        if folder is None:
            return None
        title = _LIBRETRO_INVALID_RE.sub("_", query.title)
        preferred = _LIBRETRO_REGIONS.get(query.region or "")
        regions = [preferred] if preferred else list(_LIBRETRO_REGIONS.values())
        for region in regions:
            name = quote(f"{title} ({region}).png", safe="")
            data = await self._image(client, f"{LIBRETRO_URL}/{folder}/{name}", slot)
            if data is not None:
                return data
        return None

    async def _from_steamgriddb(
        self, client: httpx.AsyncClient, query: ArtQuery, slot: ArtSlot
    ) -> bytes | None:
        key = self.settings.steamgriddb_api_key
        kind = _STEAMGRIDDB_KINDS.get(slot)
        if key is None or kind is None:
            return None
        headers = {"Authorization": f"Bearer {key.get_secret_value()}"}

        search = f"{STEAMGRIDDB_URL}/search/autocomplete/{quote(query.title, safe='')}"
        response = await self._request(client, "GET", search, headers=headers)
        if not (matches := response.json()["data"]):
            return None
        url = f"{STEAMGRIDDB_URL}/{kind}/game/{int(matches[0]['id'])}"
        params = {"dimensions": "600x900"} if kind == "grids" else None
        response = await self._request(client, "GET", url, headers=headers, params=params)
        if not (images := response.json()["data"]):
            return None
        image = httpx.URL(images[0]["url"])
        if image.scheme != "https" or image.host not in STEAMGRIDDB_HOSTS:
            raise ValueError("URL de imagem inesperada")
        return await self._image(client, str(image), slot)

    async def _igdb_token(self, client: httpx.AsyncClient) -> str:
        if self._token is not None and time.monotonic() < self._token[1]:
            return self._token[0]
        response = await self._request(
            client,
            "POST",
            TWITCH_TOKEN_URL,
            data={
                "client_id": self.settings.igdb_client_id,
                "client_secret": self.settings.igdb_client_secret.get_secret_value(),
                "grant_type": "client_credentials",
            },
        )
        payload = response.json()
        token = str(payload["access_token"])
        self._token = (token, time.monotonic() + float(payload.get("expires_in", 0)) - 60)
        return token

    async def _from_igdb(
        self, client: httpx.AsyncClient, query: ArtQuery, slot: ArtSlot
    ) -> bytes | None:
        if not (self.settings.igdb_client_id and self.settings.igdb_client_secret):
            return None
        if slot not in _IGDB_FIELDS:
            return None
        token = await self._igdb_token(client)

        kind, size = _IGDB_FIELDS[slot]
        title = "".join(char for char in query.title if char.isprintable())
        title = title.replace("\\", "\\\\").replace('"', '\\"')
        body = (
            f'search "{title}"; fields {kind}.image_id;'
            f" where platforms = ({IGDB_PS2_PLATFORM}); limit 1;"
        )
        try:
            response = await self._request(
                client,
                "POST",
                IGDB_GAMES_URL,
                headers={
                    "Client-ID": self.settings.igdb_client_id,
                    "Authorization": f"Bearer {token}",
                },
                content=body.encode("utf-8"),
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == httpx.codes.UNAUTHORIZED:
                self._token = None
            raise
        if not (games := response.json()):
            return None
        found = games[0].get(kind)
        if not found:
            return None
        image_id = (found if kind == "cover" else found[0])["image_id"]
        if not _IGDB_IMAGE_ID_RE.fullmatch(image_id):
            raise ValueError("image_id inesperado")
        return await self._image(client, f"{IGDB_IMAGE_URL}/{size}/{image_id}.jpg", slot)
