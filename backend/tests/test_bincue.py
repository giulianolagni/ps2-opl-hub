from pathlib import Path

import pytest

from app.core.bincue import CueError, TrackMode, convert_bin_to_iso, parse_cue
from tests.fixtures import iso_builder

CD_ISO = iso_builder.build_iso(media=iso_builder.Media.CD)


def write_cue(directory: Path, text: str, name: str = "game.cue") -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def test_converts_bin_to_iso(bin_cue: tuple[Path, Path], bin_mode: int, tmp_path: Path):
    bin_path, cue_path = bin_cue

    sheet = parse_cue(cue_path)
    output = convert_bin_to_iso(cue_path, tmp_path / "out.iso")

    assert sheet.mode == f"MODE{bin_mode}/2352"
    assert sheet.bin_path == bin_path
    assert output.read_bytes() == CD_ISO


def test_converts_mode1_2048(tmp_path: Path):
    (tmp_path / "game.bin").write_bytes(CD_ISO)
    cue = write_cue(
        tmp_path, "FILE game.bin BINARY\nTRACK 01 MODE1/2048\nINDEX 01 00:00:00\n"
    )

    assert parse_cue(cue).mode is TrackMode.MODE1_2048
    assert convert_bin_to_iso(cue, tmp_path / "out.iso").read_bytes() == CD_ISO


def test_conversion_spans_several_chunks(tmp_path: Path):
    _, cue = iso_builder.write_bin_cue(tmp_path, total_sectors=1300)

    output = convert_bin_to_iso(cue, tmp_path / "out.iso")

    assert output.read_bytes() == iso_builder.build_iso(
        media=iso_builder.Media.CD, total_sectors=1300
    )


@pytest.mark.parametrize(("index0", "sectors"), [("INDEX 00 00:00:32\n", 32), ("", 34)])
def test_stops_at_audio_track(tmp_path: Path, index0: str, sectors: int):
    raw = iso_builder.iso_to_raw(CD_ISO) + bytes([0x55]) * 2352 * 10
    (tmp_path / "game.bin").write_bytes(raw)
    cue = write_cue(
        tmp_path,
        'FILE "game.bin" BINARY\nTRACK 01 MODE2/2352\nINDEX 01 00:00:00\n'
        f"TRACK 02 AUDIO\n{index0}INDEX 01 00:00:34\n",
    )

    output = convert_bin_to_iso(cue, tmp_path / "out.iso")

    assert output.stat().st_size == sectors * 2048


def test_multi_file_cue_uses_data_file(tmp_path: Path):
    cue = write_cue(
        tmp_path,
        'FILE "data.bin" BINARY\n TRACK 01 MODE2/2352\n  INDEX 01 00:00:00\n'
        'FILE "audio.bin" BINARY\n TRACK 02 AUDIO\n  INDEX 01 00:00:00\n',
    )

    sheet = parse_cue(cue)

    assert [file.name for file in sheet.files] == ["data.bin", "audio.bin"]
    assert sheet.bin_path.name == "data.bin"
    assert sheet.end_sector is None


@pytest.mark.parametrize(
    "name",
    [
        "../outside.bin",
        "..\\outside.bin",
        "sub/game.bin",
        "/etc/outside.bin",
        "C:\\outside.bin",
        "C:outside.bin",
        "\\\\server\\share\\outside.bin",
        "game.bin:stream.bin",
        "..",
        "",
        "other.iso",
    ],
)
def test_rejects_unsafe_references(tmp_path: Path, name: str):
    directory = tmp_path / "inbox"
    directory.mkdir()
    (tmp_path / "outside.bin").write_bytes(iso_builder.iso_to_raw(CD_ISO))
    cue = write_cue(directory, f'FILE "{name}" BINARY\nTRACK 01 MODE2/2352\n')

    with pytest.raises(CueError):
        convert_bin_to_iso(cue, directory / "out.iso")
    assert not (directory / "out.iso").exists()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "TRACK 01 MODE1/2352\n",
        "FILE game.bin BINARY\n",
        "FILE game.bin BINARY\nTRACK 01 AUDIO\n",
        "FILE game.bin WAVE\nTRACK 01 MODE1/2352\n",
        "FILE game.bin BINARY\nTRACK 01 MODE1/2352\nINDEX 01 xx\n",
        "x" * 70_000,
    ],
)
def test_rejects_malformed_cue(tmp_path: Path, text: str):
    with pytest.raises(CueError):
        parse_cue(write_cue(tmp_path, text))


@pytest.mark.parametrize("size", [None, 0, 2352 * 20 + 1])
def test_rejects_missing_or_incomplete_bin(tmp_path: Path, size: int | None):
    bin_path, cue = iso_builder.write_bin_cue(tmp_path)
    if size is None:
        bin_path.unlink()
    else:
        bin_path.write_bytes(bytes(size))

    with pytest.raises(CueError):
        convert_bin_to_iso(cue, tmp_path / "out.iso")
    assert not (tmp_path / "out.iso").exists()


def test_accepts_bom(tmp_path: Path):
    cue = tmp_path / "game.cue"
    cue.write_text("FILE game.bin BINARY\nTRACK 01 MODE1/2352\n", encoding="utf-8-sig")

    assert parse_cue(cue).mode is TrackMode.MODE1_2352
