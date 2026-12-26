"""Configuração da aplicação, lida do ambiente e do arquivo `.env`."""

from enum import StrEnum
from functools import lru_cache
from ipaddress import IPv4Address
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.ps2.paths import validate_ps2_path

REPO_ROOT = Path(__file__).resolve().parents[2]


class NamingFormat(StrEnum):
    """Formato de nome dos jogos na biblioteca do OPL."""

    MODERN = "modern"
    LEGACY = "legacy"


class Settings(BaseSettings):
    """Variáveis `PS2HUB_*`. Ver `.env.example` para a documentação de cada uma."""

    model_config = SettingsConfigDict(
        env_prefix="PS2HUB_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        validate_default=True,
    )

    web_host: str = "127.0.0.1"
    web_port: int = Field(8000, ge=1, le=65535)

    inbox_dir: Path = Path("data/inbox")
    smb_dir: Path = Path("data/PS2SMB")
    backups_dir: Path = Path("data/backups")
    database_path: Path = Path("data/ps2hub.db")
    art_cache_dir: Path = Path("data/cache/art")
    metadata_cache_dir: Path = Path("data/cache/metadata")

    inbox_stability_seconds: float = Field(5.0, gt=0)
    archive_max_extracted_bytes: int = Field(10 * 1024**3, gt=0)

    smb_share_name: str = Field("PS2SMB", pattern=r"^[A-Za-z0-9_-]+$")
    smb_port: int = Field(445, ge=1, le=65535)
    smb_username: str | None = None
    smb_password: SecretStr | None = None

    ps2_ip: IPv4Address | None = None
    ps2_ftp_port: int = Field(21, ge=1, le=65535)
    ps2_ftp_username: str | None = None
    ps2_ftp_password: SecretStr | None = None
    ps2_opl_elf_path: str = "/mc/0/BOOT/OPNPS2LD.ELF"
    ps2_opl_cfg_path: str = "/mc/0/OPL/conf_opl.cfg"

    ftp_connect_timeout_seconds: float = Field(10.0, gt=0)
    ftp_transfer_timeout_seconds: float = Field(120.0, gt=0)
    http_timeout_seconds: float = Field(15.0, gt=0)

    naming_format: NamingFormat = NamingFormat.MODERN
    zso_auto_compress: bool = False

    smb_advertise_host: str | None = Field(None, pattern=r"^[A-Za-z0-9._:-]{1,253}$")
    """Endereço do servidor SMB mostrado na UI; vazio = IP local detectado."""
    mx4sio_mount_dir: Path | None = None
    runtime_settings_path: Path = Path("data/runtime_settings.json")
    upload_max_bytes: int = Field(10 * 1024**3, gt=0)

    steamgriddb_api_key: SecretStr | None = None
    igdb_client_id: str | None = None
    igdb_client_secret: SecretStr | None = None

    @field_validator("mx4sio_mount_dir")
    @classmethod
    def _require_absolute_mount(cls, value: Path | None) -> Path | None:
        """Um ponto de montagem relativo seria quase sempre um engano."""
        if value is not None and not value.expanduser().is_absolute():
            raise ValueError("mx4sio_mount_dir deve ser um caminho absoluto")
        return value.expanduser() if value is not None else None

    @field_validator("ps2_opl_elf_path", "ps2_opl_cfg_path")
    @classmethod
    def _validate_remote_path(cls, value: str) -> str:
        return validate_ps2_path(value, write=True)

    @field_validator(
        "inbox_dir", "smb_dir", "backups_dir", "database_path",
        "art_cache_dir", "metadata_cache_dir", "runtime_settings_path",
    )
    @classmethod
    def _anchor_to_repo_root(cls, value: Path) -> Path:
        """Resolve caminhos relativos a partir da raiz do repositório."""
        return (REPO_ROOT / value.expanduser()).resolve()


@lru_cache
def get_settings() -> Settings:
    """Instância única de `Settings` (use `get_settings.cache_clear()` para recarregar)."""
    return Settings()
