import socket

import httpx
import pytest

from app.main import create_app
from tests.fixtures.mock_ftp import PASSWORD, USERNAME, MockPs2FtpServer


async def get_status() -> dict:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/ps2/ftp/status")
    assert response.status_code == 200
    return response.json()


def configure(monkeypatch: pytest.MonkeyPatch, port: int, password: str = PASSWORD) -> None:
    monkeypatch.setenv("PS2HUB_PS2_IP", "127.0.0.1")
    monkeypatch.setenv("PS2HUB_PS2_FTP_PORT", str(port))
    monkeypatch.setenv("PS2HUB_PS2_FTP_USERNAME", USERNAME)
    monkeypatch.setenv("PS2HUB_PS2_FTP_PASSWORD", password)
    monkeypatch.setenv("PS2HUB_FTP_CONNECT_TIMEOUT_SECONDS", "1")


async def test_online(monkeypatch: pytest.MonkeyPatch):
    with MockPs2FtpServer() as server:
        configure(monkeypatch, server.port)

        status = await get_status()

    assert status.pop("latency_ms") >= 0
    assert status == {
        "configured": True,
        "online": True,
        "ip": "127.0.0.1",
        "port": server.port,
        "banner": "ps2ftpd ready.",
        "error": None,
    }


async def test_offline(monkeypatch: pytest.MonkeyPatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    configure(monkeypatch, port)

    status = await get_status()

    assert status["configured"] is True
    assert status["online"] is False
    assert status["latency_ms"] is None
    assert status["error"]


async def test_wrong_password_is_not_leaked(monkeypatch: pytest.MonkeyPatch):
    with MockPs2FtpServer() as server:
        configure(monkeypatch, server.port, "senha-secreta")

        status = await get_status()

    assert status["online"] is False
    assert "530" in status["error"]
    assert "senha-secreta" not in str(status)


async def test_not_configured():
    status = await get_status()

    assert status == {
        "configured": False,
        "online": False,
        "ip": None,
        "port": 21,
        "latency_ms": None,
        "banner": None,
        "error": "PS2HUB_PS2_IP não configurado",
    }
