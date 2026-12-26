"""Imagens sintéticas para os testes de artes."""

import io

from PIL import Image


def image_bytes(
    width: int = 300,
    height: int = 300,
    *,
    fmt: str = "PNG",
    mode: str = "RGB",
    color: str | tuple[int, ...] = "red",
) -> bytes:
    output = io.BytesIO()
    Image.new(mode, (width, height), color).save(output, fmt)
    return output.getvalue()
