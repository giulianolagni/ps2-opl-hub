from ipaddress import IPv4Address
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import REPO_ROOT, NamingFormat, Settings, get_settings

ENV_EXAMPLE = REPO_ROOT / ".env.example"


def load(env_file: Path | None = None) -> Settings:
    """`Settings` sem ler o `.env` local."""
    return Settings(_env_file=env_file)


def test_defaults():
    settings = load()

    assert settings.web_host == "127.0.0.1"
    assert settings.web_port == 8000
    assert settings.inbox_dir == REPO_ROOT / "data" / "inbox"
    assert settings.smb_dir == REPO_ROOT / "data" / "PS2SMB"
    assert settings.backups_dir == REPO_ROOT / "data" / "backups"
    assert settings.ps2_ip is None
    assert settings.smb_password is None
    assert settings.naming_format is NamingFormat.MODERN
    assert settings.zso_auto_compress is False


def test_relative_paths_ignore_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PS2HUB_INBOX_DIR", "elsewhere")

    assert load().inbox_dir == REPO_ROOT / "elsewhere"


def test_reads_env_file(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"PS2HUB_WEB_PORT=9090\n"
        f"PS2HUB_INBOX_DIR={(tmp_path / 'entrada').as_posix()}\n"
        "PS2HUB_PS2_IP=192.0.2.10\n"
        "PS2HUB_SMB_PASSWORD=segredo-de-teste\n"
        "PS2HUB_NAMING_FORMAT=legacy\n"
        "PS2HUB_ZSO_AUTO_COMPRESS=true\n",
        encoding="utf-8",
    )

    settings = load(env_file)

    assert settings.web_port == 9090
    assert settings.inbox_dir == (tmp_path / "entrada").resolve()
    assert settings.ps2_ip == IPv4Address("192.0.2.10")
    assert settings.naming_format is NamingFormat.LEGACY
    assert settings.zso_auto_compress is True
    assert settings.smb_password.get_secret_value() == "segredo-de-teste"
    assert "segredo-de-teste" not in repr(settings)


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("PS2HUB_WEB_PORT", "70000"),
        ("PS2HUB_PS2_IP", "não-é-ip"),
        ("PS2HUB_NAMING_FORMAT", "outro"),
        ("PS2HUB_HTTP_TIMEOUT_SECONDS", "0"),
    ],
)
def test_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, variable: str, value: str):
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError):
        load()


def test_env_example_documents_every_setting():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    keys = {line.split("=", 1)[0] for line in lines if line and not line.startswith("#")}

    assert keys == {f"PS2HUB_{name.upper()}" for name in Settings.model_fields}


def test_env_example_matches_defaults():
    """Copiar o exemplo para `.env` não muda o comportamento."""
    assert load(ENV_EXAMPLE) == load()


def test_get_settings_is_cached():
    assert get_settings() is get_settings()
