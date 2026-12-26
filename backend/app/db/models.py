"""Registros persistidos no catálogo."""

from dataclasses import dataclass
from enum import StrEnum


class JobStatus(StrEnum):
    PROCESSING = "processing"
    DONE = "done"
    ERROR = "error"


class JobStage(StrEnum):
    QUEUED = "queued"
    EXTRACTING = "extracting"
    CONVERTING = "converting"
    READING = "reading"
    COMPRESSING = "compressing"
    INSTALLING = "installing"
    DONE = "done"
    QUARANTINED = "quarantined"
    FAILED = "failed"
    """Falhou por problema do ambiente; o arquivo continua na inbox."""


@dataclass(frozen=True)
class Game:
    game_id: str
    title: str
    relative_path: str
    """Relativo a `smb_dir`, com `/` como separador."""
    media: str
    format: str
    size_bytes: int
    """Tamanho da imagem descomprimida."""
    file_size_bytes: int
    vmode: str
    version: str | None = None
    has_cover: bool = False
    art_pending: bool = True
    job_id: int | None = None
    id: int | None = None
    created_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class InboxJob:
    id: int
    source_name: str
    status: JobStatus
    stage: JobStage
    progress: int
    error: str | None
    quarantine_path: str | None
    created_at: str
    updated_at: str
