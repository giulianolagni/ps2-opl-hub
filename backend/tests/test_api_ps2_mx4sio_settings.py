import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from app.api.events import event_stream
from app.config import Settings
from app.services.events import EventBus
from app.services.mx4sio_sync import MARKER_NAME
from tests.fixtures import iso_builder
from tests.fixtures.api import running_app
from tests.fixtures.mock_ftp import ORIGINAL_CFG, ORIGINAL_ELF, MockPs2FtpServer

pytestmark = pytest.mark.usefixtures("no_art_network")

ELF = "/mc/0/BOOT/OPNPS2LD.ELF"
CFG = "/mc/0/OPL/conf_opl.cfg"
SECRETS = ("senha-smb", "senha-ftp", "chave-grid", "segredo-igdb")


@pytest.fixture
def server() -> Iterator[MockPs2FtpServer]:
    with MockPs2FtpServer(anonymous=True) as instance:
        yield instance


@pytest.fixture
def configured(settings: Settings, server: MockPs2FtpServer) -> Settings:
    return Settings(
        _env_file=None,
        **{
            **settings.model_dump(),
            "ps2_ip": "127.0.0.1",
            "ps2_ftp_port": server.port,
            "inbox_stability_seconds": 0.05,
        },
    )


@pytest.fixture
async def running(configured: Settings) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    async with running_app(configured) as pair:
        yield pair


@pytest.fixture
def client(running: tuple[FastAPI, httpx.AsyncClient]) -> httpx.AsyncClient:
    return running[1]


async def test_status_and_list(client: httpx.AsyncClient, server: MockPs2FtpServer):
    assert (await client.get("/api/ps2/ftp/status")).json()["online"] is True

    listed = await client.get("/api/ps2/ftp/list", params={"path": "/mc/0"})
    assert listed.status_code == 200
    assert {entry["name"] for entry in listed.json()["entries"]} >= {"BOOT", "OPL"}

    commands = len(server.commands)
    for path in ("/mx4sio", "mass:/", "/bdm0", "/mc/0/mx4sio"):
        response = await client.get("/api/ps2/ftp/list", params={"path": path})
        assert response.status_code == 403, path
    for path in ("/cdrom", "/mc/0/../1", "", "/mc/7"):
        response = await client.get("/api/ps2/ftp/list", params={"path": path})
        assert response.status_code == 400, path
    assert len(server.commands) == commands


async def test_unconfigured_ps2(settings: Settings):
    async with running_app(settings) as (_, client):
        response = await client.get("/api/ps2/ftp/list", params={"path": "/mx4sio"})
        assert response.status_code == 403
        assert (await client.post("/api/ps2/ftp/backup/mc0")).status_code == 503


async def test_backup_and_restore(
    running: tuple[FastAPI, httpx.AsyncClient], server: MockPs2FtpServer
):
    app, client = running
    with app.state.events.subscribe() as queue:
        backup = await client.post("/api/ps2/ftp/backup/mc0")
        events = [queue.get_nowait() for _ in range(queue.qsize())]
    assert backup.status_code == 201, backup.text
    backup_id = backup.json()["backup_id"]
    assert [e.data["stage"] for e in events][0] == "start"
    assert {e.data["stage"] for e in events} == {"start", "progress", "done"}

    listed = (await client.get("/api/ps2/ftp/backups", params={"slot": "mc0"})).json()
    assert [b["backup_id"] for b in listed] == [backup_id]
    assert (await client.get("/api/ps2/ftp/backups?slot=mc1")).json() == []
    assert (await client.get("/api/ps2/ftp/backups?slot=x")).status_code == 400
    assert (await client.post("/api/ps2/ftp/backup/mc2")).status_code == 400

    server.files[CFG] = b"alterado"
    url = f"/api/ps2/ftp/restore/mc0/{backup_id}"
    for body in (None, {}, {"confirm": False}, {"confirm": "true"}, {"confirm": 1}):
        response = await client.post(url, json=body)
        assert response.status_code == 400, body
    assert server.files[CFG] == b"alterado"

    restored = await client.post(url, json={"confirm": True})
    assert restored.status_code == 200, restored.text
    assert server.files[CFG] == ORIGINAL_CFG

    missing = "/api/ps2/ftp/restore/mc0/20000101T000000000000Z"
    assert (await client.post(missing, json={"confirm": True})).status_code == 404
    bad = "/api/ps2/ftp/restore/mc0/abc"
    assert (await client.post(bad, json={"confirm": True})).status_code == 400


async def test_opl_config(client: httpx.AsyncClient, server: MockPs2FtpServer):
    url = "/api/ps2/ftp/opl/config"
    assert (await client.get(url)).json() == {
        "content": ORIGINAL_CFG.decode(), "encoding": "utf-8"
    }

    response = await client.put(url, json={"content": "vmode=2\r\n"})
    assert response.status_code == 200, response.text
    assert server.files[CFG] == b"vmode=2\r\n" and response.json()["backup_id"]

    server.files[CFG] = raw = b"nome=\xe9\r\n"
    read = (await client.get(url)).json()
    assert read["encoding"] == "latin-1"
    assert (await client.put(url, json=read)).status_code == 200
    assert server.files[CFG] == raw
    assert (await client.put(url, json={"content": ""})).status_code == 400


async def test_opl_config_rollback(client: httpx.AsyncClient, server: MockPs2FtpServer):
    server.inject("STOR", "truncate", path=CFG)

    response = await client.put("/api/ps2/ftp/opl/config", json={"content": "vmode=9\r\n"})

    assert response.status_code == 502
    assert response.json()["rollback_succeeded"] is True
    assert server.files[CFG] == ORIGINAL_CFG


async def test_opl_elf(client: httpx.AsyncClient, server: MockPs2FtpServer):
    url = "/api/ps2/ftp/opl/elf"
    rejected = await client.post(url, files={"file": ("OPNPS2LD.ELF", b"MZ nao")})
    assert rejected.status_code == 400 and server.files[ELF] == ORIGINAL_ELF

    elf = b"\x7fELF" + b"novo" * 1000
    response = await client.post(url, files={"file": ("OPNPS2LD.ELF", elf)})
    assert response.status_code == 200, response.text
    assert server.files[ELF] == elf and response.json()["backup_id"]


async def test_mx4sio(client: httpx.AsyncClient, configured: Settings, tmp_path: Path):
    card = tmp_path / "card"
    (card / "VMC").mkdir(parents=True)
    (card / "VMC" / "a.bin").write_bytes(b"save")
    iso = iso_builder.build_iso()
    await client.post("/api/inbox/upload", files={"file": ("J.iso", iso)})
    processed = (await client.post("/api/inbox/process")).json()["processed"]
    game = processed[0]["games"][0]
    body = {"game_ids": [game["id"]], "mount_path": str(card)}

    status = await client.get("/api/mx4sio/status", params={"mount_path": str(card)})
    assert status.json()["marker_found"] is False
    refused = await client.post("/api/mx4sio/sync", json=body)
    assert refused.status_code == 403 and MARKER_NAME in refused.json()["detail"]
    assert sorted(p.name for p in card.iterdir()) == ["VMC"]

    (card / MARKER_NAME).write_text("{}", encoding="utf-8")
    synced = await client.post("/api/mx4sio/sync", json=body)
    assert synced.status_code == 200, synced.text
    result = synced.json()
    assert game["relative_path"] in result["copied_files"] and result["bytes_copied"] > 0
    assert result["vmc_backup_id"] and result["logs"]

    status = (await client.get("/api/mx4sio/status", params={"mount_path": str(card)})).json()
    assert status["marker_found"] and [g["name"] for g in status["games"]] == ["J.iso"]
    backups = (await client.get("/api/mx4sio/vmc-backups")).json()
    assert [b["backup_id"] for b in backups] == [result["vmc_backup_id"]]

    unknown = await client.post("/api/mx4sio/sync", json={**body, "game_ids": [2**70]})
    assert unknown.status_code == 404
    relative = await client.post("/api/mx4sio/sync", json={**body, "mount_path": "x"})
    assert relative.status_code == 400
    forbidden = {**body, "mount_path": str(configured.smb_dir)}
    assert (await client.post("/api/mx4sio/sync", json=forbidden)).status_code == 403


async def test_mx4sio_io_errors_have_detail(
    client: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    card = tmp_path / "card"
    card.mkdir()
    (card / MARKER_NAME).write_text("{}", encoding="utf-8")

    def fail(*_: object) -> None:
        raise PermissionError("cartão protegido")

    monkeypatch.setattr("app.services.mx4sio_sync.shutil.disk_usage", fail)
    status = await client.get("/api/mx4sio/status", params={"mount_path": str(card)})
    monkeypatch.setattr("app.services.mx4sio_sync.ensure_opl_directories", fail)
    await client.post("/api/inbox/upload", files={"file": ("J.iso", iso_builder.build_iso())})
    game = (await client.post("/api/inbox/process")).json()["processed"][0]["games"][0]
    sync = await client.post(
        "/api/mx4sio/sync", json={"game_ids": [game["id"]], "mount_path": str(card)}
    )

    for response in (status, sync):
        assert response.status_code == 409 and "protegido" in response.json()["detail"]


async def test_settings_never_leak_secrets(configured: Settings):
    settings = Settings(
        _env_file=None,
        **{
            **configured.model_dump(),
            "smb_password": SECRETS[0],
            "ps2_ftp_password": SECRETS[1],
            "steamgriddb_api_key": SECRETS[2],
            "igdb_client_id": "cliente",
            "igdb_client_secret": SECRETS[3],
            "smb_advertise_host": "192.0.2.5",
        },
    )
    async with running_app(settings) as (_, client):
        for response in (
            await client.get("/api/settings"),
            await client.patch("/api/settings", json={"smb_port": 1445}),
        ):
            assert response.status_code == 200
            assert not any(secret in response.text for secret in SECRETS)
        data = response.json()
    for flag in ("smb_password_configured", "ps2_ftp_password_configured",
                 "steamgriddb_configured", "igdb_configured"):
        assert data[flag] is True
    assert data["opl_network_card"] == {
        "server_ip": "192.0.2.5", "smb_port": 1445, "share_name": "PS2SMB",
        "username": None, "password_configured": True,
        "ps2_ip": "127.0.0.1", "ps2_ftp_port": settings.ps2_ftp_port,
    }
    saved = settings.runtime_settings_path.read_text(encoding="utf-8")
    assert json.loads(saved) == {"smb_port": 1445}


async def test_settings_patch_applies_and_persists(
    running: tuple[FastAPI, httpx.AsyncClient], configured: Settings, tmp_path: Path
):
    app, client = running
    service = app.state.ps2_ftp_service
    changes = {
        "naming_format": "legacy", "zso_auto_compress": True, "ps2_ip": None,
        "mx4sio_mount_dir": str(tmp_path / "sd"),
    }
    response = await client.patch("/api/settings", json=changes)
    assert response.status_code == 200, response.text
    assert app.state.inbox_processor.settings.naming_format == "legacy"
    assert app.state.mx4sio_service.settings.mx4sio_mount_dir == tmp_path / "sd"
    assert app.state.ps2_ftp_service is service and service.client is None
    assert (await client.get("/api/ps2/ftp/status")).json()["configured"] is False
    assert response.json()["opl_network_card"]["server_ip"]

    async with running_app(configured) as (other, _):  # reinício
        assert other.state.settings.ps2_ip is None
        assert other.state.settings.zso_auto_compress is True


@pytest.mark.parametrize(
    "body",
    [{"ps2_ip": "abc"}, {"smb_port": 0}, {"naming_format": None},
     {"smb_password": "x"}, {"smb_dir": "/"}, {"mx4sio_mount_dir": "relativo"}],
)
async def test_settings_patch_rejects(
    client: httpx.AsyncClient, configured: Settings, body: dict
):
    response = await client.patch("/api/settings", json=body)

    assert response.status_code == 422, response.text
    assert not configured.runtime_settings_path.exists()


async def test_settings_patch_waits_for_ps2(
    running: tuple[FastAPI, httpx.AsyncClient], server: MockPs2FtpServer
):
    app, client = running
    async with app.state.ps2_ftp_service.client.session():
        busy = await client.patch("/api/settings", json={"ps2_ip": "192.0.2.1"})
        other = await client.patch("/api/settings", json={"smb_port": 1445})
    assert busy.status_code == 409 and other.status_code == 200


async def test_sse_receives_published_event(running: tuple[FastAPI, httpx.AsyncClient]):
    # O `ASGITransport` só devolve respostas completas: o stream é lido direto do ASGI.
    app, _ = running
    chunks: asyncio.Queue[dict] = asyncio.Queue()
    disconnected = asyncio.Event()

    async def receive() -> dict:
        await disconnected.wait()
        return {"type": "http.disconnect"}

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "method": "GET",
        "path": "/api/events", "raw_path": b"/api/events", "query_string": b"",
        "headers": [(b"host", b"testserver")], "scheme": "http", "server": ("testserver", 80),
        "client": ("x", 1),
        "root_path": "", "http_version": "1.1",
    }
    task = asyncio.create_task(app(scope, receive, chunks.put))
    async with asyncio.timeout(5):
        start = await chunks.get()
        headers = dict(start["headers"])
        assert headers[b"content-type"].startswith(b"text/event-stream")
        assert (await chunks.get())["body"] == b": connected\n\n"
        app.state.events.publish("inbox", {"stage": "done", "nome": "a\nb"})
        body = (await chunks.get())["body"].decode()
        disconnected.set()
        await task

    event, data, *_ = body.split("\n")
    assert event == "event: inbox" and body.endswith("\n\n")
    payload = json.loads(data.removeprefix("data: "))
    assert payload["stage"] == "done" and payload["nome"] == "a\nb"
    assert payload["timestamp"].endswith("+00:00")
    assert app.state.events.subscriber_count == 0


async def test_keepalive_close_and_slow_subscriber():
    bus = EventBus(queue_size=2)
    stream = event_stream(bus, 0.01)
    assert await anext(stream) == ": connected\n\n"
    assert await anext(stream) == ": keep-alive\n\n"
    for number in range(5):
        bus.publish("n", {"n": number})
    assert '"n": 3' in await anext(stream) and '"n": 4' in await anext(stream)
    bus.close()
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
