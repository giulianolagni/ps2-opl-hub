"""Conversão da trilha de dados de um `.bin/.cue` para `.iso`."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.core.files import create_exclusive

USER_DATA_SIZE = 2048

_MAX_CUE_BYTES = 64 * 1024
_SECTORS_PER_CHUNK = 512
_DATA_SUFFIXES = (".bin", ".img")
# Extensões que um FILE pode ter. Impede que um .cue "consuma" outro tipo de arquivo.
_ALLOWED_SUFFIXES = (*_DATA_SUFFIXES, ".raw", ".wav", ".mp3", ".ogg", ".flac")

_FILE_RE = re.compile(r'^FILE\s+(?:"(?P<quoted>[^"]*)"|(?P<bare>\S+))\s+(?P<type>\S+)$', re.I)
_TRACK_RE = re.compile(r"^TRACK\s+\d+\s+(?P<mode>\S+)$", re.I)
_INDEX_RE = re.compile(r"^INDEX\s+(?P<number>\d+)\s+(\d{1,3}):(\d{2}):(\d{2})$", re.I)


class CueError(Exception):
    """`.cue` malformado, inseguro, não suportado ou inconsistente com o `.bin`."""


class TrackMode(StrEnum):
    MODE1_2352 = "MODE1/2352"
    MODE2_2352 = "MODE2/2352"
    MODE1_2048 = "MODE1/2048"


# modo -> (tamanho do setor no .bin, offset dos dados de usuário)
_LAYOUT = {
    TrackMode.MODE1_2352: (2352, 16),
    TrackMode.MODE2_2352: (2352, 24),  # Form 1
    TrackMode.MODE1_2048: (2048, 0),
}


@dataclass(frozen=True)
class CueSheet:
    bin_path: Path
    """Arquivo com a trilha de dados."""
    files: tuple[Path, ...]
    """Todos os arquivos referenciados, inclusive o de dados."""
    mode: TrackMode
    start_sector: int
    end_sector: int | None
    """Primeiro setor depois da trilha de dados; `None` = até o fim do arquivo."""


@dataclass
class _Track:
    mode: str
    file_number: int
    indexes: dict[int, int] = field(default_factory=dict)


def _resolve_reference(name: str, directory: Path) -> Path:
    """Aceita apenas um nome simples de arquivo, dentro de `directory`."""
    unsafe = (
        name in ("", ".", "..")
        or "\x00" in name
        or ":" in name
        or PureWindowsPath(name).name != name
        or PurePosixPath(name).name != name
    )
    if unsafe:
        raise CueError(f"referência insegura no .cue: {name!r}")
    resolved = (directory / name).resolve()
    if not resolved.is_relative_to(directory.resolve()):
        raise CueError(f"referência fora do diretório do .cue: {name!r}")
    if resolved.suffix.lower() not in _ALLOWED_SUFFIXES:
        raise CueError(f"tipo de arquivo não permitido no .cue: {name!r}")
    return directory / name


def _read_text(cue_path: Path) -> str:
    with cue_path.open("rb") as handle:
        data = handle.read(_MAX_CUE_BYTES + 1)
    if len(data) > _MAX_CUE_BYTES:
        raise CueError(".cue grande demais")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_cue(cue_path: Path) -> CueSheet:
    """Interpreta o `.cue`. Não exige que os arquivos referenciados já existam."""
    files: list[Path] = []
    file_types: list[str] = []
    tracks: list[_Track] = []

    for raw_line in _read_text(cue_path).splitlines():
        line = raw_line.strip()
        keyword = line.split(maxsplit=1)[0].upper() if line else ""
        if keyword == "FILE":
            match = _FILE_RE.match(line)
            if match is None:
                raise CueError("linha FILE malformada")
            name = match["quoted"] if match["quoted"] is not None else match["bare"]
            files.append(_resolve_reference(name, cue_path.parent))
            file_types.append(match["type"].upper())
        elif keyword == "TRACK":
            match = _TRACK_RE.match(line)
            if match is None or not files:
                raise CueError("linha TRACK malformada ou antes de FILE")
            tracks.append(_Track(match["mode"].upper(), len(files) - 1))
        elif keyword == "INDEX":
            match = _INDEX_RE.match(line)
            if match is None or not tracks:
                raise CueError("linha INDEX malformada ou antes de TRACK")
            minutes, seconds, frames = (int(value) for value in match.groups()[1:])
            tracks[-1].indexes[int(match["number"])] = (minutes * 60 + seconds) * 75 + frames

    if not tracks:
        raise CueError(".cue sem trilhas")
    data_track = tracks[0]
    if data_track.mode not in set(TrackMode):
        raise CueError(f"modo de trilha não suportado: {data_track.mode[:20]!r}")
    bin_path = files[data_track.file_number]
    if file_types[data_track.file_number] != "BINARY":
        raise CueError("a trilha de dados precisa ser FILE ... BINARY")
    if bin_path.suffix.lower() not in _DATA_SUFFIXES:
        raise CueError("a trilha de dados precisa ser um .bin ou .img")

    end_sector = None
    if len(tracks) > 1 and tracks[1].file_number == data_track.file_number:
        following = tracks[1].indexes
        end_sector = following.get(0, following.get(1))
        if end_sector is None:
            raise CueError("trilha seguinte sem INDEX")
    start_sector = data_track.indexes.get(1, 0)
    if end_sector is not None and end_sector <= start_sector:
        raise CueError("trilhas fora de ordem")

    return CueSheet(
        bin_path=bin_path,
        files=tuple(dict.fromkeys(files)),
        mode=TrackMode(data_track.mode),
        start_sector=start_sector,
        end_sector=end_sector,
    )


def convert_bin_to_iso(cue_path: Path, destination: Path) -> Path:
    """Extrai os dados de usuário da trilha de dados para `destination` (novo), em blocos."""
    sheet = parse_cue(cue_path)
    if not sheet.bin_path.is_file():
        raise CueError(f"arquivo referenciado não encontrado: {sheet.bin_path.name!r}")

    sector_size, data_offset = _LAYOUT[sheet.mode]
    total_sectors, remainder = divmod(sheet.bin_path.stat().st_size, sector_size)
    if remainder:
        raise CueError(f"tamanho do .bin não é múltiplo de {sector_size} (incompleto?)")
    end = total_sectors if sheet.end_sector is None else sheet.end_sector
    if not sheet.start_sector < end <= total_sectors:
        raise CueError("o .bin é menor que o descrito no .cue")

    with sheet.bin_path.open("rb") as reader, create_exclusive(destination) as writer:
        reader.seek(sheet.start_sector * sector_size)
        pending = end - sheet.start_sector
        while pending:
            count = min(pending, _SECTORS_PER_CHUNK)
            chunk = reader.read(count * sector_size)
            if len(chunk) != count * sector_size:
                raise CueError("o .bin mudou de tamanho durante a conversão")
            view = memoryview(chunk)
            writer.write(
                b"".join(
                    view[start + data_offset : start + data_offset + USER_DATA_SIZE]
                    for start in range(0, len(chunk), sector_size)
                )
            )
            pending -= count
    return destination
