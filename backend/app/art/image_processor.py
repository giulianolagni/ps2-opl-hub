"""Converte imagens para os slots de arte do OPL, em `PS2SMB/ART/`."""

import io
import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from PIL import Image, ImageOps

from app.art.paths import library_target, validate_game_id, write_atomic

logger = logging.getLogger(__name__)

ART_DIR_NAME = "ART"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
_INPUT_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "ICO")


class ImageError(Exception):
    """Entrada que não é uma imagem utilizável."""


class ArtSlot(StrEnum):
    COV = "COV"
    COV2 = "COV2"
    BG = "BG"
    ICO = "ICO"
    LGO = "LGO"
    SCR = "SCR"


@dataclass(frozen=True)
class SlotSpec:
    width: int
    height: int
    format: str

    @property
    def extension(self) -> str:
        return "png" if self.format == "PNG" else "jpg"


SLOTS: dict[ArtSlot, SlotSpec] = {
    ArtSlot.COV: SlotSpec(140, 200, "JPEG"),
    ArtSlot.COV2: SlotSpec(242, 344, "JPEG"),
    ArtSlot.BG: SlotSpec(640, 480, "JPEG"),
    ArtSlot.ICO: SlotSpec(64, 64, "PNG"),
    ArtSlot.LGO: SlotSpec(300, 125, "PNG"),
    ArtSlot.SCR: SlotSpec(250, 188, "JPEG"),
}


def art_filename(game_id: str, slot: ArtSlot) -> str:
    return f"{validate_game_id(game_id)}_{slot.value}.{SLOTS[slot].extension}"


def art_path(smb_dir: Path, game_id: str, slot: ArtSlot) -> Path:
    return library_target(smb_dir, ART_DIR_NAME, art_filename(game_id, slot))


def _decode(data: bytes) -> Image.Image:
    """Imagem RGBA já decodificada, com a orientação EXIF aplicada."""
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageError("imagem maior que o limite de bytes")
    try:
        with Image.open(io.BytesIO(data), formats=_INPUT_FORMATS) as source:
            # As dimensões vêm do cabeçalho: conferidas antes de descomprimir.
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise ImageError("imagem maior que o limite de pixels")
            source.load()
            return ImageOps.exif_transpose(source).convert("RGBA")
    except ImageError:
        raise
    except Exception as exc:  # o Pillow levanta vários tipos para dados corrompidos
        raise ImageError(f"imagem inválida ou corrompida ({type(exc).__name__})") from exc


def render(data: bytes, slot: ArtSlot) -> bytes:
    """Converte `data` para as dimensões e o formato exatos do slot.

    Slots JPEG preenchem o quadro (corte central). ICO e LGO cabem inteiros sobre
    um fundo transparente.
    """
    spec = SLOTS[slot]
    size = (spec.width, spec.height)
    image = _decode(data)
    output = io.BytesIO()
    if spec.format == "PNG":
        fitted = ImageOps.contain(image, size, Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
        canvas.paste(fitted, ((spec.width - fitted.width) // 2, (spec.height - fitted.height) // 2))
        canvas.save(output, "PNG", optimize=True)
    else:
        flat = Image.new("RGBA", image.size, (0, 0, 0, 255))
        flat.alpha_composite(image)
        fitted = ImageOps.fit(flat.convert("RGB"), size, Image.Resampling.LANCZOS)
        fitted.save(output, "JPEG", quality=90, progressive=False)
    return output.getvalue()


def save_art(
    smb_dir: Path,
    game_id: str,
    slot: ArtSlot,
    data: bytes,
    *,
    overwrite: bool = True,
) -> Path:
    """Converte e grava a arte. Com `overwrite=False`, mantém a que já existir."""
    target = art_path(smb_dir, game_id, slot)
    if not overwrite and target.is_file():
        return target
    return write_rendered(smb_dir, game_id, slot, render(data, slot), overwrite=overwrite)


def write_rendered(
    smb_dir: Path,
    game_id: str,
    slot: ArtSlot,
    rendered: bytes,
    *,
    overwrite: bool = True,
) -> Path:
    """Grava a saída de `render` sem recomprimir. Nunca passe bytes de origem externa."""
    target = art_path(smb_dir, game_id, slot)
    if overwrite or not target.is_file():
        write_atomic(target, rendered)
    return target


def list_game_art(smb_dir: Path, game_id: str) -> dict[ArtSlot, Path]:
    """Artes existentes do jogo, por nome exato (`COV` não confunde com `COV2`)."""
    found: dict[ArtSlot, Path] = {}
    for slot in ArtSlot:
        path = art_path(smb_dir, game_id, slot)
        if path.is_file():
            found[slot] = path
    return found
