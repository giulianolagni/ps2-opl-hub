"""Rotas da inbox: fila, envio e processamento."""

import asyncio
import logging
import os
import uuid
from dataclasses import asdict
from pathlib import Path, PureWindowsPath

from fastapi import APIRouter, Depends, HTTPException, UploadFile

from app.api.deps import get_app_settings, get_database, get_inbox_processor
from app.api.schemas import game_out
from app.config import Settings
from app.core.files import CHUNK_SIZE
from app.db.database import Database
from app.services.inbox_processor import (
    QUARANTINE_DIR_NAME,
    SUPPORTED_SUFFIXES,
    WORK_DIR_NAME,
    InboxProcessor,
)
from app.services.watcher import process_ready

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/inbox", tags=["inbox"])

UPLOAD_SUFFIXES = (*SUPPORTED_SUFFIXES, ".bin")
MAX_NAME_BYTES = 200
MAX_SETTLE_SECONDS = 1.0


def safe_upload_name(name: str | None) -> str:
    """O nome é recusado, nunca reescrito: um `.cue` cita o `.bin` pelo nome exato."""
    if (
        not name
        or name.startswith(".")
        or name[-1] in ". "
        or any(char in '<>:"/\\|?*' or not char.isprintable() for char in name)
        or len(name.encode("utf-8", "replace")) > MAX_NAME_BYTES
        # Cobre os nomes reservados do Windows (CON, NUL, COM1...).
        or PureWindowsPath(name.split(".")[0].rstrip() + ".x").stem.upper()
        in {"CON", "PRN", "AUX", "NUL", *(f"{p}{n}" for p in ("COM", "LPT") for n in range(10))}
    ):
        raise HTTPException(400, "nome de arquivo inválido")
    if Path(name).suffix.lower() not in UPLOAD_SUFFIXES:
        raise HTTPException(400, f"extensão não suportada; use {', '.join(UPLOAD_SUFFIXES)}")
    return name


def _quarantined(inbox_dir: Path) -> list[dict[str, object]]:
    folder = inbox_dir / QUARANTINE_DIR_NAME
    if not folder.is_dir():
        return []
    return [
        {"name": file.name, "size_bytes": file.lstat().st_size}
        for file in sorted(folder.iterdir())
        if file.is_file()
    ]


@router.get("/jobs")
async def list_jobs(
    database: Database = Depends(get_database),
    processor: InboxProcessor = Depends(get_inbox_processor),
) -> dict[str, list[dict[str, object]]]:
    jobs = []
    for job in reversed(await database.list_jobs()):
        data = asdict(job)
        path = data.pop("quarantine_path")
        data["quarantine_file"] = Path(path).name if path else None
        jobs.append(data)
    return {
        "jobs": jobs,
        "quarantine": await asyncio.to_thread(_quarantined, processor.inbox_dir),
    }


@router.post("/upload", status_code=201)
async def upload(
    file: UploadFile,
    processor: InboxProcessor = Depends(get_inbox_processor),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, object]:
    """Grava em `inbox/.tmp/` e só então renomeia: o watcher nunca vê meio arquivo."""
    name = safe_upload_name(file.filename)
    target = processor.inbox_dir / name
    conflict = HTTPException(409, f"já existe um arquivo {name} na inbox")
    if target.exists() or target.is_symlink():
        raise conflict

    staging = processor.inbox_dir / WORK_DIR_NAME
    partial = staging / f"upload-{uuid.uuid4().hex}.part"
    size = 0
    try:
        staging.mkdir(parents=True, exist_ok=True)
        with partial.open("xb") as handle:
            while chunk := await file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise HTTPException(413, "arquivo maior que o limite de envio")
                await asyncio.to_thread(handle.write, chunk)
        # Sem `await` entre a conferência e o rename: no POSIX ele sobrescreveria.
        if target.exists() or target.is_symlink():
            raise conflict
        os.rename(partial, target)
    except OSError as exc:
        logger.warning("falha ao receber %s: %s", name, exc)
        raise HTTPException(507, f"não foi possível gravar o arquivo: {exc.strerror}") from exc
    finally:
        partial.unlink(missing_ok=True)
    return {"name": name, "size_bytes": size}


@router.post("/process")
async def process(
    processor: InboxProcessor = Depends(get_inbox_processor),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, list[dict[str, object]]]:
    settle = min(processor.settings.inbox_stability_seconds, MAX_SETTLE_SECONDS)
    results = await process_ready(processor, settle)
    return {
        "processed": [
            {
                "job_id": result.job_id,
                "status": result.status,
                "error": result.error,
                "retained": result.retained,
                "games": [game_out(settings, game) for game in result.games],
            }
            for result in results
        ]
    }
