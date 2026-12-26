"""Valida as fixtures geradas.

A leitura usa offsets literais da ISO9660 (e `pycdlib`, um leitor independente),
sem reaproveitar as rotinas do gerador: assim um erro de layout não passa "dos dois
lados".
"""

import io
import re
import struct
from pathlib import Path

import pycdlib
import pytest
from pycdlib.pycdlibexception import PyCdlibException

from tests.fixtures import iso_builder

VMODES = {"SLUS_203.12": "NTSC", "SCES_500.01": "PAL", "SLPM_650.01": "NTSC"}
BOOT2_RE = re.compile(rb"^BOOT2\s*=\s*cdrom0:\\([A-Z]{4}_\d{3}\.\d{2});1\r?$", re.MULTILINE)


def expected_cnf(game_id: str) -> bytes:
    return (
        f"BOOT2 = cdrom0:\\{game_id};1\r\nVER = 1.00\r\nVMODE = {VMODES[game_id]}\r\n"
    ).encode("ascii")


def both32(data: bytes, offset: int) -> int:
    little = struct.unpack_from("<I", data, offset)[0]
    big = struct.unpack_from(">I", data, offset + 4)[0]
    assert little == big
    return little


def root_entries(image: bytes) -> dict[bytes, tuple[int, int]]:
    """{identificador: (lba, tamanho)} do diretório raiz."""
    pvd = image[16 * 2048 : 17 * 2048]
    root_lba = both32(pvd, 156 + 2)
    root_size = both32(pvd, 156 + 10)
    data = image[root_lba * 2048 : root_lba * 2048 + root_size]

    entries = {}
    offset = 0
    while offset < len(data) and data[offset]:
        length = data[offset]
        assert length % 2 == 0
        name = data[offset + 33 : offset + 33 + data[offset + 32]]
        entries[name] = (both32(data, offset + 2), both32(data, offset + 10))
        offset += length
    return entries


def read_file(image: bytes, name: bytes) -> bytes:
    lba, size = root_entries(image)[name]
    content = image[lba * 2048 : lba * 2048 + size]
    assert len(content) == size, "extent ultrapassa o fim da imagem"
    return content


def pycdlib_read(path: Path, iso_name: str) -> bytes:
    iso = pycdlib.PyCdlib()
    iso.open(str(path))
    try:
        buffer = io.BytesIO()
        iso.get_file_from_iso_fp(buffer, iso_path=iso_name)
        return buffer.getvalue()
    finally:
        iso.close()


# --- ISOs válidas ---


def test_primary_volume_descriptor(iso_path: Path):
    image = iso_path.read_bytes()
    assert len(image) % 2048 == 0

    pvd = image[16 * 2048 : 17 * 2048]
    assert pvd[:7] == b"\x01CD001\x01"
    assert pvd[8:40].rstrip() == b"PLAYSTATION"
    assert both32(pvd, 80) == len(image) // 2048
    assert pvd[128:132] == b"\x00\x08\x08\x00"  # bloco de 2048, LE + BE
    assert pvd[881] == 1
    assert image[17 * 2048 : 17 * 2048 + 7] == b"\xffCD001\x01"


def test_root_directory_and_system_cnf(iso_path: Path, game_id: str):
    image = iso_path.read_bytes()
    boot_name = f"{game_id};1".encode("ascii")

    assert list(root_entries(image)) == [b"\x00", b"\x01", boot_name, b"SYSTEM.CNF;1"]
    cnf = read_file(image, b"SYSTEM.CNF;1")
    assert cnf == expected_cnf(game_id)
    assert BOOT2_RE.search(cnf).group(1) == game_id.encode("ascii")
    assert read_file(image, boot_name).startswith(b"\x7fELF")


def test_independent_reader_accepts_iso(iso_path: Path, game_id: str):
    assert pycdlib_read(iso_path, "/SYSTEM.CNF;1") == expected_cnf(game_id)
    assert pycdlib_read(iso_path, f"/{game_id};1").startswith(b"\x7fELF")


def test_cd_and_dvd_differ():
    cd = iso_builder.build_iso(media=iso_builder.Media.CD)
    dvd = iso_builder.build_iso(media=iso_builder.Media.DVD)
    xa = slice(16 * 2048 + 1024, 16 * 2048 + 1032)

    assert cd[xa] == b"CD-XA001"
    assert dvd[xa] == bytes(8)
    assert len(cd) < len(dvd)


def test_custom_size_and_vmode():
    image = iso_builder.build_iso(total_sectors=500, vmode="PAL")

    assert len(image) == 500 * 2048
    assert both32(image, 16 * 2048 + 80) == 500
    assert b"VMODE = PAL\r\n" in read_file(image, b"SYSTEM.CNF;1")


def test_output_is_deterministic():
    assert iso_builder.build_iso() == iso_builder.build_iso()


@pytest.mark.parametrize(
    "options",
    [
        {"game_id": "../../etc"},
        {"game_id": "SLUS_203.12\n"},
        {"total_sectors": 10},
        {"cnf": b"x" * 2049},
    ],
)
def test_builder_rejects_invalid_arguments(options: dict):
    with pytest.raises(ValueError):
        iso_builder.build_iso(**options)


# --- BIN/CUE ---


def test_bin_sectors(bin_cue: tuple[Path, Path], bin_mode: int):
    raw = bin_cue[0].read_bytes()
    assert raw and len(raw) % 2352 == 0

    data_offset = {1: 16, 2: 24}[bin_mode]
    user_data = bytearray()
    for lba, start in enumerate(range(0, len(raw), 2352)):
        sector = raw[start : start + 2352]
        assert sector[:12] == b"\x00" + b"\xff" * 10 + b"\x00"
        minute, second, frame = (int(f"{byte:02x}") for byte in sector[12:15])
        assert (minute * 60 + second) * 75 + frame == lba + 150
        assert sector[15] == bin_mode
        if bin_mode == 2:
            assert sector[16:20] == sector[20:24] == b"\x00\x00\x08\x00"
        user_data += sector[data_offset : data_offset + 2048]

    image = bytes(user_data)
    assert image == iso_builder.build_iso(media=iso_builder.Media.CD)
    assert image[16 * 2048 : 16 * 2048 + 7] == b"\x01CD001\x01"
    assert read_file(image, b"SYSTEM.CNF;1") == expected_cnf("SLUS_203.12")


def test_cue_sheet(bin_cue: tuple[Path, Path], bin_mode: int):
    bin_path, cue_path = bin_cue
    lines = cue_path.read_text(encoding="utf-8").splitlines()

    assert lines == [
        f'FILE "{bin_path.name}" BINARY',
        f"  TRACK 01 MODE{bin_mode}/2352",
        "    INDEX 01 00:00:00",
    ]
    assert (cue_path.parent / bin_path.name).is_file()


@pytest.mark.parametrize("name", ["../escape", "sub/game", 'a"b'])
def test_bin_cue_rejects_unsafe_names(tmp_path: Path, name: str):
    with pytest.raises(ValueError):
        iso_builder.write_bin_cue(tmp_path, name)
    assert list(tmp_path.iterdir()) == []


# --- Arquivos inválidos ---


def test_truncated_iso(truncated_iso: Path):
    image = truncated_iso.read_bytes()

    assert image[16 * 2048 : 16 * 2048 + 7] == b"\x01CD001\x01"
    assert both32(image, 16 * 2048 + 80) * 2048 > len(image)
    lba, size = root_entries(image)[b"SYSTEM.CNF;1"]
    assert lba * 2048 + size > len(image)


def test_iso_without_system_cnf(iso_without_cnf: Path):
    assert b"SYSTEM.CNF;1" not in root_entries(iso_without_cnf.read_bytes())
    with pytest.raises(PyCdlibException):
        pycdlib_read(iso_without_cnf, "/SYSTEM.CNF;1")


def test_iso_with_malformed_system_cnf(iso_with_malformed_cnf: Path):
    cnf = pycdlib_read(iso_with_malformed_cnf, "/SYSTEM.CNF;1")

    assert cnf == read_file(iso_with_malformed_cnf.read_bytes(), b"SYSTEM.CNF;1")
    assert BOOT2_RE.search(cnf) is None


def test_random_file(random_file: Path):
    data = random_file.read_bytes()

    assert len(data) > 17 * 2048
    assert data[16 * 2048 + 1 : 16 * 2048 + 6] != b"CD001"
    with pytest.raises(PyCdlibException):
        pycdlib_read(random_file, "/SYSTEM.CNF;1")
