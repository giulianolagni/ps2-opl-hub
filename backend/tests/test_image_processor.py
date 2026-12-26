import io
from pathlib import Path

import pytest
from PIL import Image

from app.art import image_processor
from app.art.image_processor import (
    SLOTS,
    ArtSlot,
    ImageError,
    art_path,
    list_game_art,
    render,
    save_art,
)
from tests.fixtures.images import image_bytes

GAME_ID = "SLUS_203.12"
EXPECTED = {
    ArtSlot.COV: ((140, 200), "JPEG", "jpg"),
    ArtSlot.COV2: ((242, 344), "JPEG", "jpg"),
    ArtSlot.BG: ((640, 480), "JPEG", "jpg"),
    ArtSlot.ICO: ((64, 64), "PNG", "png"),
    ArtSlot.LGO: ((300, 125), "PNG", "png"),
    ArtSlot.SCR: ((250, 188), "JPEG", "jpg"),
}


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize("slot", list(ArtSlot))
@pytest.mark.parametrize(
    ("width", "height", "fmt", "mode"),
    [
        (1000, 100, "PNG", "RGBA"),
        (50, 900, "PNG", "RGB"),
        (333, 333, "JPEG", "RGB"),
        (90, 60, "GIF", "P"),
        (64, 64, "BMP", "RGB"),
        (100, 100, "WEBP", "RGBA"),
        (80, 80, "PNG", "L"),
    ],
)
def test_exact_size_and_format(
    tmp_path: Path, slot: ArtSlot, width: int, height: int, fmt: str, mode: str
):
    size, output_format, extension = EXPECTED[slot]
    color = 5 if mode in ("P", "L") else "red"

    path = save_art(
        tmp_path, GAME_ID, slot, image_bytes(width, height, fmt=fmt, mode=mode, color=color)
    )

    assert path == (tmp_path / "ART" / f"{GAME_ID}_{slot.value}.{extension}").resolve()
    with Image.open(path) as image:
        assert (image.size, image.format) == (size, output_format)
        assert image.mode == ("RGBA" if output_format == "PNG" else "RGB")
    assert set(SLOTS) == set(EXPECTED)


@pytest.mark.parametrize("slot", [ArtSlot.ICO, ArtSlot.LGO])
def test_png_slots_keep_transparency(slot: ArtSlot):
    source = image_bytes(100, 400, mode="RGBA", color=(0, 255, 0, 128))

    image = opened(render(source, slot))

    assert image.getpixel((0, 0))[3] == 0  # sobra lateral transparente
    assert image.getpixel((image.width // 2, image.height // 2))[3] == 128


def test_upload_is_always_reencoded(tmp_path: Path):
    ready = image_bytes(140, 200, fmt="JPEG")

    path = save_art(tmp_path, GAME_ID, ArtSlot.COV, ready + b"LIXO-ANEXADO")

    assert b"LIXO-ANEXADO" not in path.read_bytes()


def test_jpeg_slot_flattens_transparency_on_black():
    image = opened(render(image_bytes(mode="RGBA", color=(255, 0, 0, 0)), ArtSlot.COV))

    assert max(image.getpixel((70, 100))) < 10


@pytest.mark.parametrize(
    "data", [b"", b"nao e imagem", image_bytes(500, 500)[:100], b"%PDF-1.7 ..."]
)
def test_rejects_corrupt_input(tmp_path: Path, data: bytes):
    with pytest.raises(ImageError):
        save_art(tmp_path, GAME_ID, ArtSlot.COV, data)
    assert not list(tmp_path.rglob("*.*"))


def test_rejects_decompression_bomb(monkeypatch: pytest.MonkeyPatch):
    # PNG minúsculo em bytes, enorme em pixels.
    bomb = image_bytes(6000, 6000, mode="1", color=0)
    assert len(bomb) < 100_000

    with pytest.raises(ImageError, match="pixels"):
        render(bomb, ArtSlot.COV)

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)  # o limite do próprio Pillow
    with pytest.raises(ImageError):
        render(image_bytes(100, 100), ArtSlot.COV)


def test_rejects_too_many_bytes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(image_processor, "MAX_IMAGE_BYTES", 10)

    with pytest.raises(ImageError, match="bytes"):
        render(image_bytes(), ArtSlot.COV)


@pytest.mark.parametrize(
    "game_id",
    ["../../evil", "SLUS_203.12/../x", "SLUS_203.12\n", "slus_203.12", "/SLUS_203.12", ""],
)
def test_rejects_invalid_game_id(tmp_path: Path, game_id: str):
    with pytest.raises(ValueError):
        save_art(tmp_path, game_id, ArtSlot.COV, image_bytes())
    with pytest.raises(ValueError):
        list_game_art(tmp_path, game_id)


def test_rejects_art_directory_linked_outside(tmp_path: Path):
    library, outside = tmp_path / "lib", tmp_path / "outside"
    library.mkdir()
    outside.mkdir()
    try:
        (library / "ART").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("sem permissão para criar links simbólicos")

    with pytest.raises(ValueError):
        art_path(library, GAME_ID, ArtSlot.COV)


def test_list_game_art_and_overwrite(tmp_path: Path):
    path = save_art(tmp_path, GAME_ID, ArtSlot.COV2, image_bytes())
    assert list_game_art(tmp_path, GAME_ID) == {ArtSlot.COV2: path}

    before = path.read_bytes()
    save_art(tmp_path, GAME_ID, ArtSlot.COV2, image_bytes(color="blue"), overwrite=False)
    assert path.read_bytes() == before
    save_art(tmp_path, GAME_ID, ArtSlot.COV2, image_bytes(color="blue"))
    assert path.read_bytes() != before
    assert [file.name for file in (tmp_path / "ART").iterdir()] == [path.name]
