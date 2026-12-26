"""O FastAPI serve o build da SPA sem esconder a API nem expor arquivos de fora."""

import mimetypes
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from app import main
from app.config import Settings
from tests.fixtures.api import running_app

INDEX = "<!doctype html><title>spa</title>"
SECRET = "conteudo-secreto-fora-do-dist"


@pytest.fixture
async def client(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    """Aplicação com um `dist` falso: o build real fica fora do git."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "app.js").write_text("export {}", encoding="utf-8")
    (dist / "assets" / "app.css").write_text("body{}", encoding="utf-8")
    (tmp_path / "segredo.txt").write_text(SECRET, encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)
    # Simula um registro do Windows com o tipo errado.
    monkeypatch.setattr(mimetypes, "guess_type", lambda *_, **__: ("text/plain", None))

    async with running_app(settings) as (_, http):
        yield http


async def test_serves_index(client: httpx.AsyncClient):
    response = await client.get("/")
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize(
    ("path", "body", "media_type"),
    [
        ("/assets/app.js", "export {}", "text/javascript"),
        ("/assets/app.css", "body{}", "text/css"),
    ],
)
async def test_serves_assets_with_media_type(
    client: httpx.AsyncClient, path: str, body: str, media_type: str
):
    response = await client.get(path)
    assert response.text == body
    assert response.headers["content-type"].startswith(media_type)


@pytest.mark.parametrize("path", ["/biblioteca", "/jogos/12/artes", "/assets/nao-existe.js", "/apidocs"])
async def test_spa_fallback(client: httpx.AsyncClient, path: str):
    response = await client.get(path)
    assert response.status_code == 200
    assert response.text == INDEX


@pytest.mark.parametrize("path", ["/api", "/api/inexistente", "/api/games/1/inexistente"])
async def test_unknown_api_route_is_404(client: httpx.AsyncClient, path: str):
    response = await client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


async def test_api_still_answers(client: httpx.AsyncClient):
    assert (await client.get("/api/health")).json()["status"] == "ok"


# Codificados: o httpx resolveria um `../` literal antes de enviar.
@pytest.mark.parametrize(
    "path",
    [
        "/..%2fsegredo.txt",
        "/..%2f..%2fsegredo.txt",
        "/%2e%2e/segredo.txt",
        "/assets/..%2f..%2fsegredo.txt",
        "/..%5csegredo.txt",
        "/%5C%5Chost%5Cshare%5Cx",
    ],
)
async def test_path_traversal_is_blocked(client: httpx.AsyncClient, path: str):
    response = await client.get(path)
    assert SECRET not in response.text
    assert response.text == INDEX


async def test_absolute_path_outside_dist_is_not_served(client: httpx.AsyncClient, tmp_path: Path):
    target = (tmp_path / "segredo.txt").as_posix()
    response = await client.get("/" + target.replace("/", "%2f").replace(":", "%3a"))
    assert response.text == INDEX
