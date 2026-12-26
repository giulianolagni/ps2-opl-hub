"""Sincronização da biblioteca com o cartão SD usado no MX4SIO.

O cartão só é aceito se tiver o arquivo marcador `.mx4sio-sync.json` (um objeto
JSON) na raiz: sem ele nada é escrito. Antes de qualquer escrita, os Memory Cards
virtuais (`VMC/*.bin`) são copiados para `backups_dir/vmc/<backup_id>/`.

A sincronização é feita no computador, com o cartão montado nele. O acesso ao
MX4SIO pelo FTP do console continua proibido (ver `app.ps2.paths`).
"""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from app.art.image_processor import list_game_art
from app.art.paths import validate_game_id
from app.config import REPO_ROOT, Settings
from app.core.files import CHUNK_SIZE
from app.core.library import ensure_opl_directories
from app.db.database import Database
from app.db.models import Game
from app.ps2 import snapshots
from app.services.events import EventBus

logger = logging.getLogger(__name__)

MARKER_NAME = ".mx4sio-sync.json"
VMC_DIR_NAME = "VMC"
MEDIA_DIRS = ("CD", "DVD")
IMAGE_SUFFIXES = (".iso", ".zso")
FAT32_MAX_FILE_BYTES = 4 * 1024**3 - 1
_MAX_MARKER_BYTES = 64 * 1024


class Mx4sioError(Exception):
    """Falha na sincronização do MX4SIO."""


class MissingMx4sioMarkerError(Mx4sioError):
    """O diretório não tem um `.mx4sio-sync.json` válido: nada pode ser escrito."""


class ForbiddenMountError(Mx4sioError):
    """Diretório que não pode ser usado como cartão."""


class InvalidMountError(Mx4sioError):
    """Caminho de montagem ausente, relativo, com `..` ou que não é um diretório."""


class UnknownGameError(Mx4sioError):
    """ID de jogo que não existe no catálogo."""


@dataclass(frozen=True)
class CardGame:
    name: str
    media: str
    size_bytes: int


@dataclass(frozen=True)
class CardStatus:
    mount_path: str | None
    mounted: bool
    marker_found: bool
    free_bytes: int | None = None
    total_bytes: int | None = None
    games: tuple[CardGame, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class SyncResult:
    vmc_backup_id: str | None
    """`None` quando o cartão não tinha nenhum `VMC/*.bin`."""
    copied_files: tuple[str, ...]
    skipped_files: tuple[str, ...]
    bytes_copied: int
    logs: tuple[str, ...]


@dataclass(frozen=True)
class VmcBackupFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class VmcBackup:
    backup_id: str
    created_at: str
    mount_path: str
    total_files: int
    total_bytes: int
    files: tuple[VmcBackupFile, ...]


@dataclass(frozen=True)
class _Item:
    source: Path
    relative: str
    compare_content: bool
    """Arquivos pequenos (ART/CFG) são comparados byte a byte; imagens, por tamanho."""


def _inside(path: Path, base: Path) -> bool:
    return path == base or path.is_relative_to(base)


def _hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _same_content(source: Path, destination: Path, compare_content: bool) -> bool:
    if not destination.is_file() or source.stat().st_size != destination.stat().st_size:
        return False
    return not compare_content or _hash(source) == _hash(destination)


def _copy_atomic(source: Path, destination: Path) -> int:
    """Copia por um `.part`, para o OPL nunca ver um arquivo pela metade."""
    partial = destination.with_name(f".{uuid.uuid4().hex}.part")
    try:
        with source.open("rb") as reader, partial.open("xb") as writer:
            shutil.copyfileobj(reader, writer, CHUNK_SIZE)
            writer.flush()
            os.fsync(writer.fileno())  # o cartão costuma ser removido logo depois
        size = partial.stat().st_size
        if size != source.stat().st_size:
            raise OSError(f"cópia incompleta de {source.name}")
        os.replace(partial, destination)
    finally:
        partial.unlink(missing_ok=True)
    return size


class Mx4sioSyncService:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        events: EventBus | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.events = events
        self._lock = asyncio.Lock()

    # --- validação do cartão ---

    def resolve_mount(self, mount_path: str | Path | None = None) -> Path:
        """Diretório do cartão, resolvido e fora das áreas proibidas.

        Sem `mount_path`, usa `mx4sio_mount_dir`.
        """
        raw = mount_path if mount_path is not None else self.settings.mx4sio_mount_dir
        if raw is None or not str(raw).strip():
            raise InvalidMountError(
                "informe mount_path ou configure PS2HUB_MX4SIO_MOUNT_DIR"
            )
        path = Path(raw)
        # Só consultar um caminho UNC já abre uma conexão SMB (e envia credenciais).
        if path.drive.startswith("\\\\") or str(raw).startswith(("\\\\", "//")):
            raise InvalidMountError("caminhos de rede ou de dispositivo não são aceitos")
        if "\0" in str(raw) or not path.is_absolute() or ".." in path.parts:
            raise InvalidMountError("o caminho do cartão deve ser absoluto e sem '..'")
        try:
            mount = path.resolve()
            is_dir = mount.is_dir()
        except OSError as exc:
            raise InvalidMountError(f"caminho inacessível: {exc}") from exc
        if not is_dir:
            raise InvalidMountError(f"o cartão não está montado em {path}")
        self._check_allowed(mount)
        return mount

    def _check_allowed(self, mount: Path) -> None:
        protected = (
            self.settings.smb_dir,
            self.settings.inbox_dir,
            self.settings.backups_dir,
            self.settings.database_path.parent,
        )
        for directory in protected:
            directory = directory.resolve()
            if _inside(mount, directory) or _inside(directory, mount):
                raise ForbiddenMountError("o cartão não pode conter nem estar em dados do hub")
        if mount == Path(mount.anchor) and mount.anchor == "/":
            raise ForbiddenMountError("a raiz do sistema não é um cartão")
        system = [Path(p) for p in ("/bin", "/boot", "/dev", "/etc", "/proc", "/sys", "/usr")]
        system += [Path(os.environ[n]) for n in ("SystemRoot", "ProgramFiles") if n in os.environ]
        if any(_inside(mount, directory.resolve()) for directory in system):
            raise ForbiddenMountError("diretório do sistema não pode ser usado como cartão")
        if _inside(REPO_ROOT, mount) or mount == Path.home().resolve():
            raise ForbiddenMountError("diretório não permitido como cartão")

    @staticmethod
    def require_marker(mount: Path) -> None:
        marker = mount / MARKER_NAME
        try:
            if marker.is_symlink() or not marker.is_file():
                raise MissingMx4sioMarkerError(
                    f"{MARKER_NAME} não encontrado na raiz do cartão; nada foi escrito"
                )
            if marker.stat().st_size > _MAX_MARKER_BYTES:
                raise ValueError("grande demais")
            if not isinstance(json.loads(marker.read_text(encoding="utf-8-sig")), dict):
                raise ValueError("esperado um objeto JSON")
        except (OSError, ValueError, RecursionError) as exc:
            raise MissingMx4sioMarkerError(
                f"{MARKER_NAME} inválido ({type(exc).__name__}); nada foi escrito"
            ) from exc

    @staticmethod
    def _target(mount: Path, relative: str) -> Path:
        """Destino no cartão; um link dentro dele não pode levar para fora."""
        target = mount / relative
        if target.is_symlink() or not target.parent.resolve().is_relative_to(mount):
            raise ForbiddenMountError(f"destino fora do cartão: {relative}")
        return target

    # --- consulta ---

    async def get_status(self, mount_path: str | Path | None = None) -> CardStatus:
        """Caminho inválido ou proibido levanta exceção; cartão ausente, não."""
        if mount_path is None and self.settings.mx4sio_mount_dir is None:
            return CardStatus(None, False, False, error="nenhum cartão configurado")
        try:
            mount = self.resolve_mount(mount_path)
        except InvalidMountError as exc:
            if mount_path is not None:
                raise
            return CardStatus(str(self.settings.mx4sio_mount_dir), False, False, error=str(exc))
        try:
            return await asyncio.to_thread(self._inspect, mount)
        except OSError as exc:
            raise Mx4sioError(f"falha ao ler o cartão: {exc}") from exc

    def _inspect(self, mount: Path) -> CardStatus:
        error = None
        try:
            self.require_marker(mount)
        except MissingMx4sioMarkerError as exc:
            error = str(exc)
        usage = shutil.disk_usage(mount)
        games: list[CardGame] = []
        for media in MEDIA_DIRS:
            folder = mount / media
            if error is not None or not folder.is_dir():
                continue  # sem marcador, o conteúdo do diretório não é exposto
            games += [
                CardGame(file.name, media, file.stat().st_size)
                for file in sorted(folder.iterdir())
                if file.suffix.lower() in IMAGE_SUFFIXES
                and not file.name.startswith(".")
                and file.is_file()
            ]
        return CardStatus(
            str(mount), True, error is None, usage.free, usage.total, tuple(games), error
        )

    def list_vmc_backups(self) -> list[VmcBackup]:
        """Backups completos, do mais recente ao mais antigo."""
        root = self.settings.backups_dir / "vmc"
        if not root.is_dir():
            return []
        backups = []
        for directory in root.iterdir():
            if not snapshots.is_backup_id(directory.name):
                continue
            try:
                data = json.loads(
                    (directory / snapshots.MANIFEST_NAME).read_text(encoding="utf-8")
                )
                files = tuple(VmcBackupFile(**item) for item in data.pop("files"))
                backups.append(VmcBackup(files=files, **data))
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                logger.warning("backup de VMC ignorado %s: %s", directory.name, exc)
        backups.sort(key=lambda b: snapshots.backup_sort_key(b.backup_id), reverse=True)
        return backups

    # --- backup e sincronização ---

    def _backup_vmc(self, mount: Path) -> str | None:
        folder = mount / VMC_DIR_NAME
        if not folder.is_dir():
            return None
        cards = sorted(
            file for file in folder.iterdir()
            if file.suffix.lower() == ".bin" and file.is_file()
        )
        if not cards:
            return None

        root = self.settings.backups_dir.resolve() / "vmc"
        root.mkdir(parents=True, exist_ok=True)
        backup_id, created_at = snapshots.new_backup_id(root)
        staging = root / f"{snapshots.STAGING_PREFIX}{backup_id}"
        try:
            staging.mkdir()
            files = []
            for source in cards:
                copy = staging / source.name
                size = _copy_atomic(source, copy)
                digest = _hash(source)
                if _hash(copy) != digest:
                    raise Mx4sioError(f"o backup de {source.name} não confere com o original")
                files.append(VmcBackupFile(source.name, size, digest))
            backup = VmcBackup(
                backup_id, created_at, str(mount), len(files),
                sum(f.size for f in files), tuple(files),
            )
            snapshots.write_manifest(staging, asdict(backup))
            staging.rename(root / backup_id)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return backup_id

    def _plan(self, games: Sequence[Game]) -> list[_Item]:
        """Arquivos da biblioteca que o cartão deve ter."""
        smb_dir = self.settings.smb_dir.resolve()
        items: dict[str, _Item] = {}
        for game in games:
            image = (smb_dir / game.relative_path).resolve()
            relative = Path(game.relative_path)
            if (
                not image.is_relative_to(smb_dir)
                or len(relative.parts) != 2
                or relative.parts[0] not in MEDIA_DIRS
            ):
                raise Mx4sioError(f"caminho inválido no catálogo: {game.relative_path!r}")
            if not image.is_file():
                raise Mx4sioError(f"imagem ausente na biblioteca: {game.relative_path}")
            items[game.relative_path] = _Item(image, relative.as_posix(), False)

            game_id = validate_game_id(game.game_id)
            extras = [("ART", path) for path in list_game_art(smb_dir, game_id).values()]
            cfg = smb_dir / "CFG" / f"{game_id}.cfg"
            if cfg.is_file():
                extras.append(("CFG", cfg))
            # Também as artes fora dos slots conhecidos (p.ex. `_SCR2`).
            extras += [("ART", path) for path in (smb_dir / "ART").glob(f"{game_id}_*")]
            for folder, path in extras:
                if path.is_file() and path.resolve().is_relative_to(smb_dir):
                    name = f"{folder}/{path.name}"
                    items[name] = _Item(path, name, True)
        return list(items.values())

    def _pending(self, mount: Path, items: list[_Item]) -> tuple[list[_Item], list[str]]:
        """Separa o que precisa ser copiado e confere se cabe no cartão."""
        changed: list[_Item] = []
        skipped: list[str] = []
        needed = 0
        largest = 0
        for item in items:
            destination = self._target(mount, item.relative)
            if _same_content(item.source, destination, item.compare_content):
                skipped.append(item.relative)
                continue
            changed.append(item)
            size = item.source.stat().st_size
            old = destination.stat().st_size if destination.is_file() else 0
            needed += size - old
            largest = max(largest, size)
        # A cópia atômica mantém o antigo até o fim: folga do maior arquivo trocado.
        free = shutil.disk_usage(mount).free
        if needed > free or largest > free:
            raise Mx4sioError(
                f"espaço insuficiente no cartão: faltam {max(needed, largest) - free} bytes"
            )
        return changed, skipped

    def _emit(self, stage: str, **data: object) -> None:
        if self.events is not None:
            self.events.publish("mx4sio", {"stage": stage, **data})

    async def sync(
        self, game_pks: Sequence[int], mount_path: str | Path | None = None
    ) -> SyncResult:
        """Copia os jogos escolhidos, pulando o que já está idêntico no cartão.

        Não apaga nada do cartão.
        """
        async with self._lock:
            try:
                return await self._sync(game_pks, mount_path)
            except Mx4sioError as exc:
                self._emit("error", error=str(exc))
                raise
            except OSError as exc:  # cartão protegido ou removido, disco de backup cheio
                self._emit("error", error=str(exc))
                raise Mx4sioError(f"falha de acesso a arquivos: {exc}") from exc

    async def _sync(
        self, game_pks: Sequence[int], mount_path: str | Path | None
    ) -> SyncResult:
        mount = self.resolve_mount(mount_path)
        self.require_marker(mount)

        games = []
        for pk in dict.fromkeys(game_pks):
            game = await self.database.get_game(pk)
            if game is None:
                raise UnknownGameError(f"jogo não encontrado: {pk}")
            games.append(game)
        items = await asyncio.to_thread(self._plan, games)

        logs: list[str] = []

        def log(message: str) -> None:
            logs.append(message)
            logger.info(message)

        self._emit("vmc_backup")
        backup_id = await self._finish(self._backup_vmc, mount)
        log(f"backup de VMC: {backup_id}" if backup_id else "nenhum VMC/*.bin para copiar")

        self.require_marker(mount)  # o cartão pode ter sido trocado durante o backup
        for name in (*MEDIA_DIRS, "ART", "CFG", VMC_DIR_NAME):
            self._target(mount, f"{name}/x")
        await asyncio.to_thread(ensure_opl_directories, mount)
        changed, skipped = await asyncio.to_thread(self._pending, mount, items)

        copied: list[str] = []
        total = 0
        for number, item in enumerate(changed, start=1):
            destination = self._target(mount, item.relative)
            try:
                total += await self._finish(_copy_atomic, item.source, destination)
            except OSError as exc:
                size = item.source.stat().st_size
                hint = " (cartões FAT32 não aceitam 4 GiB)" if size > FAT32_MAX_FILE_BYTES else ""
                raise Mx4sioError(f"falha ao copiar {item.relative}: {exc}{hint}") from exc
            copied.append(item.relative)
            log(f"copiado: {item.relative}")
            self._emit("copy", path=item.relative, files_done=number, files_total=len(changed))

        log(f"{len(copied)} copiado(s), {len(skipped)} já atualizado(s)")
        self._emit("done", copied=len(copied), skipped=len(skipped), bytes_copied=total)
        return SyncResult(backup_id, tuple(copied), tuple(skipped), total, tuple(logs))

    @staticmethod
    async def _finish(function: Callable, *args: object):
        """Cancelar não interrompe a thread: espera o fim para não soltar o lock antes."""
        task = asyncio.ensure_future(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.wait([task])
            raise
