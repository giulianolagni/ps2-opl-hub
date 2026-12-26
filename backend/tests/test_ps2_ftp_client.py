import asyncio
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.ps2.ftp_client import (
    EntryType,
    Ps2CommandError,
    Ps2ConnectionError,
    Ps2FtpClient,
    Ps2ListError,
    Ps2LocalError,
    Ps2NotFoundError,
    parse_list,
)
from app.ps2.paths import ForbiddenPs2PathError, Ps2PathError, validate_ps2_path
from tests.fixtures.mock_ftp import INITIAL_FILES, PASSWORD, USERNAME, MockPs2FtpServer

SAVE = "/mc/0/BESLES-50001/save.dat"


@pytest.fixture
def server() -> Iterator[MockPs2FtpServer]:
    with MockPs2FtpServer() as instance:
        yield instance


def make_client(server: MockPs2FtpServer, **options: object) -> Ps2FtpClient:
    options = {
        "username": USERNAME,
        "password": PASSWORD,
        "connect_timeout": 5,
        "transfer_timeout": 5,
        "backoff_seconds": 0,
        **options,
    }
    return Ps2FtpClient("127.0.0.1", server.port, **options)


@pytest.fixture
def client(server: MockPs2FtpServer) -> Ps2FtpClient:
    return make_client(server)


# --- caminhos ---


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("mc0", "/mc/0"),
        ("mc1:", "/mc/1"),
        ("MC0:/OPL/conf_opl.cfg", "/mc/0/OPL/conf_opl.cfg"),
        ("mc0:OPL", "/mc/0/OPL"),
        ("/mc0/BOOT/", "/mc/0/BOOT"),
        ("mc/0/./BOOT", "/mc/0/BOOT"),
        ("\\mc\\1\\\\SAVE", "/mc/1/SAVE"),
        ("/hdd/0/__common", "/hdd/0/__common"),
        ("pfs0:/APPS", "/pfs/0/APPS"),
        ("/mc/0/Nome com espaço", "/mc/0/Nome com espaço"),
        ("/mc/0/APPS/mx4sio_bd.irx", "/mc/0/APPS/mx4sio_bd.irx"),
        ("/", "/"),
    ],
)
def test_normalizes_paths(path: str, expected: str):
    assert validate_ps2_path(path) == expected


@pytest.mark.parametrize(
    "path",
    [
        "mx4sio",
        "/mx4sio",
        "mx4sio:",
        "MX4SIO:/DVD",
        "/Mx4Sio/DVD/jogo.iso",
        "mx4sio0:/x",
        "/mx4sio. /DVD",
        "/bdm",
        "bdm0:/DVD",
        "/BDM/0",
        "mass:/DVD",
        "/mass0",
        "/mc/0/mx4sio",
        "/mc/0/../../mx4sio",
        "\\mx4sio\\DVD",
    ],
)
def test_blocks_mx4sio(path: str):
    with pytest.raises(ForbiddenPs2PathError, match="IOP"):
        validate_ps2_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "",
        "relativo/arquivo",
        "/etc/passwd",
        "/mc/0/../1",
        "/mc/0/a\r\nDELE /mc/0/b",
        "/mc/0/a\nb",
        "/mc/0/a\x00b",
        "/mc/0/a\tb",
        "/mc/0/a\x7f",
        "/mc/2/x",
        "/mc/0:/x",
        "/mc/0/a:b",
        "/hdd/x/y",
        "/mc/0/€",
        "/mc/0/" + "a" * 300,
    ],
)
def test_rejects_invalid_paths(path: str):
    with pytest.raises(Ps2PathError):
        validate_ps2_path(path)


@pytest.mark.parametrize("path", ["/", "/mc", "/mc/0", "mc0:"])
def test_device_roots_are_read_only(path: str):
    with pytest.raises(Ps2PathError):
        validate_ps2_path(path, write=True)


# --- LIST ---


def test_parses_listing_formats():
    entries = parse_list(
        [
            "total 3",
            "drwxr-xr-x   1 ps2      ps2             0 Jan  5 12:00 .",
            "drwxr-xr-x   1 ps2      ps2             0 Jan  5 12:00 BOOT",
            "-rw-r--r--   1 ps2      ps2          1234 Dec 31  2004  nome com  espaços",
            "-rw-rw-rw- 77 Feb  1 00:00 enxuto.bin",
            "drwxrwxrwx   1 ps2      ps2             0 Jan  0  0 sem data",
            "01-02-04  12:00PM       <DIR>          DOSDIR",
            "01-02-04  12:00PM                  42 dos.txt",
            "",
        ]
    )

    assert [(e.name, e.type, e.size) for e in entries] == [
        ("BOOT", EntryType.DIRECTORY, 0),
        (" nome com  espaços", EntryType.FILE, 1234),
        ("enxuto.bin", EntryType.FILE, 77),
        ("sem data", EntryType.DIRECTORY, 0),
        ("DOSDIR", EntryType.DIRECTORY, 0),
        ("dos.txt", EntryType.FILE, 42),
    ]


@pytest.mark.parametrize(
    "line",
    ["lixo", "-rw-r--r-- 1 ps2 ps2 10 Xyz 1 12:00 a", "-rw-r--r-- 1 a b 1 Jan 1 12:00 ../x"],
)
def test_unknown_listing_line_is_an_error(line: str):
    with pytest.raises(Ps2ListError):
        parse_list([line])


async def test_list_dir(client: Ps2FtpClient, server: MockPs2FtpServer):
    entries = await client.list_dir("mc0")

    assert {(e.name, e.is_dir) for e in entries} == {
        ("BESLES-50001", True),
        ("BOOT", True),
        ("OPL", True),
    }
    assert not server.received("MLSD")


async def test_root_listing_hides_mx4sio(client: Ps2FtpClient, server: MockPs2FtpServer):
    assert [e.name for e in await client.list_dir("/")] == ["mc"]
    assert not any("mx4sio" in line.lower() for line in server.commands)


async def test_falls_back_to_nlst(client: Ps2FtpClient, server: MockPs2FtpServer):
    server.list_overrides["/mc/0"] = ["formato desconhecido"]

    entries = await client.list_dir("/mc/0")

    assert {(e.name, e.is_dir) for e in entries} == {
        ("BESLES-50001", True),
        ("BOOT", True),
        ("OPL", True),
    }
    assert server.received("NLST")
    assert not server.received("MLSD")


# --- operações ---


async def test_blocked_paths_never_reach_the_server(
    client: Ps2FtpClient, server: MockPs2FtpServer
):
    for operation in (
        client.list_dir("/mx4sio"),
        client.download_bytes("mx4sio:/DVD/jogo.iso"),
        client.upload_bytes("/mx4sio/x", b"x"),
        client.ensure_dir("/bdm/0/x"),
        client.delete("/mx4sio/DVD/jogo.iso"),
        client.file_size("/mx4sio/DVD/jogo.iso"),
        client.exists("/mc/0/a\r\nDELE " + SAVE),
        client.upload_bytes("/mc/0/../x", b"x"),
    ):
        with pytest.raises(Ps2PathError):
            await operation

    assert server.commands == []
    assert server.connections == 0


async def test_transfers_round_trip(client: Ps2FtpClient, server: MockPs2FtpServer, tmp_path: Path):
    payload = bytes(range(256)) * 1000
    source = tmp_path / "origem.bin"
    source.write_bytes(payload)

    await client.ensure_dir("/mc/0/NOVO/SUB")
    await client.ensure_dir("/mc/0/NOVO/SUB")  # repetir não falha
    await client.upload_file("/mc/0/NOVO/SUB/a.bin", source)

    assert server.files["/mc/0/NOVO/SUB/a.bin"] == payload
    assert await client.download_bytes("/mc/0/NOVO/SUB/a.bin") == payload
    assert await client.download_file("/mc/0/NOVO/SUB/a.bin", tmp_path / "out") == len(payload)
    assert (tmp_path / "out").read_bytes() == payload
    assert await client.file_size("/mc/0/NOVO/SUB/a.bin") == len(payload)
    assert "TYPE I" in server.commands
    assert server.received("PASV")
    assert not server.received("TYPE A")
    assert not any(line.startswith(("MKD /mc ", "MKD /mc/0 ")) for line in server.commands)

    await client.delete("/mc/0/NOVO/SUB/a.bin")
    await client.delete("/mc/0/NOVO/SUB/a.bin")
    assert not await client.exists("/mc/0/NOVO/SUB/a.bin")


async def test_ensure_dir_over_a_file_fails(client: Ps2FtpClient):
    with pytest.raises(Ps2CommandError):
        await client.ensure_dir(SAVE)


async def test_exists_and_missing_files(client: Ps2FtpClient):
    assert await client.exists(SAVE)
    assert not await client.exists("/mc/0/nada")
    assert not await client.exists("/mc/0/nada/mais/fundo")
    with pytest.raises(Ps2NotFoundError):
        await client.file_size("/mc/0/nada")


async def test_exists_does_not_hide_failures(client: Ps2FtpClient, server: MockPs2FtpServer):
    server.inject("LIST", "reply", times=10, reply="500 Unable to open directory.")

    with pytest.raises(Ps2CommandError):
        await client.exists(SAVE)


async def test_file_size_without_size_command():
    with MockPs2FtpServer(size_supported=False) as server:
        client = make_client(server)

        assert await client.file_size(SAVE) == len(INITIAL_FILES[SAVE])
        with pytest.raises(Ps2NotFoundError):
            await client.file_size("/mc/0/nada")


async def test_local_errors_are_not_retried(
    client: Ps2FtpClient, server: MockPs2FtpServer, tmp_path: Path
):
    with pytest.raises(Ps2LocalError):
        await client.upload_file("/mc/0/OPL/x", tmp_path / "inexistente")

    assert server.connections == 1


# --- conexão única, retry e cancelamento ---


async def test_concurrent_operations_use_one_connection_at_a_time():
    with MockPs2FtpServer(command_delay=0.005) as server:
        client = make_client(server)

        results = await asyncio.gather(
            client.list_dir("/mc/0"),
            client.download_bytes(SAVE),
            client.upload_bytes("/mc/0/OPL/a", b"a"),
            client.probe_status(),
            client.download_bytes("/mc/1/BASLUS-20312/save.bin"),
            client.ensure_dir("/mc/1/X"),
            client.probe_status(),
        )

    assert results[1] == INITIAL_FILES[SAVE]
    assert server.connections >= 5
    assert server.max_concurrent_connections == 1


async def test_concurrent_use_of_one_session(client: Ps2FtpClient, server: MockPs2FtpServer):
    async with client.session() as session:
        await asyncio.gather(*(session.download_bytes(SAVE) for _ in range(5)))

    assert server.connections == 1


async def test_session_is_not_reentrant_and_closes(client: Ps2FtpClient):
    async with client.session() as session:
        with pytest.raises(RuntimeError):
            await client.list_dir("/mc/0")

    with pytest.raises(RuntimeError):
        await session.list_dir("/mc/0")


@pytest.mark.parametrize(
    ("command", "kind"), [("RETR", "disconnect"), ("RETR", "reply"), ("PASV", "disconnect")]
)
async def test_retries_transient_failures(
    client: Ps2FtpClient, server: MockPs2FtpServer, command: str, kind: str
):
    server.inject(command, kind, times=2)

    assert await client.download_bytes(SAVE) == INITIAL_FILES[SAVE]
    assert server.connections == 3
    assert server.max_concurrent_connections == 1


async def test_retries_interrupted_upload(client: Ps2FtpClient, server: MockPs2FtpServer):
    server.inject("STOR", "disconnect")

    await client.upload_bytes("/mc/0/OPL/a", b"x" * 100_000)

    assert server.files["/mc/0/OPL/a"] == b"x" * 100_000


async def test_gives_up_after_max_attempts(client: Ps2FtpClient, server: MockPs2FtpServer):
    server.inject("RETR", times=10)

    with pytest.raises(Ps2ConnectionError, match="3 tentativa"):
        await client.download_bytes(SAVE)

    assert server.connections == 3


async def test_permanent_errors_are_not_retried(
    client: Ps2FtpClient, server: MockPs2FtpServer
):
    with pytest.raises(Ps2CommandError):
        await client.download_bytes("/mc/0/nada")

    assert len(server.received("RETR")) == 1


async def test_wrong_password(server: MockPs2FtpServer):
    client = make_client(server, password="errada")

    with pytest.raises(Ps2CommandError, match="530"):
        await client.list_dir("/mc/0")

    assert server.connections == 1


async def test_anonymous_login_is_the_default():
    with MockPs2FtpServer(anonymous=True) as server:
        client = Ps2FtpClient("127.0.0.1", server.port, connect_timeout=5, transfer_timeout=5)

        assert (await client.probe_status()).online
        assert await client.list_dir("/mc/1")

    assert "USER anonymous" in server.commands
    assert not server.received("PASS")


async def test_cancellation_keeps_the_lock_until_the_thread_ends(
    client: Ps2FtpClient, server: MockPs2FtpServer
):
    server.gate.clear()
    first = asyncio.create_task(client.download_bytes(SAVE))
    async with asyncio.timeout(5):
        while not server.received("RETR"):
            await asyncio.sleep(0.01)

    first.cancel()
    second = asyncio.create_task(client.download_bytes(SAVE))
    await asyncio.sleep(0.1)
    first.cancel()  # um segundo cancelamento também não solta o lock
    await asyncio.sleep(0.1)
    assert not first.done() and not second.done()
    assert server.connections == 1

    server.gate.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second == INITIAL_FILES[SAVE]
    assert server.max_concurrent_connections == 1


# --- status ---


async def test_probe(client: Ps2FtpClient):
    result = await client.probe_status()

    assert result.online
    assert result.banner == "ps2ftpd ready."
    assert result.latency_ms >= 0
    assert result.error is None


async def test_probe_offline():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    client = Ps2FtpClient("127.0.0.1", port, connect_timeout=1)

    result = await client.probe_status()

    assert not result.online
    assert result.error


async def test_probe_does_not_wait_for_a_busy_session(
    client: Ps2FtpClient, server: MockPs2FtpServer
):
    async with client.session() as session:
        await session.list_dir("/mc/0")
        async with asyncio.timeout(1):
            result = await client.probe_status()

    assert result.online
    assert server.connections == 1
