import asyncio
import io
import json
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from PIL import Image

from app import main
from app.api.inbox import safe_upload_name
from app.config import Settings
from tests.fixtures import iso_builder
from tests.fixtures.api import png_bytes, running_app

pytestmark = pytest.mark.usefixtures("no_art_network")

DVD_ID, CD_ID = "SLUS_203.12", "SLES_500.01"


@pytest.fixture
def fast(settings: Settings) -> Settings:
    return settings.model_copy(update={"inbox_stability_seconds": 0.05})


@pytest.fixture
async def running(fast: Settings) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    async with running_app(fast) as pair:
        yield pair


@pytest.fixture
def client(running: tuple[FastAPI, httpx.AsyncClient]) -> httpx.AsyncClient:
    return running[1]


async def upload(client: httpx.AsyncClient, name: str, data: bytes) -> httpx.Response:
    return await client.post("/api/inbox/upload", files={"file": (name, data)})


async def add_game(
    client: httpx.AsyncClient, name: str, game_id: str, media=iso_builder.Media.DVD
) -> dict:
    response = await upload(client, name, iso_builder.build_iso(game_id, media=media))
    assert response.status_code == 201, response.text
    processed = (await client.post("/api/inbox/process")).json()["processed"]
    assert [job["status"] for job in processed] == ["done"], processed
    return processed[0]["games"][0]


async def test_upload_process_and_jobs(client: httpx.AsyncClient, fast: Settings):
    game = await add_game(client, "Meu Jogo.iso", DVD_ID)

    assert game["game_id"] == DVD_ID and game["art_pending"] is True
    assert (fast.smb_dir / game["relative_path"]).is_file()
    assert not list((fast.inbox_dir / ".tmp").glob("*.part"))

    await upload(client, "lixo.iso", b"nao e uma iso" * 4000)
    failed = (await client.post("/api/inbox/process")).json()["processed"]
    assert failed[0]["status"] == "error"

    data = (await client.get("/api/inbox/jobs")).json()
    assert [job["source_name"] for job in data["jobs"]] == ["lixo.iso", "Meu Jogo.iso"]
    assert data["jobs"][0]["quarantine_file"] == "lixo.iso"
    assert [item["name"] for item in data["quarantine"]] == ["lixo.iso"]
    health = (await client.get("/api/health")).json()
    assert health["games_count"] == 1 and health["pending_art_count"] == 1


@pytest.mark.parametrize(
    "name",
    ["virus.exe", "jogo.iso.txt", "../fora.iso", "..\\fora.iso", "/abs.iso",
     "a/b.iso", "C:x.iso", ".oculto.iso", "CON.iso"],
)
async def test_upload_rejects_bad_names(
    client: httpx.AsyncClient, fast: Settings, name: str
):
    response = await upload(client, name, b"x")

    assert response.status_code in (400, 422), response.text
    assert [p.name for p in fast.inbox_dir.iterdir() if p.is_file()] == []
    assert not (fast.inbox_dir.parent / "fora.iso").exists()


@pytest.mark.parametrize("name", [None, "", "nome\x01.iso", "lpt1.zip", "fim.iso ", "a" * 201 + ".iso"])
def test_upload_name_validator(name: str | None):
    with pytest.raises(HTTPException):
        safe_upload_name(name)


async def test_upload_limits_and_conflicts(fast: Settings):
    async with running_app(fast.model_copy(update={"upload_max_bytes": 10})) as (_, client):
        assert (await upload(client, "a.iso", b"x" * 11)).status_code == 413
        assert (await upload(client, "a.iso", b"x" * 10)).status_code == 201
        assert (await upload(client, "a.iso", b"y")).status_code == 409
        assert (fast.inbox_dir / "a.iso").read_bytes() == b"x" * 10
        assert list((fast.inbox_dir / ".tmp").glob("*.part")) == []


async def test_concurrent_process_creates_one_job(client: httpx.AsyncClient):
    await upload(client, "j.iso", iso_builder.build_iso(DVD_ID))

    first, second = await asyncio.gather(
        client.post("/api/inbox/process"), client.post("/api/inbox/process")
    )

    assert len(first.json()["processed"]) + len(second.json()["processed"]) == 1
    assert len((await client.get("/api/inbox/jobs")).json()["jobs"]) == 1


async def test_game_filters(client: httpx.AsyncClient, fast: Settings):
    dvd = await add_game(client, "Alpha.iso", DVD_ID)
    cd = await add_game(client, "Beta.iso", CD_ID, iso_builder.Media.CD)
    await client.post(f"/api/art/{dvd['game_id']}/COV", files={"file": ("c.png", png_bytes())})

    async def ids(query: str) -> list[int]:
        response = await client.get(f"/api/games{query}")
        assert response.status_code == 200, response.text
        return [game["id"] for game in response.json()]

    assert await ids("") == [dvd["id"], cd["id"]]
    assert await ids("?media=CD") == [cd["id"]]
    assert await ids("?media=DVD") == [dvd["id"]]
    assert await ids("?format=iso") == [dvd["id"], cd["id"]]
    assert await ids("?format=zso") == []
    assert await ids("?art_pending=true") == [cd["id"]]
    assert await ids("?art_pending=false") == [dvd["id"]]
    await client.patch(f"/api/games/{dvd['id']}", json={"title": "Zebra Unica"})
    assert await ids("?q=zebra") == [dvd["id"]]
    assert await ids(f"?q={CD_ID}") == [cd["id"]]
    assert await ids("?q=%25") == []
    listed = (await client.get("/api/games")).json()
    assert listed[0]["cover_url"] == f"/api/art/{DVD_ID}/COV"
    assert listed[0]["art_slots"] == ["COV"] and listed[1]["cover_url"] is None
    assert [g["id"] for g in (await client.get("/api/art/pending")).json()] == [cd["id"]]


async def test_game_detail_patch_refresh(client: httpx.AsyncClient, fast: Settings):
    game = await add_game(client, "Alpha.iso", DVD_ID)
    url = f"/api/games/{game['id']}"
    cfg_file = fast.smb_dir / "CFG" / f"{DVD_ID}.cfg"

    assert (await client.get(url)).json()["cfg"]["values"]["TitleID"] == DVD_ID

    response = await client.patch(
        url, json={"title": "Novo Nome", "cfg": {"$Compatibility": 4, "Genre": "RPG"}}
    )
    assert response.status_code == 200, response.text
    values = response.json()["cfg"]["values"]
    assert response.json()["title"] == values["Title"] == "Novo Nome"
    assert values["$Compatibility"] == "4" and values["Genre"] == "RPG"

    refreshed = await client.post(f"{url}/refresh-art")
    assert refreshed.status_code == 200 and refreshed.json()["title"] == "Novo Nome"

    removed = await client.patch(url, json={"cfg": {"Genre": None}})
    assert "Genre" not in removed.json()["cfg"]["values"]

    # Bytes que não são UTF-8 no arquivo não derrubam a resposta.
    cfg_file.write_bytes(cfg_file.read_bytes() + b"Description=\xe9\r\n")
    assert (await client.get(url)).status_code == 200


@pytest.mark.parametrize(
    "body",
    [{"title": "  "}, {"title": "a\nb"}, {"cfg": {"a=b": "1"}}, {"cfg": {"x" * 32: "1"}},
     {"title": "\ud800"}, {"campo": 1}],
)
async def test_invalid_patch_changes_nothing(client: httpx.AsyncClient, body: dict):
    game = await add_game(client, "Alpha.iso", DVD_ID)
    url = f"/api/games/{game['id']}"
    before = (await client.get(url)).json()

    response = await client.patch(
        url, content=json.dumps(body), headers={"Content-Type": "application/json"}
    )

    assert response.status_code in (400, 422), response.text
    assert (await client.get(url)).json() == before


async def test_delete(client: httpx.AsyncClient, fast: Settings):
    keep = await add_game(client, "Alpha.iso", DVD_ID)
    drop = await add_game(client, "Beta.iso", CD_ID, iso_builder.Media.CD)

    assert (await client.delete(f"/api/games/{keep['id']}")).status_code == 204
    assert (fast.smb_dir / keep["relative_path"]).is_file()
    assert (await client.delete(f"/api/games/{drop['id']}?delete_file=true")).status_code == 204
    assert not (fast.smb_dir / drop["relative_path"]).exists()
    assert (await client.get("/api/games")).json() == []
    for url in (f"/api/games/{drop['id']}", "/api/games/999", f"/api/games/{2**70}"):
        assert (await client.get(url)).status_code == 404


async def test_delete_refuses_path_outside_library(
    running: tuple[FastAPI, httpx.AsyncClient], fast: Settings
):
    app, client = running
    game = await add_game(client, "Alpha.iso", DVD_ID)
    victim = fast.smb_dir.parent / "vitima.iso"
    victim.write_bytes(b"x")
    async with app.state.database._connect() as connection:
        await connection.execute("UPDATE games SET relative_path = '../vitima.iso'")

    response = await client.delete(f"/api/games/{game['id']}?delete_file=true")

    assert response.status_code == 409 and victim.is_file()


async def test_art_upload_and_get(client: httpx.AsyncClient):
    game = await add_game(client, "Alpha.iso", DVD_ID)
    base = f"/api/art/{DVD_ID}"
    assert (await client.get(f"{base}/COV")).status_code == 404

    for slot, media_type, size in (("COV", "image/jpeg", (140, 200)),
                                   ("ICO", "image/png", (64, 64))):
        posted = await client.post(f"{base}/{slot}", files={"file": ("i.png", png_bytes())})
        assert posted.status_code == 201, posted.text
        response = await client.get(f"{base}/{slot}")
        assert response.headers["content-type"] == media_type
        assert Image.open(io.BytesIO(response.content)).size == size

    detail = (await client.get(f"/api/games/{game['id']}")).json()
    assert detail["has_cover"] is True and detail["art_pending"] is False

    bad = await client.post(f"{base}/COV", files={"file": ("i.png", b"nada")})
    assert bad.status_code == 400
    for url in ("/api/art/SLUS_1/COV", f"{base}/XYZ", "/api/art/..%5C..%5Cx/COV"):
        assert (await client.get(url)).status_code == 400
    missing = await client.post(
        "/api/art/SLUS_999.99/COV", files={"file": ("i.png", png_bytes())}
    )
    assert missing.status_code == 404


async def test_cross_site_writes_are_rejected(client: httpx.AsyncClient):
    files = {"file": ("a.iso", b"x")}
    evil = await client.post(
        "/api/inbox/upload", files=files, headers={"Origin": "http://evil.example"}
    )
    assert evil.status_code == 403
    for origin in ("http://localhost:5173", "http://testserver"):
        response = await client.post("/api/inbox/process", headers={"Origin": origin})
        assert response.status_code == 200
    preflight = await client.options(
        "/api/games/1",
        headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "PATCH"},
    )
    assert preflight.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


async def test_watcher_processes_uploads(fast: Settings):
    async with running_app(fast, start_watcher=True) as (app, client):
        assert (await client.get("/api/health")).json()["watcher_running"] is True
        with app.state.events.subscribe() as queue:
            await upload(client, "Auto.iso", iso_builder.build_iso(DVD_ID))
            async with asyncio.timeout(10):
                while (await queue.get()).data["stage"] != "done":
                    pass
    assert app.state.watcher.running is False


async def test_serves_frontend_without_hiding_api(
    fast: Settings, tmp_path, monkeypatch: pytest.MonkeyPatch
):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>spa</p>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("1", encoding="utf-8")
    (tmp_path / "segredo.txt").write_text("segredo", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)

    async with running_app(fast) as (_, client):
        assert (await client.get("/")).text == "<p>spa</p>"
        assert (await client.get("/jogos/1")).text == "<p>spa</p>"
        assert (await client.get("/assets/app.js")).text == "1"
        assert "segredo" not in (await client.get("/..%2Fsegredo.txt")).text
        assert (await client.get("/api/health")).json()["status"] == "ok"
        assert (await client.get("/%5C%5Chost%5Cshare%5Cx")).text == "<p>spa</p>"
        missing = await client.get("/api/nao-existe")
        assert missing.status_code == 404 and missing.json() == {"detail": "Not Found"}


async def test_unknown_host_is_rejected(client: httpx.AsyncClient):
    response = await client.get("/api/health", headers={"Host": "evil.example"})
    assert response.status_code == 400
