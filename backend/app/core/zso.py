"""Formato ZSO (ZISO/LZ4) usado pelo OPL.

Layout: cabeçalho de 24 bytes, tabela com `total_blocks + 1` índices `uint32`
little-endian e os blocos. No índice, o bit 31 marca um bloco sem compressão e os
bits 0-30 guardam `offset >> align`.
"""

import struct
import sys
from array import array
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Self

import lz4.block

from app.core.files import create_exclusive

MAGIC = b"ZISO"
HEADER = struct.Struct("<4sIQIBBH")
HEADER_SIZE = HEADER.size  # 24
VERSION = 1
DEFAULT_BLOCK_SIZE = 2048

_RAW_FLAG = 0x8000_0000
_OFFSET_MASK = 0x7FFF_FFFF
_MIN_BLOCK_SIZE = 512
_MAX_BLOCK_SIZE = 64 * 1024
_MAX_ALIGN = 11


class ZsoError(Exception):
    """Arquivo ZSO inválido ou corrompido, ou parâmetros impossíveis."""


@dataclass(frozen=True)
class ZsoHeader:
    total_bytes: int
    block_size: int
    version: int
    align: int

    @property
    def total_blocks(self) -> int:
        return -(-self.total_bytes // self.block_size)


def _is_valid_block_size(block_size: int) -> bool:
    return (
        _MIN_BLOCK_SIZE <= block_size <= _MAX_BLOCK_SIZE
        and block_size & (block_size - 1) == 0
    )


def _parse_header(data: bytes) -> ZsoHeader:
    if len(data) < HEADER_SIZE:
        raise ZsoError("arquivo menor que o cabeçalho ZSO")
    magic, header_size, total_bytes, block_size, version, align, _ = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise ZsoError("assinatura ZISO ausente")
    if header_size != HEADER_SIZE:
        raise ZsoError(f"tamanho de cabeçalho inesperado: {header_size}")
    if version != VERSION:
        raise ZsoError(f"versão ZSO não suportada: {version}")
    if not _is_valid_block_size(block_size):
        raise ZsoError(f"tamanho de bloco inválido: {block_size}")
    if align > _MAX_ALIGN:
        raise ZsoError(f"alinhamento inválido: {align}")
    if total_bytes == 0:
        raise ZsoError("imagem vazia")
    return ZsoHeader(total_bytes, block_size, version, align)


class ZsoReader:
    """Leitura aleatória de um `.zso` sem descomprimi-lo em disco."""

    def __init__(self, path: Path) -> None:
        self._file: BinaryIO = path.open("rb")
        try:
            self.header = _parse_header(self._file.read(HEADER_SIZE))
            self._index = self._load_index()
        except BaseException:
            self._file.close()
            raise

    def _load_index(self) -> array:
        entries = self.header.total_blocks + 1
        file_size = self._file.seek(0, 2)
        data_start = HEADER_SIZE + 4 * entries
        # Verificado antes de ler: um cabeçalho forjado não provoca alocação gigante.
        if data_start > file_size:
            raise ZsoError("tabela de índices maior que o arquivo")

        self._file.seek(HEADER_SIZE)
        index = array("I")
        index.frombytes(self._file.read(4 * entries))
        if sys.byteorder == "big":
            index.byteswap()

        previous = data_start
        for value in index:
            offset = (value & _OFFSET_MASK) << self.header.align
            if offset < previous:
                raise ZsoError("índices fora de ordem")
            previous = offset
        if previous > file_size:
            raise ZsoError("arquivo truncado")
        return index

    @property
    def size(self) -> int:
        """Tamanho da imagem descomprimida."""
        return self.header.total_bytes

    def read_block(self, number: int) -> bytes:
        header = self.header
        if not 0 <= number < header.total_blocks:
            raise ZsoError(f"bloco fora da imagem: {number}")
        entry = self._index[number]
        start = (entry & _OFFSET_MASK) << header.align
        end = (self._index[number + 1] & _OFFSET_MASK) << header.align
        expected = min(header.block_size, header.total_bytes - number * header.block_size)
        self._file.seek(start)

        if entry & _RAW_FLAG:
            if end - start < expected:
                raise ZsoError(f"bloco {number} incompleto")
            data = self._file.read(expected)
            if len(data) != expected:
                raise ZsoError(f"bloco {number} incompleto")
            return data

        # Limite do LZ4 para dados incompressíveis, mais o preenchimento.
        limit = expected + expected // 255 + 16 + (1 << header.align)
        if not 0 < end - start <= limit:
            raise ZsoError(f"bloco {number} com tamanho inválido")
        return self._decompress(self._file.read(end - start), expected, number)

    def _decompress(self, payload: bytes, expected: int, number: int) -> bytes:
        # Com align > 0 o trecho pode terminar em bytes de preenchimento.
        for trim in range(min(1 << self.header.align, len(payload))):
            try:
                data = lz4.block.decompress(
                    payload[: len(payload) - trim], uncompressed_size=expected
                )
            except (lz4.block.LZ4BlockError, ValueError):
                continue
            if len(data) == expected:
                return data
        raise ZsoError(f"bloco {number} corrompido")

    def read(self, offset: int, size: int) -> bytes:
        """Até `size` bytes a partir de `offset` (menos, se a imagem acabar antes)."""
        if offset < 0 or size < 0:
            raise ValueError("offset e size não podem ser negativos")
        end = min(offset + size, self.size)
        if offset >= end:
            return b""
        block_size = self.header.block_size
        first = offset // block_size
        last = (end - 1) // block_size
        data = b"".join(self.read_block(number) for number in range(first, last + 1))
        skip = offset - first * block_size
        return data[skip : skip + end - offset]

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def validate_zso_header(path: Path) -> ZsoHeader:
    """Valida cabeçalho e tabela de índices (não descomprime os blocos)."""
    with ZsoReader(path) as reader:
        return reader.header


def verify_zso(path: Path) -> ZsoHeader:
    """Valida o arquivo inteiro, descomprimindo cada bloco em memória."""
    with ZsoReader(path) as reader:
        for number in range(reader.header.total_blocks):
            reader.read_block(number)
        return reader.header


def _choose_align(total_blocks: int, block_size: int) -> int:
    """Menor alinhamento que mantém os offsets em 31 bits, mesmo sem compressão alguma."""
    for align in range(_MAX_ALIGN + 1):
        unit = 1 << align
        data_start = HEADER_SIZE + 4 * (total_blocks + 1)
        worst = data_start + -data_start % unit + total_blocks * (block_size + -block_size % unit)
        if worst >> align <= _OFFSET_MASK:
            return align
    raise ZsoError("imagem grande demais para o formato ZSO")


def compress_iso_to_zso(
    source: Path,
    destination: Path,
    *,
    block_size: int = DEFAULT_BLOCK_SIZE,
    align: int | None = None,
) -> Path:
    """Comprime `source` em `destination`, que não pode existir.

    `align=None` escolhe o alinhamento pelo tamanho da imagem.
    """
    total_bytes = source.stat().st_size
    if total_bytes == 0:
        raise ZsoError("imagem vazia")
    if not _is_valid_block_size(block_size):
        raise ZsoError(f"tamanho de bloco inválido: {block_size}")
    total_blocks = -(-total_bytes // block_size)
    if align is None:
        align = _choose_align(total_blocks, block_size)
    elif not 0 <= align <= _MAX_ALIGN:
        raise ZsoError(f"alinhamento inválido: {align}")
    unit = 1 << align

    index = array("I", bytes(4 * (total_blocks + 1)))
    with source.open("rb") as reader, create_exclusive(destination) as writer:
        writer.write(
            HEADER.pack(MAGIC, HEADER_SIZE, total_bytes, block_size, VERSION, align, 0)
        )
        writer.write(bytes(4 * len(index)))  # reservado; preenchido no final
        position = HEADER_SIZE + 4 * len(index)

        def pad_and_get_offset() -> int:
            nonlocal position
            padding = -position % unit
            writer.write(bytes(padding))
            position += padding
            if position >> align > _OFFSET_MASK:
                raise ZsoError("offset não cabe em 31 bits; use um alinhamento maior")
            return position >> align

        for number in range(total_blocks):
            offset = pad_and_get_offset()
            expected = min(block_size, total_bytes - number * block_size)
            block = reader.read(expected)
            if len(block) != expected:
                raise ZsoError("a origem mudou de tamanho durante a compressão")
            packed = lz4.block.compress(block, mode="high_compression", store_size=False)
            if len(packed) + -len(packed) % unit >= len(block):
                packed = block
                offset |= _RAW_FLAG
            index[number] = offset
            writer.write(packed)
            position += len(packed)

        index[total_blocks] = pad_and_get_offset()
        if sys.byteorder == "big":
            index.byteswap()
        writer.seek(HEADER_SIZE)
        writer.write(index.tobytes())
    return destination


def decompress_zso_to_iso(source: Path, destination: Path) -> Path:
    """Descomprime `source` em `destination`, que não pode existir."""
    with ZsoReader(source) as reader, create_exclusive(destination) as writer:
        for number in range(reader.header.total_blocks):
            writer.write(reader.read_block(number))
    return destination
