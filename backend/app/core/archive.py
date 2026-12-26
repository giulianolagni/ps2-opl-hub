"""Extração segura de `.zip` e `.7z` (contra zip-slip e zip bomb).

Todos os membros são validados antes de qualquer escrita, e o limite de tamanho é
conferido tanto no declarado quanto nos bytes efetivamente extraídos.
"""

import stat
import threading
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import py7zr
from py7zr.io import Py7zIO, WriterFactory

from app.core.files import CHUNK_SIZE, create_exclusive

MAX_MEMBERS = 4096
_MAX_NAME_BYTES = 255
_FORBIDDEN_CHARS = frozenset('<>:"|?*')
_RESERVED_STEMS = frozenset(
    ("CON", "PRN", "AUX", "NUL")
    + tuple(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10))
)


class ArchiveError(Exception):
    """Arquivo compactado corrompido, criptografado ou não suportado."""


class UnsafeArchiveError(ArchiveError):
    """Membro que tentaria escrever fora do destino ou criar um link."""


class ArchiveTooLargeError(ArchiveError):
    """Conteúdo acima do limite de extração."""


def _member_target(name: str, destination: Path) -> Path:
    """Caminho de extração de um membro, ou `UnsafeArchiveError`."""
    windows = PureWindowsPath(name)
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if not parts or windows.drive or windows.root:
        raise UnsafeArchiveError(f"nome absoluto ou vazio: {name!r}")
    for part in parts:
        if (
            part == ".."
            # O Windows descarta ponto e espaço finais: ".. " viraria "..".
            or part.endswith((".", " "))
            or any(char in _FORBIDDEN_CHARS or ord(char) < 32 for char in part)
            or part.split(".", 1)[0].strip().upper() in _RESERVED_STEMS
            or len(part.encode("utf-8", errors="replace")) > _MAX_NAME_BYTES
        ):
            raise UnsafeArchiveError(f"nome de membro inseguro: {name!r}")
    target = destination.joinpath(*parts).resolve()
    if target == destination or not target.is_relative_to(destination):
        raise UnsafeArchiveError(f"membro fora do destino: {name!r}")
    return target


def _check_limits(count: int, total_bytes: int, max_total_bytes: int) -> None:
    if count > MAX_MEMBERS:
        raise ArchiveTooLargeError(f"membros demais (máximo {MAX_MEMBERS})")
    if total_bytes > max_total_bytes:
        raise ArchiveTooLargeError(f"conteúdo acima do limite de {max_total_bytes} bytes")


def _extract_zip(archive_path: Path, destination: Path, max_total_bytes: int) -> list[Path]:
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as exc:
        raise ArchiveError(f"zip inválido: {exc}") from exc

    with archive:
        members = archive.infolist()
        _check_limits(len(members), sum(info.file_size for info in members), max_total_bytes)

        planned: list[tuple[zipfile.ZipInfo, Path]] = []
        for info in members:
            if "\x00" in info.orig_filename:
                raise UnsafeArchiveError("nome de membro com byte nulo")
            kind = stat.S_IFMT(info.external_attr >> 16)
            if kind and kind not in (stat.S_IFREG, stat.S_IFDIR):
                raise UnsafeArchiveError(f"link ou arquivo especial: {info.filename!r}")
            if info.flag_bits & 0x1:
                raise ArchiveError("zip protegido por senha")
            target = _member_target(info.filename, destination)
            if not info.is_dir():
                planned.append((info, target))

        written = 0
        for info, target in planned:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                writer_context = create_exclusive(target)
                with writer_context as writer:
                    try:
                        reader = archive.open(info)
                    except Exception as exc:
                        raise ArchiveError(f"membro ilegível: {info.filename!r}: {exc}") from exc
                    with reader:
                        while True:
                            try:
                                chunk = reader.read(CHUNK_SIZE)
                            except Exception as exc:  # CRC, zlib, bz2, lzma...
                                raise ArchiveError(f"zip corrompido: {exc}") from exc
                            if not chunk:
                                break
                            written += len(chunk)
                            _check_limits(0, written, max_total_bytes)
                            writer.write(chunk)
            except (FileExistsError, NotADirectoryError) as exc:
                raise ArchiveError(f"membros com nomes conflitantes: {info.filename!r}") from exc
        return [target for _, target in planned]


class _LimitedFile(Py7zIO):
    """Destino de um membro do 7z, contando os bytes no total compartilhado."""

    def __init__(self, path: Path, budget: "_DiskFactory") -> None:
        self._budget = budget
        self._handle = path.open("x+b")
        self._size = 0

    def write(self, s: bytes | bytearray) -> int:
        self._budget.consume(len(s))
        self._size += len(s)
        return self._handle.write(s)

    def read(self, size: int | None = None) -> bytes:
        return self._handle.read(-1 if size is None else size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._handle.seek(offset, whence)

    def flush(self) -> None:
        if not self._handle.closed:
            self._handle.flush()

    def size(self) -> int:
        return self._size

    def close(self) -> None:
        self._handle.close()


class _DiskFactory(WriterFactory):
    def __init__(self, destination: Path, max_total_bytes: int) -> None:
        self._destination = destination
        self._max_total_bytes = max_total_bytes
        self._written = 0
        self._lock = threading.Lock()
        self.files: list[_LimitedFile] = []

    def consume(self, count: int) -> None:
        with self._lock:
            self._written += count
            _check_limits(0, self._written, self._max_total_bytes)

    def create(self, filename: str) -> Py7zIO:
        target = Path(filename).resolve()
        if not target.is_relative_to(self._destination):
            raise UnsafeArchiveError(f"membro fora do destino: {filename!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = _LimitedFile(target, self)
        self.files.append(handle)
        return handle


def _extract_7z(archive_path: Path, destination: Path, max_total_bytes: int) -> list[Path]:
    factory = _DiskFactory(destination, max_total_bytes)
    # Passar o arquivo já aberto evita que o py7zr abra outros handles em threads.
    with archive_path.open("rb") as source:
        try:
            with py7zr.SevenZipFile(source, "r", max_extract_size=max_total_bytes) as archive:
                if archive.needs_password():
                    raise ArchiveError("7z protegido por senha")
                members = list(archive.files)
                _check_limits(
                    len(members),
                    sum(member.uncompressed or 0 for member in members if not member.is_directory),
                    max_total_bytes,
                )

                targets: list[Path] = []
                seen: set[Path] = set()
                for member in members:
                    if member.is_symlink or member.is_junction or member.is_socket:
                        raise UnsafeArchiveError(f"link ou arquivo especial: {member.filename!r}")
                    target = _member_target(member.filename, destination)
                    if member.is_directory:
                        continue
                    if target in seen:
                        raise ArchiveError(f"membro repetido: {member.filename!r}")
                    seen.add(target)
                    targets.append(target)

                archive.extractall(path=destination, factory=factory)
        except ArchiveError:
            raise
        except py7zr.exceptions.DecompressionBombError as exc:
            raise ArchiveTooLargeError(str(exc)) from exc
        except OSError as exc:
            if exc.errno is not None:  # disco cheio, permissão...
                raise
            # Sem errno vem de um descompressor (p.ex. bz2): o conteúdo está corrompido.
            raise ArchiveError(f"7z corrompido: {exc}") from exc
        except Exception as exc:  # o py7zr levanta tipos variados para arquivos corrompidos
            raise ArchiveError(f"7z inválido ou não suportado: {exc!r}") from exc
        finally:
            for handle in factory.files:
                handle.close()
    return targets


def extract_archive(archive_path: Path, destination: Path, *, max_total_bytes: int) -> list[Path]:
    """Extrai um `.zip` ou `.7z` em `destination` e devolve os arquivos criados.

    `destination` deve ser um diretório temporário exclusivo: em caso de erro pode
    sobrar conteúdo parcial, e cabe a quem chamou apagá-lo.
    """
    suffix = archive_path.suffix.lower()
    if suffix not in (".zip", ".7z"):
        raise ArchiveError(f"formato não suportado: {suffix!r}")
    destination.mkdir(parents=True, exist_ok=True)
    destination = destination.resolve()
    extract = _extract_zip if suffix == ".zip" else _extract_7z
    return extract(archive_path, destination, max_total_bytes)
