"""Backup versionado e restauração de Memory Cards.

Estrutura: `backups_dir/mc/<slot>/<backup_id>/{manifest.json, files/...}`.

A restauração grava por cima do que houver no cartão e **não apaga** arquivos que
não estejam no backup.
"""

import asyncio
import inspect
import json
import logging
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from app.ps2 import snapshots
from app.ps2.ftp_client import EntryType, Ps2FtpError, Ps2FtpSession
from app.ps2.paths import validate_ps2_path

logger = logging.getLogger(__name__)

SLOTS = ("mc0", "mc1")
FILES_DIR_NAME = "files"
# Limites contra listagens em laço e manifestos absurdos.
MAX_DEPTH = 16
MAX_ENTRIES = 20_000
MAX_TOTAL_BYTES = 512 * 1024 * 1024

_INVALID_CHARS = frozenset('<>:"/\\|?*')
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{prefix}{n}" for prefix in ("com", "lpt") for n in "0123456789¹²³"}
)


class McBackupError(Ps2FtpError):
    """Falha no backup ou na restauração de um Memory Card."""


class BackupNotFoundError(McBackupError):
    pass


class BackupIntegrityError(McBackupError):
    """Backup incompleto, adulterado ou com manifesto inválido."""


class ConfirmationRequiredError(McBackupError):
    """A restauração sobrescreve saves e exige `confirm=True`."""


@dataclass(frozen=True)
class BackupFile:
    relative_path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class McBackup:
    backup_id: str
    slot: str
    created_at: str
    ps2_ip: str
    total_files: int
    total_bytes: int
    files: tuple[BackupFile, ...]
    directories: tuple[str, ...]
    path: Path


@dataclass(frozen=True)
class TransferProgress:
    operation: str
    """`backup` ou `restore`."""
    current_path: str
    files_done: int
    files_total: int
    bytes_done: int
    bytes_total: int


ProgressCallback = Callable[[TransferProgress], Awaitable[None] | None]


def normalize_slot(slot: str | int) -> str:
    value = str(slot).lower()
    value = f"mc{value}" if value in ("0", "1") else value
    if value not in SLOTS:
        raise ValueError(f"slot de Memory Card inválido: {str(slot)[:10]!r}")
    return value


def _remote_root(slot: str) -> str:
    return f"/mc/{slot[-1]}"


def _remote_path(slot: str, relative: str) -> str:
    """Caminho remoto de um item; `relative` não pode mudar ao ser normalizado."""
    expected = f"{_remote_root(slot)}/{relative}"
    if validate_ps2_path(expected, write=True) != expected:
        raise McBackupError(f"caminho não canônico: {relative!r}")
    return expected


def _check_local_name(name: str) -> None:
    """Recusa nomes que o disco local não grava fielmente (regras do Windows)."""
    if (
        name in ("", ".", "..")
        or any(c in _INVALID_CHARS or ord(c) < 0x20 for c in name)
        or name[-1] in ". "
        or name.split(".")[0].rstrip(" ").lower() in _RESERVED_NAMES
    ):
        raise McBackupError(f"nome que não pode ser gravado no disco local: {name!r}")


def _local_path(files_dir: Path, relative: str) -> Path:
    parts = relative.split("/")
    for part in parts:
        _check_local_name(part)
    base = files_dir.resolve()
    target = base.joinpath(*parts).resolve()
    if target == base or not target.is_relative_to(base):
        raise McBackupError(f"caminho fora do backup: {relative!r}")
    return target


def _check_collisions(paths: list[str]) -> None:
    seen: dict[str, str] = {}
    for path in paths:
        other = seen.setdefault(path.casefold(), path)
        if other is not path:
            raise McBackupError(f"nomes que colidem no disco local: {other!r} e {path!r}")


async def _notify(callback: ProgressCallback | None, progress: TransferProgress) -> None:
    if callback is None:
        return
    try:
        result = callback(progress)
        if inspect.isawaitable(result):
            await result
    except Exception:
        logger.exception("callback de progresso falhou")


async def _walk(session: Ps2FtpSession, slot: str) -> tuple[list[str], list[tuple[str, int]]]:
    """Diretórios e `(arquivo, tamanho)` do cartão, relativos à raiz."""
    directories: list[str] = []
    files: list[tuple[str, int]] = []
    pending = [""]
    while pending:
        current = pending.pop(0)
        remote = f"{_remote_root(slot)}/{current}" if current else _remote_root(slot)
        for entry in await session.list_dir(remote):
            relative = f"{current}/{entry.name}" if current else entry.name
            _check_local_name(entry.name)
            _remote_path(slot, relative)
            if entry.type is EntryType.LINK:
                raise McBackupError(f"links não são suportados: {relative!r}")
            if entry.is_dir:
                if relative.count("/") >= MAX_DEPTH:
                    raise McBackupError(f"diretórios aninhados demais: {relative!r}")
                directories.append(relative)
                pending.append(relative)
            else:
                files.append((relative, entry.size))
            if len(directories) + len(files) > MAX_ENTRIES:
                raise McBackupError("itens demais no Memory Card")
    if sum(size for _, size in files) > MAX_TOTAL_BYTES:
        raise McBackupError("conteúdo maior que o limite de um Memory Card")
    _check_collisions(directories + [path for path, _ in files])
    return directories, files


def _hash_file(path: Path) -> str:
    return snapshots.sha256_hex(path.read_bytes())


async def backup_memory_card(
    session: Ps2FtpSession,
    slot: str | int,
    backups_dir: Path,
    *,
    ps2_ip: str,
    progress: ProgressCallback | None = None,
) -> McBackup:
    """Copia o cartão inteiro. Qualquer falha descarta o backup parcial."""
    slot = normalize_slot(slot)
    directories, listed = await _walk(session, slot)
    total_bytes = sum(size for _, size in listed)

    slot_dir = backups_dir.resolve() / "mc" / slot
    slot_dir.mkdir(parents=True, exist_ok=True)
    backup_id, created_at = snapshots.new_backup_id(slot_dir)
    staging = slot_dir / f"{snapshots.STAGING_PREFIX}{backup_id}"
    final = slot_dir / backup_id
    files_dir = staging / FILES_DIR_NAME
    try:
        files_dir.mkdir(parents=True)
        for directory in directories:
            _local_path(files_dir, directory).mkdir(parents=True, exist_ok=True)

        files: list[BackupFile] = []
        bytes_done = 0
        for relative, listed_size in listed:
            target = _local_path(files_dir, relative)
            size = await session.download_file(_remote_path(slot, relative), target)
            if size != listed_size:
                raise McBackupError(
                    f"download incompleto de {relative!r}: {size} de {listed_size} bytes"
                )
            digest = await asyncio.to_thread(_hash_file, target)
            files.append(BackupFile(relative, size, digest))
            bytes_done += size
            await _notify(
                progress,
                TransferProgress(
                    "backup", relative, len(files), len(listed), bytes_done, total_bytes
                ),
            )

        backup = McBackup(
            backup_id=backup_id,
            slot=slot,
            created_at=created_at,
            ps2_ip=ps2_ip,
            total_files=len(files),
            total_bytes=bytes_done,
            files=tuple(files),
            directories=tuple(directories),
            path=final,
        )
        manifest = {key: value for key, value in asdict(backup).items() if key != "path"}
        snapshots.write_manifest(staging, manifest)
        staging.rename(final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return backup


def _read_backup(directory: Path, slot: str, backup_id: str) -> McBackup:
    """Lê e valida o manifesto, que é tratado como conteúdo não confiável."""
    try:
        data = json.loads((directory / snapshots.MANIFEST_NAME).read_text(encoding="utf-8"))
        files = tuple(
            BackupFile(item["relative_path"], item["size"], item["sha256"])
            for item in data["files"]
        )
        backup = McBackup(
            backup_id=data["backup_id"],
            slot=data["slot"],
            created_at=data["created_at"],
            ps2_ip=data["ps2_ip"],
            total_files=data["total_files"],
            total_bytes=data["total_bytes"],
            files=files,
            directories=tuple(data["directories"]),
            path=directory,
        )
        if backup.backup_id != backup_id or backup.slot != slot:
            raise ValueError("ID ou slot diferente do da pasta")
        if not isinstance(backup.created_at, str) or not isinstance(backup.ps2_ip, str):
            raise ValueError("metadados com tipo errado")
        for item in files:
            if not isinstance(item.relative_path, str) or type(item.size) is not int:
                raise ValueError("item com tipo errado")
            if item.size < 0 or not re.fullmatch(r"[0-9a-f]{64}", item.sha256):
                raise ValueError("tamanho ou SHA-256 inválido")
        if backup.total_files != len(files) or backup.total_bytes != sum(f.size for f in files):
            raise ValueError("totais não conferem")
        if backup.total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("conteúdo grande demais")
        paths = [*backup.directories, *(f.relative_path for f in files)]
        if len(paths) > MAX_ENTRIES:
            raise ValueError("itens demais")
        for relative in paths:
            _local_path(directory / FILES_DIR_NAME, relative)
            _remote_path(slot, relative)
        _check_collisions(paths)
    except (OSError, KeyError, TypeError, ValueError, McBackupError) as exc:
        raise BackupIntegrityError(f"backup {backup_id} inválido: {exc}") from exc
    return backup


def load_backup(backups_dir: Path, slot: str | int, backup_id: str) -> McBackup:
    slot = normalize_slot(slot)
    if not snapshots.is_backup_id(backup_id):
        raise ValueError(f"backup_id inválido: {backup_id[:40]!r}")
    slot_dir = (backups_dir / "mc" / slot).resolve()
    directory = (slot_dir / backup_id).resolve()
    if directory.parent != slot_dir:
        raise ValueError(f"backup fora de {slot}/: {backup_id!r}")
    if not (directory / snapshots.MANIFEST_NAME).is_file():
        raise BackupNotFoundError(f"backup não encontrado: {slot}/{backup_id}")
    return _read_backup(directory, slot, backup_id)


def list_backups(backups_dir: Path, slot: str | int | None = None) -> list[McBackup]:
    """Backups completos, do mais recente ao mais antigo."""
    backups = []
    for name in SLOTS if slot is None else (normalize_slot(slot),):
        slot_dir = backups_dir / "mc" / name
        if not slot_dir.is_dir():
            continue
        for child in slot_dir.iterdir():
            if not snapshots.is_backup_id(child.name):
                continue
            try:
                backups.append(load_backup(backups_dir, name, child.name))
            except (McBackupError, ValueError) as exc:
                logger.warning("backup ignorado: %s", exc)
    backups.sort(key=lambda b: snapshots.backup_sort_key(b.backup_id), reverse=True)
    return backups


def _load_payloads(backup: McBackup) -> list[tuple[BackupFile, bytes]]:
    """Confere todos os arquivos e devolve o conteúdo já verificado."""
    files_dir = backup.path / FILES_DIR_NAME
    payloads = []
    for item in backup.files:
        source = _local_path(files_dir, item.relative_path)
        if not source.is_file():
            raise BackupIntegrityError(f"arquivo ausente no backup: {item.relative_path!r}")
        if source.stat().st_size != item.size:
            raise BackupIntegrityError(f"tamanho diferente: {item.relative_path!r}")
        data = source.read_bytes()
        if snapshots.sha256_hex(data) != item.sha256:
            raise BackupIntegrityError(f"SHA-256 não confere: {item.relative_path!r}")
        payloads.append((item, data))
    return payloads


def require_confirmation(confirm: bool) -> None:
    if confirm is not True:
        raise ConfirmationRequiredError(
            "a restauração sobrescreve os saves do Memory Card; envie confirm=True"
        )


async def restore_memory_card(
    session: Ps2FtpSession,
    slot: str | int,
    backups_dir: Path,
    backup_id: str,
    *,
    confirm: bool = False,
    progress: ProgressCallback | None = None,
) -> McBackup:
    """Envia um backup de volta ao mesmo slot, depois de conferir **todos** os arquivos."""
    require_confirmation(confirm)
    backup = load_backup(backups_dir, slot, backup_id)
    payloads = await asyncio.to_thread(_load_payloads, backup)

    # Inclui os pais dos arquivos, mesmo que o manifesto não os liste.
    directories = set(backup.directories)
    for item, _ in payloads:
        parts = item.relative_path.split("/")
        directories.update("/".join(parts[:depth]) for depth in range(1, len(parts)))
    for directory in sorted(directories, key=lambda d: (d.count("/"), d)):
        await session.ensure_dir(_remote_path(backup.slot, directory))

    bytes_done = 0
    for number, (item, data) in enumerate(payloads, start=1):
        remote = _remote_path(backup.slot, item.relative_path)
        await session.upload_bytes(remote, data)
        # O ps2ftpd responde sucesso mesmo se o envio for interrompido.
        sent = await session.file_size(remote)
        if sent != item.size:
            raise McBackupError(
                f"restauração interrompida em {item.relative_path!r}: o PS2 tem {sent} "
                f"de {item.size} bytes ({number - 1} arquivo(s) restaurado(s) antes)"
            )
        bytes_done += item.size
        await _notify(
            progress,
            TransferProgress(
                "restore",
                item.relative_path,
                number,
                len(payloads),
                bytes_done,
                backup.total_bytes,
            ),
        )
    return backup
