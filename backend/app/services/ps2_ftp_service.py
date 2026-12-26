"""Fachada assíncrona das operações no PS2 via FTP.

Use **uma instância** por processo: o lock que garante a conexão única é dela.
"""

import inspect
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass

from app.config import Settings
from app.ps2 import mc_backup, opl_updater
from app.ps2.ftp_client import ProbeResult, Ps2Entry, Ps2FtpClient, Ps2FtpError, Ps2FtpSession
from app.ps2.mc_backup import McBackup, ProgressCallback, TransferProgress
from app.ps2.opl_updater import OplUpdateResult
from app.services.events import EventBus

logger = logging.getLogger(__name__)


class Ps2NotConfiguredError(Ps2FtpError):
    """`PS2HUB_PS2_IP` não foi definido."""


@dataclass(frozen=True)
class Ps2Status:
    configured: bool
    online: bool
    ip: str | None
    port: int
    latency_ms: float | None = None
    banner: str | None = None
    error: str | None = None


class Ps2BusyError(Ps2FtpError):
    """Há uma operação em andamento; o endereço do console não pode mudar agora."""


def _address(settings: Settings) -> tuple[object, ...]:
    return (
        settings.ps2_ip,
        settings.ps2_ftp_port,
        settings.ps2_ftp_username,
        settings.ps2_ftp_password,
    )


class Ps2FtpService:
    def __init__(
        self,
        settings: Settings,
        *,
        client: Ps2FtpClient | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.events = events
        self._configure(settings, client)

    def _configure(self, settings: Settings, client: Ps2FtpClient | None = None) -> None:
        self.settings = settings
        self.backups_dir = settings.backups_dir
        self.ip = str(settings.ps2_ip) if settings.ps2_ip is not None else None
        if client is None and self.ip is not None:
            password = settings.ps2_ftp_password
            client = Ps2FtpClient(
                self.ip,
                settings.ps2_ftp_port,
                username=settings.ps2_ftp_username,
                password=password.get_secret_value() if password else None,
                connect_timeout=settings.ftp_connect_timeout_seconds,
                transfer_timeout=settings.ftp_transfer_timeout_seconds,
            )
        self.client = client

    def check_reconfigure(self, settings: Settings) -> None:
        """Levanta `Ps2BusyError` se `reconfigure` não puder ser feito agora."""
        changed = _address(settings) != _address(self.settings)
        if changed and self.client is not None and self.client.busy:
            raise Ps2BusyError("o PS2 está em uso; tente de novo ao terminar a operação")

    def reconfigure(self, settings: Settings) -> None:
        """Aplica novas configurações mantendo a instância (e a conexão única)."""
        self.check_reconfigure(settings)
        if _address(settings) == _address(self.settings):
            self.settings = settings
        else:
            self._configure(settings)

    def _emit(self, operation: str, stage: str, **data: object) -> None:
        if self.events is not None:
            self.events.publish("ps2", {"operation": operation, "stage": stage, **data})

    @contextmanager
    def _tracked(self, operation: str, **data: object) -> Iterator[None]:
        self._emit(operation, "start", **data)
        try:
            yield
        except BaseException as exc:
            self._emit(operation, "error", error=str(exc) or type(exc).__name__, **data)
            raise
        self._emit(operation, "done", **data)

    def _progress(self, slot: str | int, extra: ProgressCallback | None) -> ProgressCallback:
        async def callback(progress: TransferProgress) -> None:
            data = asdict(progress)
            self._emit(data.pop("operation"), "progress", slot=str(slot), **data)
            if extra is not None:
                result = extra(progress)
                if inspect.isawaitable(result):
                    await result

        return callback

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[Ps2FtpSession]:
        if self.client is None:
            raise Ps2NotConfiguredError("PS2HUB_PS2_IP não configurado")
        async with self.client.session() as session:
            yield session

    async def get_status(self) -> Ps2Status:
        """Nunca lança exceção por causa do console desligado ou não configurado."""
        port = self.settings.ps2_ftp_port
        if self.client is None:
            return Ps2Status(False, False, None, port, error="PS2HUB_PS2_IP não configurado")
        try:
            probe = await self.client.probe_status()
        except Exception as exc:
            logger.warning("falha ao consultar o PS2: %s", exc)
            probe = ProbeResult(False, error=type(exc).__name__)
        return Ps2Status(
            True, probe.online, self.ip, port, probe.latency_ms, probe.banner, probe.error
        )

    async def list_dir(self, path: str) -> list[Ps2Entry]:
        async with self._session() as session:
            return await session.list_dir(path)

    # --- Memory Card ---

    async def backup_memory_card(
        self, slot: str | int, *, progress: ProgressCallback | None = None
    ) -> McBackup:
        with self._tracked("backup", slot=str(slot)):
            async with self._session() as session:
                return await mc_backup.backup_memory_card(
                    session,
                    slot,
                    self.backups_dir,
                    ps2_ip=self.ip,
                    progress=self._progress(slot, progress),
                )

    def list_memory_card_backups(self, slot: str | int | None = None) -> list[McBackup]:
        return mc_backup.list_backups(self.backups_dir, slot)

    async def restore_memory_card(
        self,
        slot: str | int,
        backup_id: str,
        *,
        confirm: bool = False,
        progress: ProgressCallback | None = None,
    ) -> McBackup:
        mc_backup.require_confirmation(confirm)  # antes de esperar pelo PS2
        with self._tracked("restore", slot=str(slot), backup_id=backup_id):
            async with self._session() as session:
                return await mc_backup.restore_memory_card(
                    session,
                    slot,
                    self.backups_dir,
                    backup_id,
                    confirm=confirm,
                    progress=self._progress(slot, progress),
                )

    # --- OPL ---

    async def update_opl_elf(
        self, elf_bytes: bytes, remote_path: str | None = None
    ) -> OplUpdateResult:
        opl_updater.validate_elf(elf_bytes)
        remote = remote_path or self.settings.ps2_opl_elf_path
        with self._tracked("opl_elf", path=remote):
            async with self._session() as session:
                return await opl_updater.update_opl_elf(
                    session,
                    elf_bytes,
                    remote_path=remote,
                    backups_dir=self.backups_dir,
                    ps2_ip=self.ip,
                )

    async def read_opl_config(self, remote_path: str | None = None) -> str:
        async with self._session() as session:
            return await opl_updater.read_opl_config(
                session, remote_path=remote_path or self.settings.ps2_opl_cfg_path
            )

    async def update_opl_config(
        self, content: str | bytes, remote_path: str | None = None
    ) -> OplUpdateResult:
        remote = remote_path or self.settings.ps2_opl_cfg_path
        with self._tracked("opl_config", path=remote):
            async with self._session() as session:
                return await opl_updater.update_opl_config(
                    session,
                    content,
                    remote_path=remote,
                    backups_dir=self.backups_dir,
                    ps2_ip=self.ip,
                )
