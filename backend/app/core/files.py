"""Utilitários de arquivo compartilhados."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

CHUNK_SIZE = 1024 * 1024


@contextmanager
def create_exclusive(path: Path) -> Iterator[BinaryIO]:
    """Cria `path` para escrita, sem sobrescrever; apaga o arquivo parcial em caso de erro."""
    with path.open("xb") as handle:
        try:
            yield handle
        except BaseException:
            handle.close()
            path.unlink(missing_ok=True)
            raise
