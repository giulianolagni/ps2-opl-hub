import asyncio
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.config import Settings
from app.ps2.ftp_client import Ps2ConnectionError, Ps2FtpClient, Ps2ListError
from app.ps2.mc_backup import (
    BackupIntegrityError,
    BackupNotFoundError,
    ConfirmationRequiredError,
    McBackup,
    McBackupError,
    TransferProgress,
    list_backups,
)
from app.ps2.paths import ForbiddenPs2PathError
from app.services.ps2_ftp_service import Ps2FtpService
from tests.fixtures.mock_ftp import INITIAL_FILES, PASSWORD, USERNAME, MockPs2FtpServer


@pytest.fixture
def server() -> Iterator[MockPs2FtpServer]:
    with MockPs2FtpServer() as instance:
        yield instance


@pytest.fixture
def service(server: MockPs2FtpServer, settings: Settings) -> Ps2FtpService:
    settings = settings.model_copy(update={"ps2_ip": "127.0.0.1"})
    client = Ps2FtpClient(
        "127.0.0.1",
        server.port,
        username=USERNAME,
        password=PASSWORD,
        connect_timeout=5,
        transfer_timeout=5,
        backoff_seconds=0,
    )
    return Ps2FtpService(settings, client=client)


def card(files: dict[str, bytes], slot: str) -> dict[str, bytes]:
    prefix = f"/mc/{slot[-1]}/"
    return {
        path.removeprefix(prefix): data
        for path, data in files.items()
        if path.startswith(prefix)
    }


@pytest.mark.parametrize("slot", ["mc0", "mc1"])
async def test_backup(service: Ps2FtpService, server: MockPs2FtpServer, slot: str):
    server.add_dir(f"/mc/{slot[-1]}/VAZIO")
    events: list[TransferProgress] = []

    backup = await service.backup_memory_card(slot, progress=events.append)

    expected = card(INITIAL_FILES, slot)
    manifest = json.loads((backup.path / "manifest.json").read_text(encoding="utf-8"))
    assert backup.path == service.backups_dir / "mc" / slot / backup.backup_id
    assert manifest["backup_id"] == backup.backup_id
    assert manifest["slot"] == slot
    assert manifest["created_at"] == backup.created_at
    assert manifest["ps2_ip"] == "127.0.0.1"
    assert manifest["total_files"] == len(expected)
    assert manifest["total_bytes"] == sum(map(len, expected.values()))
    assert {f["relative_path"]: (f["size"], f["sha256"]) for f in manifest["files"]} == {
        path: (len(data), hashlib.sha256(data).hexdigest()) for path, data in expected.items()
    }
    for path, data in expected.items():
        assert (backup.path / "files" / path).read_bytes() == data
    assert (backup.path / "files" / "VAZIO").is_dir()
    assert events[-1].files_done == events[-1].files_total == len(expected)
    assert events[-1].bytes_done == events[-1].bytes_total
    assert server.connections == 1
    assert not server.received("MLSD")


async def test_listing_is_newest_first_and_ignores_incomplete(service: Ps2FtpService):
    first = await service.backup_memory_card("mc0")
    second = await service.backup_memory_card("mc0")
    other = await service.backup_memory_card("mc1")
    (service.backups_dir / "mc" / "mc0" / "20990101T000000000000Z").mkdir()

    assert [b.backup_id for b in service.list_memory_card_backups("mc0")] == [
        second.backup_id,
        first.backup_id,
    ]
    assert [b.backup_id for b in service.list_memory_card_backups()] == [
        other.backup_id,
        second.backup_id,
        first.backup_id,
    ]
    assert list_backups(service.backups_dir / "nada") == []


@pytest.mark.parametrize("name", ["a:b", "CON", "nul.txt", "fim.", "a?b", "mx4sio"])
async def test_unsafe_remote_names_abort_the_backup(
    service: Ps2FtpService, server: MockPs2FtpServer, name: str
):
    server.add_file("/mc/0/OPL/bom", b"x")
    server.list_overrides["/mc/0/OPL"] = [f"-rw-rw-rw- 1 a b 1 Jan 1 12:00 {name}"]

    with pytest.raises((McBackupError, ForbiddenPs2PathError)):
        await service.backup_memory_card("mc0")

    assert not (service.backups_dir / "mc").exists()


async def test_traversal_name_from_the_server_aborts(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    server.files["/mc/0/OPL/..\\..\\escape"] = b"x"

    with pytest.raises(Ps2ListError):
        await service.backup_memory_card("mc0")

    assert not (service.backups_dir / "mc").exists()


async def test_case_collision_aborts(service: Ps2FtpService, server: MockPs2FtpServer):
    server.add_file("/mc/0/OPL/a", b"1")
    server.add_file("/mc/0/OPL/A", b"2")

    with pytest.raises(McBackupError, match="colidem"):
        await service.backup_memory_card("mc0")


async def test_truncated_download_discards_the_backup(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    server.list_overrides["/mc/0/OPL"] = ["-rw-rw-rw- 1 a b 999 Jan 1 12:00 conf_opl.cfg"]

    with pytest.raises(McBackupError, match="incompleto"):
        await service.backup_memory_card("mc0")

    assert list((service.backups_dir / "mc" / "mc0").iterdir()) == []


async def test_network_failure_discards_the_backup(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    server.inject("RETR", times=10, skip=1)

    with pytest.raises(Ps2ConnectionError, match="tentativa"):
        await service.backup_memory_card("mc0")

    assert list((service.backups_dir / "mc" / "mc0").iterdir()) == []


@pytest.mark.parametrize("confirm", [False, None, "yes", 1])
async def test_restore_requires_confirmation(
    service: Ps2FtpService, server: MockPs2FtpServer, confirm: object
):
    with pytest.raises(ConfirmationRequiredError):
        await service.restore_memory_card("mc0", "20240101T000000000000Z", confirm=confirm)

    assert server.connections == 0


async def test_full_restore(service: Ps2FtpService, server: MockPs2FtpServer):
    server.add_dir("/mc/0/VAZIO")
    backup = await service.backup_memory_card("mc0")
    for path in [p for p in server.files if p.startswith("/mc/0/")]:
        del server.files[path]
    server.dirs = {d for d in server.dirs if not d.startswith("/mc/0/")}
    server.files["/mc/0/extra"] = b"fica"
    events: list[TransferProgress] = []

    async def on_progress(progress: TransferProgress) -> None:
        events.append(progress)

    await service.restore_memory_card("mc0", backup.backup_id, confirm=True, progress=on_progress)

    assert card(server.files, "mc0") == {**card(INITIAL_FILES, "mc0"), "extra": b"fica"}
    assert "/mc/0/VAZIO" in server.dirs
    assert events[-1].operation == "restore"
    assert events[-1].files_done == backup.total_files
    assert server.max_concurrent_connections == 1


def edit_manifest(backup: McBackup, change) -> None:
    path = backup.path / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(json.dumps(manifest), encoding="utf-8")


def last_file(backup: McBackup) -> Path:
    return backup.path / "files" / backup.files[-1].relative_path


TAMPERING = {
    "conteudo": lambda b: last_file(b).write_bytes(bytes(b.files[-1].size)),
    "tamanho": lambda b: last_file(b).write_bytes(b"curto"),
    "ausente": lambda b: last_file(b).unlink(),
    "sem_manifesto": lambda b: (b.path / "manifest.json").unlink(),
    "json": lambda b: (b.path / "manifest.json").write_text("{", encoding="utf-8"),
    "traversal": lambda b: edit_manifest(
        b, lambda m: m["files"][0].update(relative_path="../../x")
    ),
    "mx4sio": lambda b: edit_manifest(
        b, lambda m: m["directories"].append("mx4sio")
    ),
    "absoluto": lambda b: edit_manifest(
        b, lambda m: m["files"][0].update(relative_path="C:/Windows/x")
    ),
    "totais": lambda b: edit_manifest(b, lambda m: m.update(total_bytes=1)),
    "slot": lambda b: edit_manifest(b, lambda m: m.update(slot="mc1")),
}


@pytest.mark.parametrize("tamper", TAMPERING)
async def test_tampered_backup_never_touches_the_card(
    service: Ps2FtpService, server: MockPs2FtpServer, tamper: str
):
    backup = await service.backup_memory_card("mc0")
    TAMPERING[tamper](backup)
    server.commands.clear()
    connections = server.connections

    with pytest.raises((BackupIntegrityError, BackupNotFoundError)):
        await service.restore_memory_card("mc0", backup.backup_id, confirm=True)

    assert server.commands == []
    assert server.connections == connections


@pytest.mark.parametrize("backup_id", ["../mc1", "..", "a/b", "20240101T000000000000Z/..", ""])
async def test_rejects_unsafe_backup_id(service: Ps2FtpService, backup_id: str):
    with pytest.raises(ValueError):
        await service.restore_memory_card("mc0", backup_id, confirm=True)


async def test_silently_truncated_upload_is_detected(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    backup = await service.backup_memory_card("mc0")
    server.inject("STOR", "truncate")

    with pytest.raises(McBackupError, match="interrompida"):
        await service.restore_memory_card("mc0", backup.backup_id, confirm=True)


async def test_backup_holds_the_connection_until_done(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    server.gate.clear()
    running = asyncio.create_task(service.backup_memory_card("mc0"))
    async with asyncio.timeout(5):
        while not server.received("RETR"):
            await asyncio.sleep(0.01)
        status = await service.get_status()  # não espera o backup
    other = asyncio.create_task(service.list_dir("/mc/1"))
    server.gate.set()
    await asyncio.gather(running, other)

    assert status.online
    assert server.max_concurrent_connections == 1
    assert server.connections == 2
