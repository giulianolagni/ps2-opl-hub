import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest

from app.config import Settings
from app.db.models import JobStatus
from app.services import watcher
from app.services.inbox_processor import InboxProcessor, ProcessResult
from app.services.watcher import InboxWatcher, StabilityTracker
from tests.fixtures import iso_builder

STABILITY = 0.4


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def make_watcher(processor: InboxProcessor) -> InboxWatcher:
    return InboxWatcher(processor, stability_seconds=STABILITY, poll_interval=0.05)


async def wait_until(condition: Callable[[], bool], timeout: float = 15.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.05)


def test_tracker_waits_until_file_stops_changing(tmp_path: Path):
    clock = Clock()
    tracker = StabilityTracker(5, clock)
    path = tmp_path / "game.iso"
    path.write_bytes(b"a")

    assert tracker.ready_signature(path) is None
    clock.now = 4
    path.write_bytes(b"ab")  # ainda sendo escrito: reinicia a contagem
    assert tracker.ready_signature(path) is None
    clock.now = 8
    assert tracker.ready_signature(path) is None
    clock.now = 9
    assert tracker.ready_signature(path) is not None


def test_tracker_waits_while_file_is_locked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = Clock()
    tracker = StabilityTracker(5, clock)
    path = tmp_path / "game.iso"
    path.write_bytes(b"a")
    monkeypatch.setattr(watcher, "_is_openable", lambda file: False)

    tracker.ready_signature(path)
    clock.now = 10

    assert tracker.ready_signature(path) is None


def test_tracker_waits_for_the_bin(tmp_path: Path):
    clock = Clock()
    tracker = StabilityTracker(5, clock)
    bin_path, cue = iso_builder.write_bin_cue(tmp_path)
    content = bin_path.read_bytes()
    bin_path.unlink()

    assert tracker.ready_signature(cue) is None
    clock.now = 100
    assert tracker.ready_signature(cue) is None
    bin_path.write_bytes(content[:100])
    assert tracker.ready_signature(cue) is None
    clock.now = 104
    bin_path.write_bytes(content)
    assert tracker.ready_signature(cue) is None
    clock.now = 110
    assert tracker.ready_signature(cue) is not None


async def test_processes_existing_and_new_files(
    processor: InboxProcessor, settings: Settings
):
    iso_builder.write_iso(settings.inbox_dir / "antes.iso")

    async with make_watcher(processor):
        iso_builder.write_random_file(settings.inbox_dir / "ruim.iso")
        iso_builder.write_iso(settings.inbox_dir / "depois.iso", "SCES_500.01")
        (settings.inbox_dir / "download.iso.part").write_bytes(b"x")
        await wait_until(
            lambda: (settings.smb_dir / "DVD" / "antes.iso").exists()
            and (settings.smb_dir / "DVD" / "depois.iso").exists()
            and (settings.inbox_dir / "erro" / "ruim.iso").exists()
        )

    jobs = await processor.database.list_jobs()
    assert sorted(job.source_name for job in jobs) == ["antes.iso", "depois.iso", "ruim.iso"]
    assert (settings.inbox_dir / "download.iso.part").exists()


async def test_does_not_process_file_still_being_written(
    processor: InboxProcessor, settings: Settings
):
    content = iso_builder.build_iso(total_sectors=200)
    path = settings.inbox_dir / "lento.iso"
    installed = settings.smb_dir / "DVD" / "lento.iso"
    step = len(content) // 20

    async with make_watcher(processor):
        with path.open("wb") as handle:
            for start in range(0, len(content), step):  # dura bem mais que STABILITY
                handle.write(content[start : start + step])
                handle.flush()
                await asyncio.sleep(0.08)
                assert await processor.database.list_jobs() == []
        await wait_until(installed.exists)

    assert installed.read_bytes() == content
    [job] = await processor.database.list_jobs()
    assert job.status is JobStatus.DONE


async def test_bin_arriving_after_cue(
    processor: InboxProcessor, settings: Settings, tmp_path: Path
):
    staging = tmp_path / "staging"
    staging.mkdir()
    bin_path, cue_path = iso_builder.write_bin_cue(staging)

    async with make_watcher(processor):
        (settings.inbox_dir / cue_path.name).write_bytes(cue_path.read_bytes())
        await asyncio.sleep(STABILITY * 3)
        assert await processor.database.list_jobs() == []
        bin_path.rename(settings.inbox_dir / bin_path.name)  # evento de "moved"
        await wait_until((settings.smb_dir / "CD" / "game.iso").exists)

    [job] = await processor.database.list_jobs()
    assert job.source_name == "game.cue"


class SilentObserver:
    """Observador que nunca avisa, como num bind mount do Docker Desktop."""

    def schedule(self, *_: object, **__: object) -> None: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def join(self) -> None: ...


async def test_periodic_scan_finds_files_without_events(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(watcher, "Observer", SilentObserver)
    instance = InboxWatcher(
        processor, stability_seconds=STABILITY, poll_interval=0.05, rescan_interval=0.1
    )

    async with instance:
        iso_builder.write_iso(settings.inbox_dir / "depois.iso")
        await wait_until((settings.smb_dir / "DVD" / "depois.iso").exists)

    [job] = await processor.database.list_jobs()
    assert job.status is JobStatus.DONE


async def test_periodic_scan_does_not_reprocess_retained_original(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    """O jogo entrou na biblioteca, mas o original não pôde ser apagado."""
    path = settings.inbox_dir / "preso.iso"
    calls = 0

    async def done_but_retained(candidate: Path) -> ProcessResult:
        nonlocal calls
        calls += 1
        return ProcessResult(1, JobStatus.DONE)

    monkeypatch.setattr(processor, "process_if_present", done_but_retained)
    instance = InboxWatcher(
        processor, stability_seconds=STABILITY, poll_interval=0.05, rescan_interval=0.1
    )

    async with instance:
        iso_builder.write_iso(path)
        await wait_until(lambda: calls == 1)
        await asyncio.sleep(STABILITY * 4)

    assert calls == 1


async def test_environment_failure_is_not_retried_until_file_changes(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    calls = 0
    real_prepare = processor._prepare_items

    async def failing(*args):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError("sem acesso")
        return await real_prepare(*args)

    monkeypatch.setattr(processor, "_prepare_items", failing)
    path = settings.inbox_dir / "game.iso"

    async with make_watcher(processor) as instance:
        iso_builder.write_iso(path)
        await wait_until(lambda: calls == 1)
        await asyncio.sleep(0.1)
        instance._notify(path)  # evento sem mudança no conteúdo
        await asyncio.sleep(STABILITY * 3)
        assert calls == 1
        iso_builder.write_iso(path, total_sectors=100)
        await wait_until((settings.smb_dir / "DVD" / "game.iso").exists)
