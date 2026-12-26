"""Gerador de imagens de PS2 sintéticas para testes (nenhum dado de jogo real).

Layout das ISOs (setores de 2048 bytes):

====== ==========================================
Setor  Conteúdo
====== ==========================================
0-15   System area (zeros)
16     Primary Volume Descriptor
17     Volume Descriptor Set Terminator
18     Path table little-endian
19     Path table big-endian
20     Diretório raiz
21     SYSTEM.CNF
22     ELF de boot (stub, não executável)
23+    Zeros até `total_sectors`
====== ==========================================

Sem o `SYSTEM.CNF`, o ELF passa para o setor 21.

Diferença entre CD e DVD nas fixtures: o CD leva a assinatura `CD-XA001` no PVD e,
por padrão, tem menos setores. É uma simplificação: DVDs reais de PS2 também trazem
estruturas UDF, que não são geradas aqui, e têm tamanho muito maior.
"""

import random
import re
import struct
from enum import StrEnum
from pathlib import Path

SECTOR_SIZE = 2048
RAW_SECTOR_SIZE = 2352
GAME_IDS = ("SLUS_203.12", "SCES_500.01", "SLPM_650.01")


class Media(StrEnum):
    CD = "CD"
    DVD = "DVD"


DEFAULT_TOTAL_SECTORS = {Media.CD: 32, Media.DVD: 64}

_GAME_ID_RE = re.compile(r"[A-Z]{4}_\d{3}\.\d{2}")
_PAL_PREFIXES = ("SCES", "SLES")

_PVD_LBA = 16
_TERMINATOR_LBA = 17
_PATH_TABLE_L_LBA = 18
_PATH_TABLE_M_LBA = 19
_ROOT_LBA = 20
_FIRST_FILE_LBA = 21
_PATH_TABLE_SIZE = 10

# 2001-01-01 00:00:00 GMT, fixo para que a saída seja determinística.
_RECORD_DATE = bytes((101, 1, 1, 0, 0, 0, 0))
_VOLUME_DATE = b"2001010100000000\x00"
_UNSET_DATE = b"0" * 16 + b"\x00"


def default_vmode(game_id: str) -> str:
    return "PAL" if game_id.startswith(_PAL_PREFIXES) else "NTSC"


def system_cnf(game_id: str, vmode: str | None = None) -> bytes:
    """Conteúdo de um `SYSTEM.CNF` realista para o Game ID."""
    vmode = vmode or default_vmode(game_id)
    text = f"BOOT2 = cdrom0:\\{game_id};1\r\nVER = 1.00\r\nVMODE = {vmode}\r\n"
    return text.encode("ascii")


def _both16(value: int) -> bytes:
    return struct.pack("<H", value) + struct.pack(">H", value)


def _both32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def _text(value: str, width: int) -> bytes:
    return value.encode("ascii").ljust(width, b" ")


def _directory_record(identifier: bytes, lba: int, size: int, *, is_dir: bool) -> bytes:
    padding = b"\x00" if len(identifier) % 2 == 0 else b""
    body = (
        b"\x00"  # extended attribute length
        + _both32(lba)
        + _both32(size)
        + _RECORD_DATE
        + (b"\x02" if is_dir else b"\x00")
        + b"\x00\x00"  # file unit size, interleave gap
        + _both16(1)  # volume sequence number
        + bytes((len(identifier),))
        + identifier
        + padding
    )
    return bytes((len(body) + 1,)) + body


def _root_record(identifier: bytes) -> bytes:
    return _directory_record(identifier, _ROOT_LBA, SECTOR_SIZE, is_dir=True)


def _path_table(byte_order: str) -> bytes:
    # len(id)=1, ext. attr=0, extent, diretório pai=1, id=\x00, padding
    return struct.pack(f"{byte_order}BBIHBB", 1, 0, _ROOT_LBA, 1, 0, 0)


def _primary_volume_descriptor(total_sectors: int, media: Media) -> bytes:
    pvd = bytearray(SECTOR_SIZE)

    def put(offset: int, data: bytes) -> None:
        pvd[offset : offset + len(data)] = data

    put(0, b"\x01CD001\x01")
    put(8, _text("PLAYSTATION", 32))  # system identifier
    put(40, _text("PS2_FIXTURE", 32))  # volume identifier
    put(80, _both32(total_sectors))
    put(120, _both16(1))  # volume set size
    put(124, _both16(1))  # volume sequence number
    put(128, _both16(SECTOR_SIZE))
    put(132, _both32(_PATH_TABLE_SIZE))
    put(140, struct.pack("<I", _PATH_TABLE_L_LBA))
    put(148, struct.pack(">I", _PATH_TABLE_M_LBA))
    put(156, _root_record(b"\x00"))
    put(190, _text("", 128))  # volume set identifier
    put(318, _text("", 128))  # publisher
    put(446, _text("", 128))  # data preparer
    put(574, _text("PLAYSTATION", 128))  # application identifier
    put(702, _text("", 37 * 3))  # copyright, abstract, bibliographic
    put(813, _VOLUME_DATE)  # creation
    put(830, _VOLUME_DATE)  # modification
    put(847, _UNSET_DATE)  # expiration
    put(864, _UNSET_DATE)  # effective
    put(881, b"\x01")  # file structure version
    if media is Media.CD:
        put(1024, b"CD-XA001")
    return bytes(pvd)


def build_iso(
    game_id: str = GAME_IDS[0],
    *,
    media: Media = Media.DVD,
    total_sectors: int | None = None,
    vmode: str | None = None,
    cnf: bytes | None = None,
    include_cnf: bool = True,
) -> bytes:
    """Monta uma ISO9660 em memória.

    `cnf` substitui o conteúdo do `SYSTEM.CNF` (até um setor); `include_cnf=False`
    omite o arquivo. `total_sectors` define o tamanho final da imagem.
    """
    if not _GAME_ID_RE.fullmatch(game_id):
        raise ValueError(f"Game ID inválido: {game_id!r}")

    files: list[tuple[bytes, bytes]] = []
    if include_cnf:
        content = system_cnf(game_id, vmode) if cnf is None else cnf
        if len(content) > SECTOR_SIZE:
            raise ValueError("SYSTEM.CNF deve caber em um setor")
        files.append((b"SYSTEM.CNF;1", content))
    elf_stub = b"\x7fELF\x01\x01\x01".ljust(SECTOR_SIZE, b"\x00")
    files.append((f"{game_id};1".encode("ascii"), elf_stub))

    minimum = _FIRST_FILE_LBA + len(files)
    if total_sectors is None:
        total_sectors = DEFAULT_TOTAL_SECTORS[media]
    if total_sectors < minimum:
        raise ValueError(f"total_sectors deve ser pelo menos {minimum}")

    image = bytearray(total_sectors * SECTOR_SIZE)

    def put_sector(lba: int, data: bytes) -> None:
        start = lba * SECTOR_SIZE
        image[start : start + len(data)] = data

    records = []
    for lba, (identifier, content) in enumerate(files, start=_FIRST_FILE_LBA):
        put_sector(lba, content)
        records.append(
            (identifier, _directory_record(identifier, lba, len(content), is_dir=False))
        )

    # A ISO9660 exige entradas ordenadas por identificador, depois de "." e "..".
    root = _root_record(b"\x00") + _root_record(b"\x01")
    root += b"".join(record for _, record in sorted(records))

    put_sector(_PVD_LBA, _primary_volume_descriptor(total_sectors, media))
    put_sector(_TERMINATOR_LBA, b"\xffCD001\x01")
    put_sector(_PATH_TABLE_L_LBA, _path_table("<"))
    put_sector(_PATH_TABLE_M_LBA, _path_table(">"))
    put_sector(_ROOT_LBA, root)
    return bytes(image)


def _bcd(value: int) -> int:
    return (value // 10) << 4 | value % 10


def iso_to_raw(iso: bytes, mode: int = 2) -> bytes:
    """Converte uma ISO em setores raw de 2352 bytes (MODE1 ou MODE2 Form 1).

    EDC e ECC ficam **zerados**: servem para testar extração dos dados de usuário,
    não verificação de integridade do setor.
    """
    if mode not in (1, 2):
        raise ValueError("mode deve ser 1 ou 2")
    if len(iso) % SECTOR_SIZE:
        raise ValueError("a ISO deve ter um número inteiro de setores")

    sync = b"\x00" + b"\xff" * 10 + b"\x00"
    # MODE2 Form 1: subheader (file, channel, submode=data, coding) repetido.
    subheader = b"\x00\x00\x08\x00" * 2 if mode == 2 else b""
    raw = bytearray()
    for lba in range(len(iso) // SECTOR_SIZE):
        seconds, frame = divmod(lba + 150, 75)
        minute, second = divmod(seconds, 60)
        sector = sync + bytes((_bcd(minute), _bcd(second), _bcd(frame), mode))
        sector += subheader + iso[lba * SECTOR_SIZE : (lba + 1) * SECTOR_SIZE]
        raw += sector.ljust(RAW_SECTOR_SIZE, b"\x00")
    return bytes(raw)


def write_iso(path: Path, game_id: str = GAME_IDS[0], **options) -> Path:
    """Grava uma ISO em `path`. Aceita as mesmas opções de `build_iso`."""
    path.write_bytes(build_iso(game_id, **options))
    return path


def write_bin_cue(
    directory: Path,
    name: str = "game",
    game_id: str = GAME_IDS[0],
    *,
    mode: int = 2,
    **options,
) -> tuple[Path, Path]:
    """Grava `<name>.bin` e `<name>.cue` em `directory` e devolve os dois caminhos."""
    if Path(name).name != name or '"' in name:
        raise ValueError(f"nome de arquivo inválido: {name!r}")
    options.setdefault("media", Media.CD)

    bin_path = directory / f"{name}.bin"
    cue_path = directory / f"{name}.cue"
    bin_path.write_bytes(iso_to_raw(build_iso(game_id, **options), mode))
    cue = (
        f'FILE "{bin_path.name}" BINARY\r\n'
        f"  TRACK 01 MODE{mode}/{RAW_SECTOR_SIZE}\r\n"
        "    INDEX 01 00:00:00\r\n"
    )
    cue_path.write_bytes(cue.encode("utf-8"))
    return bin_path, cue_path


# --- Imagens inválidas: cada uma falha por um único motivo ---


def write_truncated_iso(path: Path) -> Path:
    """PVD e diretório raiz íntegros, mas o arquivo acaba antes do `SYSTEM.CNF`."""
    path.write_bytes(build_iso()[: _FIRST_FILE_LBA * SECTOR_SIZE])
    return path


def write_iso_without_cnf(path: Path) -> Path:
    """ISO válida sem `SYSTEM.CNF`."""
    return write_iso(path, include_cnf=False)


def write_iso_with_malformed_cnf(path: Path) -> Path:
    """ISO válida cujo `SYSTEM.CNF` não tem uma linha `BOOT2` utilizável."""
    return write_iso(path, cnf=b"BOOT2 cdrom0\r\nVER = \r\n\x00\xff\xfe lixo\r\n")


def write_random_file(path: Path, size: int = 64 * SECTOR_SIZE, seed: int = 1234) -> Path:
    """Bytes pseudoaleatórios (determinísticos), sem estrutura ISO9660."""
    path.write_bytes(random.Random(seed).randbytes(size))
    return path
