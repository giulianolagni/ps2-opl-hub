import random
import struct
from pathlib import Path

import pytest

from app.core import zso
from app.core.iso_reader import IsoError, MediaType, read_iso_info
from tests.fixtures import iso_builder


def sample_data(size: int = 40 * 2048 + 100) -> bytes:
    """Mistura blocos compressíveis e incompressíveis, com último bloco parcial."""
    generator = random.Random(7)
    chunks = [
        generator.randbytes(2048) if number % 3 == 0 else bytes([number % 251]) * 2048
        for number in range(size // 2048 + 1)
    ]
    return b"".join(chunks)[:size]


def write_zso(tmp_path: Path, data: bytes, **options) -> Path:
    source = tmp_path / "source.iso"
    source.write_bytes(data)
    return zso.compress_iso_to_zso(source, tmp_path / "image.zso", **options)


def test_header_layout(tmp_path: Path):
    data = sample_data()
    path = write_zso(tmp_path, data)
    raw = path.read_bytes()

    assert zso.HEADER.size == 24
    assert struct.unpack_from("<4sIQIBBH", raw) == (b"ZISO", 24, len(data), 2048, 1, 0, 0)
    blocks = 41
    index = struct.unpack_from(f"<{blocks + 1}I", raw, 24)
    assert index[0] & 0x7FFFFFFF == 24 + 4 * (blocks + 1)
    assert index[-1] == len(raw)
    assert index[0] & 0x80000000  # bloco aleatório: armazenado sem compressão
    assert not index[1] & 0x80000000
    assert len(raw) < len(data)


@pytest.mark.parametrize("align", [None, 0, 2, 4, 11])
def test_round_trip_is_identical(tmp_path: Path, align: int | None):
    data = sample_data()
    path = write_zso(tmp_path, data, align=align)

    zso.verify_zso(path)
    output = zso.decompress_zso_to_iso(path, tmp_path / "out.iso")

    assert output.read_bytes() == data


def test_random_access(tmp_path: Path):
    data = sample_data()

    with zso.ZsoReader(write_zso(tmp_path, data, align=3)) as reader:
        assert reader.size == len(data)
        for offset, size in [(0, 10), (2040, 20), (4096, 8192), (len(data) - 5, 50)]:
            assert reader.read(offset, size) == data[offset : offset + size]
        assert reader.read(len(data), 10) == b""


def test_reads_system_cnf_from_zso(tmp_path: Path, game_id: str, media: iso_builder.Media):
    path = write_zso(tmp_path, iso_builder.build_iso(game_id, media=media))

    info = read_iso_info(path)

    assert info.game_id == game_id
    assert info.media == MediaType(media.value)
    assert info.size_bytes == (tmp_path / "source.iso").stat().st_size
    assert sorted(file.name for file in tmp_path.iterdir()) == ["image.zso", "source.iso"]


def test_invalid_iso_inside_zso(tmp_path: Path):
    with pytest.raises(IsoError):
        read_iso_info(write_zso(tmp_path, sample_data()))


def test_align_grows_with_image_size():
    assert zso._choose_align(1000, 2048) == 0
    assert zso._choose_align(4_000_000, 2048) == 2  # DVD dual layer, ~7,6 GiB


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (0, b"CISO"),
        (4, struct.pack("<I", 28)),
        (8, struct.pack("<Q", 0)),
        (8, struct.pack("<Q", 2**62)),  # índice maior que o arquivo
        (16, struct.pack("<I", 0)),
        (16, struct.pack("<I", 3000)),
        (20, b"\x09"),
        (21, b"\x20"),
        (24, struct.pack("<I", 0x7FFFFFFF)),  # índice fora do arquivo
        (28, struct.pack("<I", 0)),  # índice fora de ordem
    ],
)
def test_rejects_corrupted_header(tmp_path: Path, offset: int, value: bytes):
    path = write_zso(tmp_path, sample_data())
    raw = bytearray(path.read_bytes())
    raw[offset : offset + len(value)] = value
    path.write_bytes(raw)

    with pytest.raises(zso.ZsoError):
        zso.validate_zso_header(path)


@pytest.mark.parametrize("size", [0, 10, 24, 100])
def test_rejects_truncated_header(tmp_path: Path, size: int):
    path = write_zso(tmp_path, sample_data())
    path.write_bytes(path.read_bytes()[:size])

    with pytest.raises(zso.ZsoError):
        zso.validate_zso_header(path)


def test_rejects_truncated_data(tmp_path: Path):
    path = write_zso(tmp_path, sample_data())
    path.write_bytes(path.read_bytes()[:-1])

    with pytest.raises(zso.ZsoError):
        zso.validate_zso_header(path)


def test_corrupted_block_is_detected_and_leaves_no_output(tmp_path: Path):
    path = write_zso(tmp_path, sample_data())
    raw = bytearray(path.read_bytes())
    start = struct.unpack_from("<I", raw, 24 + 4)[0] & 0x7FFFFFFF  # bloco 1, comprimido
    raw[start : start + 4] = b"\x00\x00\x00\x00"
    path.write_bytes(raw)

    with pytest.raises(zso.ZsoError):
        zso.verify_zso(path)
    with pytest.raises(zso.ZsoError):
        zso.decompress_zso_to_iso(path, tmp_path / "out.iso")
    assert not (tmp_path / "out.iso").exists()


def test_never_overwrites(tmp_path: Path):
    path = write_zso(tmp_path, sample_data())
    original = path.read_bytes()

    with pytest.raises(FileExistsError):
        zso.compress_iso_to_zso(tmp_path / "source.iso", path)

    assert path.read_bytes() == original
