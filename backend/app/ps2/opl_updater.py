"""Atualização do `OPNPS2LD.ELF` e do `conf_opl.cfg` com backup e rollback.

Antes de sobrescrever, a versão atual vai para `backups_dir/opl/<backup_id>/`.
Depois do envio, o arquivo é relido e comparado por SHA-256; se o envio ou a
conferência falhar, a versão anterior é reenviada (ou o arquivo parcial é apagado,
se não havia versão anterior).
"""

import logging
from dataclasses import dataclass
from pathlib import Path

from app.art.paths import write_atomic
from app.ps2 import snapshots
from app.ps2.ftp_client import (
    Ps2FtpError,
    Ps2FtpSession,
    Ps2NotFoundError,
    run_uncancellable,
)
from app.ps2.paths import validate_ps2_path

logger = logging.getLogger(__name__)

ELF_MAGIC = b"\x7fELF"
MAX_ELF_BYTES = 32 * 1024 * 1024
MAX_CONFIG_BYTES = 64 * 1024
# `surrogateescape` preserva bytes que não sejam UTF-8 ao ler e regravar.
CONFIG_ENCODING = "utf-8"
CONFIG_ERRORS = "surrogateescape"


class InvalidElfError(ValueError):
    """O conteúdo não é um executável ELF aceitável."""


class OplUpdateError(Ps2FtpError):
    """O envio falhou. `rollback_succeeded` diz se o PS2 voltou ao estado anterior."""

    def __init__(
        self,
        message: str,
        *,
        remote_path: str,
        rollback_succeeded: bool,
        backup_id: str | None = None,
        backup_path: Path | None = None,
    ) -> None:
        outcome = "rollback concluído" if rollback_succeeded else "ROLLBACK FALHOU"
        if not rollback_succeeded and backup_path is not None:
            outcome += f"; a versão anterior está em {backup_path}"
        super().__init__(f"{message} ({outcome})")
        self.remote_path = remote_path
        self.rollback_succeeded = rollback_succeeded
        self.backup_id = backup_id
        self.backup_path = backup_path


@dataclass(frozen=True)
class OplUpdateResult:
    remote_path: str
    size: int
    sha256: str
    backup_id: str | None
    """`None` quando o arquivo ainda não existia no PS2."""


def validate_elf(data: bytes) -> None:
    if len(data) > MAX_ELF_BYTES:
        raise InvalidElfError(f"ELF maior que {MAX_ELF_BYTES} bytes")
    if not data.startswith(ELF_MAGIC):
        raise InvalidElfError("o arquivo não é um executável ELF")


def _save_backup(
    backups_dir: Path, remote: str, data: bytes, ps2_ip: str
) -> tuple[str, Path]:
    root = backups_dir.resolve() / "opl"
    root.mkdir(parents=True, exist_ok=True)
    backup_id, created_at = snapshots.new_backup_id(root)
    directory = root / backup_id
    directory.mkdir()

    name = remote.rsplit("/", 1)[1]
    target = (directory / name).resolve()
    if target.parent != directory or target.name == snapshots.MANIFEST_NAME:
        raise ValueError(f"nome inválido para backup local: {name!r}")
    write_atomic(target, data)
    digest = snapshots.sha256_hex(data)
    if snapshots.sha256_hex(target.read_bytes()) != digest:
        raise OSError("o backup local não confere com o original")
    snapshots.write_manifest(
        directory,
        {
            "backup_id": backup_id,
            "created_at": created_at,
            "ps2_ip": ps2_ip,
            "remote_path": remote,
            "total_files": 1,
            "total_bytes": len(data),
            "files": [{"relative_path": name, "size": len(data), "sha256": digest}],
        },
    )
    return backup_id, target


async def _upload_verified(session: Ps2FtpSession, remote: str, data: bytes) -> None:
    await session.upload_bytes(remote, data)
    size = await session.file_size(remote)
    if size != len(data):
        raise Ps2FtpError(f"tamanho no PS2 não confere: {size} de {len(data)} bytes")
    sent = await session.download_bytes(remote, max_bytes=len(data))
    if snapshots.sha256_hex(sent) != snapshots.sha256_hex(data):
        raise Ps2FtpError("o conteúdo gravado no PS2 não confere (SHA-256)")


async def _rollback(session: Ps2FtpSession, remote: str, previous: bytes | None) -> bool:
    try:
        if previous is None:
            await session.delete(remote)
        else:
            await _upload_verified(session, remote, previous)
    except Exception as exc:
        logger.error("rollback de %s falhou: %s", remote, exc)
        return False
    return True


async def _replace_file(
    session: Ps2FtpSession,
    remote: str,
    data: bytes,
    *,
    backups_dir: Path,
    ps2_ip: str,
    max_previous_bytes: int,
) -> OplUpdateResult:
    entry = await session.stat(remote)  # falha em vez de supor que não existe
    previous = backup_id = backup_path = None
    if entry is None:
        await session.ensure_dir(remote.rsplit("/", 1)[0])
    elif entry.is_dir:
        raise Ps2FtpError(f"o destino é um diretório: {remote}")
    else:
        previous = await session.download_bytes(remote, max_bytes=max_previous_bytes)
        if len(previous) != entry.size:
            raise Ps2FtpError(
                f"download incompleto da versão atual ({len(previous)} de {entry.size} bytes); "
                "nada foi alterado"
            )
        backup_id, backup_path = _save_backup(backups_dir, remote, previous, ps2_ip)

    async def transfer() -> OplUpdateResult:
        try:
            await _upload_verified(session, remote, data)
        except Exception as exc:
            logger.warning("envio de %s falhou, revertendo: %s", remote, exc)
            raise OplUpdateError(
                f"falha ao enviar {remote}: {exc}",
                remote_path=remote,
                rollback_succeeded=await _rollback(session, remote, previous),
                backup_id=backup_id,
                backup_path=backup_path,
            ) from exc
        return OplUpdateResult(remote, len(data), snapshots.sha256_hex(data), backup_id)

    # Cancelar no meio deixaria um arquivo pela metade no Memory Card.
    return await run_uncancellable(transfer())


async def update_opl_elf(
    session: Ps2FtpSession,
    elf_bytes: bytes,
    *,
    remote_path: str,
    backups_dir: Path,
    ps2_ip: str,
) -> OplUpdateResult:
    validate_elf(elf_bytes)
    return await _replace_file(
        session,
        validate_ps2_path(remote_path, write=True),
        bytes(elf_bytes),
        backups_dir=backups_dir,
        ps2_ip=ps2_ip,
        max_previous_bytes=MAX_ELF_BYTES,
    )


async def read_opl_config(session: Ps2FtpSession, *, remote_path: str) -> str:
    remote = validate_ps2_path(remote_path, write=True)
    entry = await session.stat(remote)
    if entry is None or entry.is_dir:
        raise Ps2NotFoundError(f"configuração do OPL não encontrada: {remote}")
    data = await session.download_bytes(remote, max_bytes=MAX_CONFIG_BYTES)
    return data.decode(CONFIG_ENCODING, CONFIG_ERRORS)


async def update_opl_config(
    session: Ps2FtpSession,
    content: str | bytes,
    *,
    remote_path: str,
    backups_dir: Path,
    ps2_ip: str,
) -> OplUpdateResult:
    """Grava `content` byte a byte (as quebras de linha não são convertidas)."""
    data = (
        content.encode(CONFIG_ENCODING, CONFIG_ERRORS)
        if isinstance(content, str)
        else bytes(content)
    )
    if not data or len(data) > MAX_CONFIG_BYTES:
        raise ValueError(f"a configuração deve ter de 1 a {MAX_CONFIG_BYTES} bytes")
    return await _replace_file(
        session,
        validate_ps2_path(remote_path, write=True),
        data,
        backups_dir=backups_dir,
        ps2_ip=ps2_ip,
        max_previous_bytes=MAX_CONFIG_BYTES,
    )
