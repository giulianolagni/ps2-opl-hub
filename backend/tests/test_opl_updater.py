import asyncio
import hashlib
import json
from collections.abc import Iterator

import pytest

from app.config import Settings
from app.ps2.ftp_client import Ps2CommandError, Ps2FtpClient, Ps2NotFoundError
from app.ps2.opl_updater import MAX_ELF_BYTES, InvalidElfError, OplUpdateError
from app.ps2.paths import ForbiddenPs2PathError
from app.services.ps2_ftp_service import Ps2FtpService, Ps2NotConfiguredError
from tests.fixtures.mock_ftp import (
    ORIGINAL_CFG,
    ORIGINAL_ELF,
    PASSWORD,
    USERNAME,
    MockPs2FtpServer,
)

ELF = "/mc/0/BOOT/OPNPS2LD.ELF"
CFG = "/mc/0/OPL/conf_opl.cfg"
NEW_ELF = b"\x7fELF" + b"novo-opl" * 20_000
NEW_CFG = "last_played=0\r\nvmode=2\r\n"


@pytest.fixture
def server() -> Iterator[MockPs2FtpServer]:
    with MockPs2FtpServer() as instance:
        yield instance


@pytest.fixture
def service(server: MockPs2FtpServer, settings: Settings) -> Ps2FtpService:
    client = Ps2FtpClient(
        "127.0.0.1",
        server.port,
        username=USERNAME,
        password=PASSWORD,
        connect_timeout=5,
        transfer_timeout=5,
        backoff_seconds=0,
    )
    return Ps2FtpService(settings.model_copy(update={"ps2_ip": "127.0.0.1"}), client=client)


def saved_backups(service: Ps2FtpService) -> list[dict]:
    root = service.backups_dir / "opl"
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(root.glob("*/manifest.json"))
    ]


def assert_backup(service: Ps2FtpService, backup_id: str, name: str, content: bytes) -> None:
    directory = service.backups_dir / "opl" / backup_id
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    assert (directory / name).read_bytes() == content
    assert manifest["files"] == [
        {
            "relative_path": name,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
    ]


@pytest.mark.parametrize(
    "data",
    [b"", b"MZ\x90\x00", b"\x7fEL", b"\x7fELF" + bytes(MAX_ELF_BYTES)],
    ids=["vazio", "outro", "curto", "gigante"],
)
async def test_rejects_invalid_elf(
    service: Ps2FtpService, server: MockPs2FtpServer, data: bytes
):
    with pytest.raises(InvalidElfError):
        await service.update_opl_elf(data)

    assert server.connections == 0


async def test_updates_elf_with_backup(service: Ps2FtpService, server: MockPs2FtpServer):
    result = await service.update_opl_elf(NEW_ELF)

    assert server.files[ELF] == NEW_ELF
    assert result.remote_path == ELF
    assert result.size == len(NEW_ELF)
    assert result.sha256 == hashlib.sha256(NEW_ELF).hexdigest()
    assert_backup(service, result.backup_id, "OPNPS2LD.ELF", ORIGINAL_ELF)
    assert server.connections == 1


@pytest.mark.parametrize("kind", ["disconnect", "truncate"])
async def test_elf_rollback(service: Ps2FtpService, server: MockPs2FtpServer, kind: str):
    # Falha todas as tentativas do envio (ou o único envio "bem-sucedido"), não o rollback.
    server.inject("STOR", kind, times=3 if kind == "disconnect" else 1)

    with pytest.raises(OplUpdateError, match="rollback concluído") as failure:
        await service.update_opl_elf(NEW_ELF)

    assert failure.value.rollback_succeeded
    assert server.files[ELF] == ORIGINAL_ELF
    assert_backup(service, failure.value.backup_id, "OPNPS2LD.ELF", ORIGINAL_ELF)
    assert server.max_concurrent_connections == 1


async def test_reports_failed_rollback(service: Ps2FtpService, server: MockPs2FtpServer):
    server.inject("STOR", times=100)

    with pytest.raises(OplUpdateError, match="ROLLBACK FALHOU") as failure:
        await service.update_opl_elf(NEW_ELF)

    assert not failure.value.rollback_succeeded
    assert failure.value.backup_path.read_bytes() == ORIGINAL_ELF
    assert server.files[ELF] != ORIGINAL_ELF  # o mock realmente corrompeu o arquivo


async def test_wrong_content_is_detected(service: Ps2FtpService, server: MockPs2FtpServer):
    """Mesmo tamanho e conteúdo diferente: só a releitura por SHA-256 percebe."""
    original_upload = server.files

    class Corrupting(dict):
        corrupt = 1

        def __setitem__(self, key: str, value: bytes) -> None:
            if key == ELF and value == NEW_ELF and self.corrupt:
                self.corrupt -= 1
                value = value[:-1] + b"?"
            super().__setitem__(key, value)

    server.files = Corrupting(original_upload)

    with pytest.raises(OplUpdateError, match="SHA-256"):
        await service.update_opl_elf(NEW_ELF)

    assert server.files[ELF] == ORIGINAL_ELF


async def test_new_file_is_created_without_backup(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    result = await service.update_opl_elf(NEW_ELF, "mc1:/APPS/OPL/OPNPS2LD.ELF")

    assert result.backup_id is None
    assert server.files["/mc/1/APPS/OPL/OPNPS2LD.ELF"] == NEW_ELF
    assert saved_backups(service) == []


async def test_new_file_rollback_removes_the_partial(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    server.inject("STOR", times=3)

    with pytest.raises(OplUpdateError) as failure:
        await service.update_opl_elf(NEW_ELF, "/mc/1/OPNPS2LD.ELF")

    assert failure.value.rollback_succeeded
    assert failure.value.backup_id is None
    assert "/mc/1/OPNPS2LD.ELF" not in server.files


@pytest.mark.parametrize("command", ["LIST", "RETR"])
async def test_nothing_is_sent_without_a_backup(
    service: Ps2FtpService, server: MockPs2FtpServer, command: str
):
    server.inject(command, "reply", times=10, reply="500 Failed.")

    with pytest.raises(Ps2CommandError):
        await service.update_opl_elf(NEW_ELF)

    assert not server.received("STOR")
    assert server.files[ELF] == ORIGINAL_ELF


async def test_cancellation_does_not_leave_a_partial_file(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    server.gated = {"STOR"}
    server.gate.clear()
    task = asyncio.create_task(service.update_opl_elf(NEW_ELF))
    async with asyncio.timeout(5):
        while not server.received("STOR"):
            await asyncio.sleep(0.005)
    task.cancel()
    await asyncio.sleep(0.05)
    assert not task.done()
    server.gate.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert server.files[ELF] == NEW_ELF


async def test_config_read_update_and_backup(
    service: Ps2FtpService, server: MockPs2FtpServer
):
    assert await service.read_opl_config() == ORIGINAL_CFG.decode("utf-8")

    result = await service.update_opl_config(NEW_CFG)

    assert server.files[CFG] == NEW_CFG.encode("utf-8")  # CRLF preservado
    assert await service.read_opl_config() == NEW_CFG
    assert_backup(service, result.backup_id, "conf_opl.cfg", ORIGINAL_CFG)


async def test_config_keeps_non_utf8_bytes(service: Ps2FtpService, server: MockPs2FtpServer):
    server.files[CFG] = b"name=\xff\xfe\r\n"

    await service.update_opl_config(await service.read_opl_config())

    assert server.files[CFG] == b"name=\xff\xfe\r\n"


async def test_config_rollback(service: Ps2FtpService, server: MockPs2FtpServer):
    server.inject("STOR", times=3, path=CFG)

    with pytest.raises(OplUpdateError) as failure:
        await service.update_opl_config(NEW_CFG)

    assert failure.value.rollback_succeeded
    assert server.files[CFG] == ORIGINAL_CFG
    assert_backup(service, failure.value.backup_id, "conf_opl.cfg", ORIGINAL_CFG)


async def test_config_guards(service: Ps2FtpService, server: MockPs2FtpServer):
    with pytest.raises(ValueError):
        await service.update_opl_config("")
    with pytest.raises(ForbiddenPs2PathError):
        await service.update_opl_config(NEW_CFG, "/mx4sio/conf_opl.cfg")
    with pytest.raises(Ps2NotFoundError):
        await service.read_opl_config("/mc/1/OPL/conf_opl.cfg")

    assert server.files[CFG] == ORIGINAL_CFG


async def test_not_configured(settings: Settings):
    service = Ps2FtpService(settings)

    with pytest.raises(Ps2NotConfiguredError):
        await service.update_opl_elf(NEW_ELF)
    with pytest.raises(Ps2NotConfiguredError):
        await service.backup_memory_card("mc0")


@pytest.mark.parametrize("path", ["/mx4sio/OPNPS2LD.ELF", "/mc/0/../x", "/mc/0"])
def test_settings_reject_unsafe_opl_paths(path: str):
    with pytest.raises(ValueError):
        Settings(ps2_opl_elf_path=path)
