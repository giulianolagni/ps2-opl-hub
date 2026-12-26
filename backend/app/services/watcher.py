"""Observa `inbox/` e processa cada arquivo depois que ele para de mudar.

O `watchdog` só avisa que há um candidato; a decisão de processar é do laço
assíncrono, que acompanha tamanho e data até ficarem estáveis. A `inbox/` também é
varrida periodicamente: em um bind mount do Docker Desktop (Windows/macOS), as
cópias feitas pelo hospedeiro não geram eventos dentro do container.
"""

import asyncio
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Self

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver

from app.core import bincue
from app.db.models import JobStatus
from app.services.inbox_processor import (
    APPLE_DOUBLE_PREFIX,
    SUPPORTED_SUFFIXES,
    InboxProcessor,
    ProcessResult,
)

logger = logging.getLogger(__name__)

Signature = tuple[tuple[str, int, int], ...]


def _is_openable(path: Path) -> bool:
    """No Windows, falha enquanto quem copia mantém o arquivo sem compartilhamento."""
    mode = "r+b" if os.access(path, os.W_OK) else "rb"
    try:
        with path.open(mode):
            return True
    except OSError:
        return False


def _file_group(path: Path) -> list[Path] | None:
    """Arquivos que precisam estar completos; `None` se ainda falta algum."""
    if path.suffix.lower() != ".cue" or path.is_symlink():
        return [path]
    try:
        sheet = bincue.parse_cue(path)
    except bincue.CueError:
        return [path]  # o processador rejeita assim que o .cue parar de mudar
    if not all(file.is_file() for file in sheet.files):
        return None
    return [path, *sheet.files]


class StabilityTracker:
    """Considera pronto o que não muda há `stability_seconds`."""

    def __init__(
        self, stability_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._stability_seconds = stability_seconds
        self._clock = clock
        self._seen: dict[Path, tuple[Signature, float]] = {}

    def ready_signature(self, path: Path) -> Signature | None:
        """Assinatura do candidato se ele estiver pronto; caso contrário, `None`."""
        try:
            group = _file_group(path)
            if group is None:
                self._seen.pop(path, None)
                return None
            stats = [(file, file.lstat()) for file in group]
        except OSError:
            self._seen.pop(path, None)
            return None

        signature = tuple((file.name, info.st_size, info.st_mtime_ns) for file, info in stats)
        previous = self._seen.get(path)
        now = self._clock()
        if previous is None or previous[0] != signature:
            self._seen[path] = (signature, now)
            return None
        if now - previous[1] < self._stability_seconds:
            return None
        if not all(file.is_symlink() or _is_openable(file) for file in group):
            return None
        return signature

    def forget(self, path: Path) -> None:
        self._seen.pop(path, None)


async def process_ready(processor: InboxProcessor, settle_seconds: float) -> list[ProcessResult]:
    """Processa já o que está completo na inbox, sem esperar o watcher.

    Um arquivo que mude durante `settle_seconds` ainda está sendo copiado e fica.
    """
    candidates = sorted(
        path
        for path in processor.inbox_dir.iterdir()
        if path.suffix.lower() in SUPPORTED_SUFFIXES
        and not path.name.startswith(APPLE_DOUBLE_PREFIX)
        and (path.is_symlink() or path.is_file())
    )
    tracker = StabilityTracker(0)
    for path in candidates:
        tracker.ready_signature(path)
    await asyncio.sleep(settle_seconds)
    results = []
    for path in candidates:
        if tracker.ready_signature(path) is not None:
            result = await processor.process_if_present(path)
            if result is not None:
                results.append(result)
    return results


class _Handler(FileSystemEventHandler):
    """Roda na thread do watchdog; só repassa caminhos ao laço asyncio."""

    def __init__(self, loop: asyncio.AbstractEventLoop, notify: Callable[[Path], None]) -> None:
        self._loop = loop
        self._notify = notify

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory or event.event_type not in ("created", "modified", "moved", "closed"):
            return
        raw = event.dest_path if event.event_type == "moved" else event.src_path
        if raw and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._notify, Path(os.fsdecode(raw)))


class InboxWatcher:
    def __init__(
        self,
        processor: InboxProcessor,
        *,
        stability_seconds: float | None = None,
        poll_interval: float | None = None,
        rescan_interval: float = 5.0,
    ) -> None:
        if stability_seconds is None:
            stability_seconds = processor.settings.inbox_stability_seconds
        self.processor = processor
        self._tracker = StabilityTracker(stability_seconds)
        self._poll_interval = poll_interval or max(0.05, min(1.0, stability_seconds / 2))
        self._rescan_interval = rescan_interval
        self._pending: set[Path] = set()
        # O que continuou na inbox depois de processado: só repete se o arquivo mudar.
        self._failed: dict[Path, Signature] = {}
        self._observer: BaseObserver | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self._task is not None:
            raise RuntimeError("watcher já iniciado")
        await self.processor.prepare()
        self._stopping.clear()
        observer = Observer()
        handler = _Handler(asyncio.get_running_loop(), self._notify)
        observer.schedule(handler, str(self.processor.inbox_dir), recursive=False)
        observer.start()
        self._observer = observer
        # Depois de observar, para não perder o que chegar durante a varredura.
        self._scan()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Encerra depois de concluir o processamento em andamento."""
        if self._observer is not None:
            self._observer.stop()
            await asyncio.to_thread(self._observer.join)
            self._observer = None
        if self._task is not None:
            self._stopping.set()
            await self._task
            self._task = None

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.stop()

    def _notify(self, path: Path) -> None:
        if path.name.startswith(APPLE_DOUBLE_PREFIX):
            return
        path = self.processor.inbox_dir / path.name
        suffix = path.suffix.lower()
        if suffix in SUPPORTED_SUFFIXES:
            self._pending.add(path)
        elif suffix in (".bin", ".img"):  # pode completar um .cue que ficou para trás
            try:
                self._pending.update(
                    file
                    for file in self.processor.inbox_dir.iterdir()
                    if file.suffix.lower() == ".cue"
                )
            except OSError as exc:
                logger.warning("não foi possível listar a inbox: %s", exc)

    def _scan(self) -> None:
        try:
            for path in self.processor.inbox_dir.iterdir():
                self._notify(path)
        except OSError as exc:
            logger.warning("não foi possível listar a inbox: %s", exc)

    async def _run(self) -> None:
        next_scan = time.monotonic() + self._rescan_interval
        while not self._stopping.is_set():
            if time.monotonic() >= next_scan:
                self._scan()
                next_scan = time.monotonic() + self._rescan_interval
            for path in sorted(self._pending):
                if self._stopping.is_set():
                    break
                try:
                    await self._handle(path)
                except Exception:
                    logger.exception("erro inesperado ao tratar %s", path.name)
                    self._pending.discard(path)
            try:
                await asyncio.wait_for(self._stopping.wait(), self._poll_interval)
            except TimeoutError:
                pass

    async def _handle(self, path: Path) -> None:
        if not (path.is_symlink() or path.is_file()):
            self._pending.discard(path)
            self._tracker.forget(path)
            self._failed.pop(path, None)
            return
        signature = self._tracker.ready_signature(path)
        if signature is None:
            return
        self._pending.discard(path)
        self._tracker.forget(path)
        if self._failed.get(path) == signature:
            return
        result = await self.processor.process_if_present(path)
        if result is None:
            return
        # Falha que manteve o arquivo, ou original que não pôde ser apagado: sem
        # isto, a varredura periódica o processaria de novo.
        if result.retained or (result.status is JobStatus.DONE and path.exists()):
            self._failed[path] = signature
        else:
            self._failed.pop(path, None)
