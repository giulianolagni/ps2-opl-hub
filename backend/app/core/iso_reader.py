"""Leitura de metadados de imagens de PS2 direto da ISO9660 (`.iso` ou `.zso`).

Também concentra as regras de nomes de arquivo do OPL.
"""

import re
import struct
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO, Protocol

from app.config import NamingFormat
from app.core.zso import ZsoReader

SECTOR_SIZE = 2048
CD_MAX_BYTES = 700 * 1024 * 1024
LEGACY_TITLE_MAX_LENGTH = 32

_PVD_LBA = 16
_XA_OFFSET = 1024
_XA_SIGNATURE = b"CD-XA001"
_MAX_DIRECTORY_BYTES = 1024 * 1024
_MAX_CNF_BYTES = 64 * 1024
_CNF_NAMES = (b"SYSTEM.CNF;1", b"SYSTEM.CNF")

_GAME_ID_RE = re.compile(r"[A-Z]{4}_[0-9]{3}\.[0-9]{2}")
_GAME_ID_PREFIX_RE = re.compile(r"^[A-Z]{4}_[0-9]{3}\.[0-9]{2}[ ._-]*", re.IGNORECASE)
_BOOT_DEVICE_RE = re.compile(r"cdrom[0-9]*[ \t]*:", re.IGNORECASE)
_PAL_PREFIXES = ("SCES", "SLES", "SCED", "SLED")

_INVALID_CHARS = frozenset('\\/:*?"<>|')
_WINDOWS_RESERVED = frozenset(
    ("CON", "PRN", "AUX", "NUL")
    + tuple(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10))
)
# Margem para o Game ID, a extensão e o limite de 255 bytes dos sistemas de arquivos.
_MODERN_TITLE_MAX_BYTES = 200


class IsoError(Exception):
    """Imagem inválida, truncada ou sem `SYSTEM.CNF` utilizável."""


class Vmode(StrEnum):
    NTSC = "NTSC"
    PAL = "PAL"


class MediaType(StrEnum):
    CD = "CD"
    DVD = "DVD"


@dataclass(frozen=True)
class SystemCnf:
    game_id: str
    vmode: Vmode
    version: str | None


@dataclass(frozen=True)
class IsoInfo:
    game_id: str
    vmode: Vmode
    version: str | None
    media: MediaType
    size_bytes: int
    """Tamanho da imagem descomprimida."""


class _Source(Protocol):
    size: int

    def read(self, offset: int, size: int) -> bytes: ...


class _FileSource:
    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self.size = handle.seek(0, 2)

    def read(self, offset: int, size: int) -> bytes:
        self._handle.seek(offset)
        return self._handle.read(size)


@contextmanager
def _open_source(path: Path) -> Iterator[_Source]:
    if path.suffix.lower() == ".zso":
        with ZsoReader(path) as reader:
            yield reader
    else:
        with path.open("rb") as handle:
            yield _FileSource(handle)


def _read_exact(source: _Source, offset: int, size: int, what: str) -> bytes:
    if offset + size > source.size:
        raise IsoError(f"imagem truncada: {what} além do fim do arquivo")
    data = source.read(offset, size)
    if len(data) != size:
        raise IsoError(f"imagem truncada ao ler {what}")
    return data


def _find_system_cnf(source: _Source, pvd: bytes) -> tuple[int, int]:
    """(offset, tamanho) do `SYSTEM.CNF` no diretório raiz."""
    root_lba = struct.unpack_from("<I", pvd, 156 + 2)[0]
    root_size = struct.unpack_from("<I", pvd, 156 + 10)[0]
    if not 0 < root_size <= _MAX_DIRECTORY_BYTES:
        raise IsoError(f"diretório raiz com tamanho inválido: {root_size}")
    directory = _read_exact(source, root_lba * SECTOR_SIZE, root_size, "o diretório raiz")

    offset = 0
    while offset < len(directory):
        length = directory[offset]
        if length == 0:  # registros não atravessam setores
            offset = (offset // SECTOR_SIZE + 1) * SECTOR_SIZE
            continue
        record = directory[offset : offset + length]
        if length < 34 or len(record) != length or 33 + record[32] > length:
            raise IsoError("registro de diretório corrompido")
        is_directory = record[25] & 0x02
        if not is_directory and record[33 : 33 + record[32]].upper() in _CNF_NAMES:
            lba = struct.unpack_from("<I", record, 2)[0] + record[1]
            size = struct.unpack_from("<I", record, 10)[0]
            return lba * SECTOR_SIZE, size
        offset += length
    raise IsoError("SYSTEM.CNF não encontrado")


def _cnf_value(text: str, key: str) -> str | None:
    match = re.search(
        rf"^[ \t]*{key}[ \t]*=[ \t]*(.*?)[ \t]*$", text, re.IGNORECASE | re.MULTILINE
    )
    return match.group(1) if match else None


def parse_system_cnf(data: bytes) -> SystemCnf:
    """Extrai Game ID, modo de vídeo e versão do conteúdo de um `SYSTEM.CNF`."""
    text = "\n".join(data.decode("latin-1").split("\x00", 1)[0].splitlines())

    boot = _cnf_value(text, "BOOT2")
    if boot is None:
        raise IsoError("SYSTEM.CNF sem linha BOOT2")
    device = _BOOT_DEVICE_RE.match(boot)
    if device is None:
        raise IsoError("BOOT2 não aponta para o disco")
    name = re.split(r"[\\/]+", boot[device.end() :].strip())[-1]
    game_id = name.split(";", 1)[0].strip().upper()
    if not _GAME_ID_RE.fullmatch(game_id):
        raise IsoError(f"Game ID inválido em BOOT2: {game_id[:40]!r}")

    declared = (_cnf_value(text, "VMODE") or "").upper()
    if declared in Vmode.__members__:
        vmode = Vmode(declared)
    else:  # sem VMODE, deduz pela região do Game ID
        vmode = Vmode.PAL if game_id.startswith(_PAL_PREFIXES) else Vmode.NTSC

    return SystemCnf(game_id, vmode, _cnf_value(text, "VER") or None)


def detect_media(size_bytes: int, has_xa_signature: bool) -> MediaType:
    """Acima de 700 MiB é DVD; abaixo, a assinatura CD-XA indica CD."""
    if size_bytes > CD_MAX_BYTES:
        return MediaType.DVD
    return MediaType.CD if has_xa_signature else MediaType.DVD


def read_iso_info(path: Path, *, check_truncation: bool = True) -> IsoInfo:
    """Lê os metadados de um `.iso` ou `.zso` sem montar nem extrair a imagem.

    `check_truncation` rejeita imagens menores que o volume declarado no PVD.
    Desative para a trilha de dados extraída de um BIN com várias trilhas.

    Levanta `IsoError` (ou `ZsoError`, para um `.zso` corrompido).
    """
    with _open_source(path) as source:
        pvd = _read_exact(source, _PVD_LBA * SECTOR_SIZE, SECTOR_SIZE, "o PVD")
        if pvd[:7] != b"\x01CD001\x01":
            raise IsoError("não é uma imagem ISO9660")
        declared_size = struct.unpack_from("<I", pvd, 80)[0] * SECTOR_SIZE
        if check_truncation and declared_size > source.size:
            raise IsoError("imagem truncada: menor que o volume declarado")

        offset, size = _find_system_cnf(source, pvd)
        if size > _MAX_CNF_BYTES:
            raise IsoError(f"SYSTEM.CNF grande demais: {size} bytes")
        cnf = parse_system_cnf(_read_exact(source, offset, size, "o SYSTEM.CNF"))

        has_xa = pvd[_XA_OFFSET : _XA_OFFSET + len(_XA_SIGNATURE)] == _XA_SIGNATURE
        return IsoInfo(
            game_id=cnf.game_id,
            vmode=cnf.vmode,
            version=cnf.version,
            media=detect_media(source.size, has_xa),
            size_bytes=source.size,
        )


def sanitize_title(title: str, *, max_length: int | None = None) -> str:
    """Remove caracteres inválidos em nomes de arquivo. Pode devolver texto vazio."""
    title = unicodedata.normalize("NFC", title)
    title = "".join(
        " " if char.isspace() else char
        for char in title
        if char.isspace()
        or (char not in _INVALID_CHARS and not unicodedata.category(char).startswith("C"))
    )
    title = " ".join(title.split()).strip(" .")
    if title.split(".", 1)[0].strip().upper() in _WINDOWS_RESERVED:
        title = f"_{title}"
    title = title[:max_length]
    while len(title.encode("utf-8")) > _MODERN_TITLE_MAX_BYTES:
        title = title[:-1]
    return title.rstrip(" .")


def title_from_filename(stem: str) -> str:
    """Título a partir do nome do arquivo, sem um prefixo de Game ID já existente."""
    return _GAME_ID_PREFIX_RE.sub("", stem)


def opl_filename(
    title: str, game_id: str, naming_format: NamingFormat, extension: str
) -> str:
    """Nome de arquivo no padrão do OPL. Sem título utilizável, usa o Game ID."""
    if not _GAME_ID_RE.fullmatch(game_id):
        raise ValueError(f"Game ID inválido: {game_id!r}")
    extension = extension.lower().removeprefix(".")
    if extension not in ("iso", "zso"):
        raise ValueError(f"extensão não suportada: {extension!r}")

    legacy = naming_format is NamingFormat.LEGACY
    clean = sanitize_title(title, max_length=LEGACY_TITLE_MAX_LENGTH if legacy else None)
    clean = clean or game_id
    return f"{game_id}.{clean}.{extension}" if legacy else f"{clean}.{extension}"
