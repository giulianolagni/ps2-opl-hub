import struct
from pathlib import Path

import pytest

from app.config import NamingFormat
from app.core.iso_reader import (
    CD_MAX_BYTES,
    IsoError,
    MediaType,
    Vmode,
    detect_media,
    opl_filename,
    parse_system_cnf,
    read_iso_info,
    sanitize_title,
    title_from_filename,
)
from tests.fixtures import iso_builder


def test_reads_metadata(iso_path: Path, game_id: str, media: iso_builder.Media):
    info = read_iso_info(iso_path)

    assert info.game_id == game_id
    assert info.vmode == iso_builder.default_vmode(game_id)
    assert info.version == "1.00"
    assert info.media == MediaType(media.value)
    assert info.size_bytes == iso_path.stat().st_size


@pytest.mark.parametrize(
    "fixture_name",
    ["truncated_iso", "iso_without_cnf", "iso_with_malformed_cnf", "random_file"],
)
def test_rejects_invalid_images(request: pytest.FixtureRequest, fixture_name: str):
    with pytest.raises(IsoError):
        read_iso_info(request.getfixturevalue(fixture_name))


@pytest.mark.parametrize("size", [0, 100, 16 * 2048 + 10, 40 * 2048])
def test_rejects_cut_images(tmp_path: Path, size: int):
    path = tmp_path / "cut.iso"
    path.write_bytes(iso_builder.build_iso()[:size])

    with pytest.raises(IsoError):
        read_iso_info(path)


def test_cut_after_cnf_is_accepted_only_without_truncation_check(tmp_path: Path):
    path = tmp_path / "data_track.iso"
    path.write_bytes(iso_builder.build_iso()[: 40 * 2048])

    assert read_iso_info(path, check_truncation=False).game_id == "SLUS_203.12"


def test_accepts_cnf_without_version_suffix_in_name(tmp_path: Path):
    image = iso_builder.build_iso()
    patched = image.replace(b"SYSTEM.CNF;1", b"SYSTEM.CNF\x00\x00")
    # Ajusta o tamanho do identificador (byte anterior a ele) de 12 para 10.
    position = patched.index(b"SYSTEM.CNF\x00\x00") - 1
    patched = patched[:position] + struct.pack("B", 10) + patched[position + 1 :]
    path = tmp_path / "game.iso"
    path.write_bytes(patched)

    assert read_iso_info(path).game_id == "SLUS_203.12"


@pytest.mark.parametrize(
    "boot_line",
    [
        "BOOT2 = cdrom0:\\SLUS_203.12;1",
        "BOOT2=cdrom0:\\SLUS_203.12;1",
        "  boot2\t=  CDROM0:\\\\SLUS_203.12;1  ",
        "BOOT2 = cdrom0:/SLUS_203.12;1",
        "BOOT2 = cdrom0:SLUS_203.12",
        "BOOT2 = cdrom0:\\MODULES\\BIN\\SLUS_203.12;1",
        "BOOT2 = cdrom0 : \\slus_203.12;1",
    ],
)
def test_parse_system_cnf_variations(boot_line: str):
    cnf = parse_system_cnf(f"{boot_line}\r\nVER = 2.10\r\nVMODE = pal\r\n".encode())

    assert (cnf.game_id, cnf.version, cnf.vmode) == ("SLUS_203.12", "2.10", Vmode.PAL)


@pytest.mark.parametrize(
    ("game_id", "vmode"), [("SCES_500.01", Vmode.PAL), ("SLUS_203.12", Vmode.NTSC)]
)
def test_missing_vmode_follows_region(game_id: str, vmode: Vmode):
    cnf = parse_system_cnf(f"BOOT2 = cdrom0:\\{game_id};1\nVER =\n".encode())

    assert cnf.vmode is vmode
    assert cnf.version is None


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"BOOT = cdrom:\\SLUS_203.12;1",
        b"BOOT2 = mc0:\\SLUS_203.12;1",
        b"BOOT2 = cdrom0:\\..\\..\\evil;1",
        b"BOOT2 = cdrom0:\\SLUS_203.123;1",
        b"BOOT2 =\r\nSLUS_203.12",
    ],
)
def test_parse_system_cnf_rejects(content: bytes):
    with pytest.raises(IsoError):
        parse_system_cnf(content)


@pytest.mark.parametrize(
    ("size", "has_xa", "expected"),
    [
        (1000, True, MediaType.CD),
        (1000, False, MediaType.DVD),
        (CD_MAX_BYTES, True, MediaType.CD),
        (CD_MAX_BYTES + 1, True, MediaType.DVD),
    ],
)
def test_detect_media(size: int, has_xa: bool, expected: MediaType):
    assert detect_media(size, has_xa) is expected


def test_modern_and_legacy_names():
    title = "Shadow of the Colossus"

    assert opl_filename(title, "SCUS_974.72", NamingFormat.MODERN, ".ISO") == f"{title}.iso"
    assert (
        opl_filename(title, "SCUS_974.72", NamingFormat.LEGACY, "zso")
        == f"SCUS_974.72.{title}.zso"
    )


def test_legacy_title_is_limited_to_32_characters():
    title = "A" * 31 + " Very Long Title"

    name = opl_filename(title, "SLUS_203.12", NamingFormat.LEGACY, "iso")

    assert name == f"SLUS_203.12.{'A' * 31}.iso"  # o espaço na posição 32 é removido
    assert len(opl_filename("B" * 80, "SLUS_203.12", NamingFormat.MODERN, "iso")) == 84


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ('a\\b/c:d*e?f"g<h>i|j', "abcdefghij"),
        ("  Jak   and\tDaxter \n", "Jak and Daxter"),
        ("Game\x00\x01\x7f\u200b", "Game"),
        ("../../evil", "evil"),
        ("Nome do Jogo...  ", "Nome do Jogo"),
        ("CON", "_CON"),
        ("nul.backup", "_nul.backup"),
        ("Pokémon — Ação", "Pokémon — Ação"),
        ('<>:"', ""),
    ],
)
def test_sanitize_title(title: str, expected: str):
    assert sanitize_title(title) == expected


def test_multibyte_title_fits_filesystem_limit():
    name = opl_filename("界" * 200, "SLUS_203.12", NamingFormat.MODERN, "iso")

    assert len(name.encode("utf-8")) <= 255


def test_empty_title_falls_back_to_game_id():
    assert opl_filename("???", "SLUS_203.12", NamingFormat.MODERN, "iso") == "SLUS_203.12.iso"


@pytest.mark.parametrize(
    ("stem", "title"),
    [("SLUS_203.12.Ico", "Ico"), ("slus_203.12 - Ico", "Ico"), ("Ico", "Ico")],
)
def test_title_from_filename(stem: str, title: str):
    assert title_from_filename(stem) == title


@pytest.mark.parametrize(
    ("game_id", "extension"), [("../x", "iso"), ("SLUS_203.12", "exe")]
)
def test_opl_filename_rejects_unsafe_parts(game_id: str, extension: str):
    with pytest.raises(ValueError):
        opl_filename("Jogo", game_id, NamingFormat.MODERN, extension)
