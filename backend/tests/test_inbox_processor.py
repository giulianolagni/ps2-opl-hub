import errno
import sqlite3
import zipfile
from pathlib import Path

import py7zr
import pytest

from app.config import NamingFormat, Settings
from app.core import zso
from app.core.iso_reader import read_iso_info
from app.core.library import OPL_DIRECTORIES
from app.db.database import Database
from app.db.models import JobStage, JobStatus
from app.services import inbox_processor
from app.services.inbox_processor import InboxEvent, InboxProcessor
from tests.fixtures import iso_builder


def library(settings: Settings) -> list[str]:
    root = settings.smb_dir
    return sorted(file.relative_to(root).as_posix() for file in root.rglob("*") if file.is_file())


def inbox(settings: Settings) -> list[str]:
    root = settings.inbox_dir
    return sorted(file.relative_to(root).as_posix() for file in root.rglob("*") if file.is_file())


def cross_device(source: Path, destination: Path) -> None:
    raise OSError(errno.EXDEV, "outro volume")


def put_iso(settings: Settings, name: str = "Meu Jogo.iso", **options) -> Path:
    return iso_builder.write_iso(settings.inbox_dir / name, **options)


async def test_prepare_creates_directories_and_database(
    processor: InboxProcessor, settings: Settings
):
    assert all((settings.smb_dir / name).is_dir() for name in OPL_DIRECTORIES)
    assert settings.inbox_dir.is_dir()
    assert settings.database_path.is_file()


async def test_installs_iso(
    processor: InboxProcessor, settings: Settings, media: iso_builder.Media
):
    content = iso_builder.build_iso(media=media)

    result = await processor.process(put_iso(settings, media=media))

    assert result.status is JobStatus.DONE
    assert library(settings) == [f"{media.value}/Meu Jogo.iso"]
    assert (settings.smb_dir / media.value / "Meu Jogo.iso").read_bytes() == content
    assert inbox(settings) == []
    [game] = await processor.database.list_games()
    assert game.id == result.games[0].id
    assert (game.game_id, game.title, game.media) == ("SLUS_203.12", "Meu Jogo", media.value)
    assert (game.format, game.vmode, game.version) == ("iso", "NTSC", "1.00")
    assert game.size_bytes == game.file_size_bytes == len(content)
    assert game.has_cover is False and game.art_pending is True
    [job] = await processor.database.list_jobs()
    assert (job.status, job.stage, job.progress) == (JobStatus.DONE, JobStage.DONE, 100)
    assert job.error is None and game.job_id == job.id


async def test_legacy_naming(settings: Settings):
    settings = settings.model_copy(update={"naming_format": NamingFormat.LEGACY})
    processor = InboxProcessor(settings, Database(settings.database_path))
    await processor.prepare()

    await processor.process(put_iso(settings, "SLUS_203.12.Meu Jogo.iso"))

    assert library(settings) == ["DVD/SLUS_203.12.Meu Jogo.iso"]


@pytest.mark.parametrize("source", ["iso", "cue"])
async def test_auto_compress_to_zso(settings: Settings, source: str):
    settings = settings.model_copy(update={"zso_auto_compress": True})
    processor = InboxProcessor(settings, Database(settings.database_path))
    await processor.prepare()
    if source == "iso":
        path = put_iso(settings, "game.iso", media=iso_builder.Media.CD)
    else:
        path = iso_builder.write_bin_cue(settings.inbox_dir)[1]

    result = await processor.process(path)

    assert result.status is JobStatus.DONE
    assert library(settings) == ["CD/game.zso"]
    installed = settings.smb_dir / "CD" / "game.zso"
    zso.verify_zso(installed)
    assert read_iso_info(installed).game_id == "SLUS_203.12"
    assert result.games[0].format == "zso"
    assert result.games[0].file_size_bytes == installed.stat().st_size
    assert inbox(settings) == []


async def test_installs_existing_zso(
    processor: InboxProcessor, settings: Settings, tmp_path: Path
):
    source = iso_builder.write_iso(tmp_path / "source.iso")
    path = zso.compress_iso_to_zso(source, settings.inbox_dir / "game.zso")

    result = await processor.process(path)

    assert result.status is JobStatus.DONE
    assert library(settings) == ["DVD/game.zso"]


async def test_converts_bin_cue(
    processor: InboxProcessor, settings: Settings, bin_mode: int
):
    _, cue = iso_builder.write_bin_cue(settings.inbox_dir, mode=bin_mode)

    result = await processor.process(cue)

    assert result.status is JobStatus.DONE
    assert library(settings) == ["CD/game.iso"]
    installed = settings.smb_dir / "CD" / "game.iso"
    assert installed.read_bytes() == iso_builder.build_iso(media=iso_builder.Media.CD)
    assert inbox(settings) == []


@pytest.mark.parametrize("kind", ["zip", "7z"])
async def test_installs_from_archive(
    processor: InboxProcessor, settings: Settings, tmp_path: Path, kind: str
):
    staging = tmp_path / "staging"
    staging.mkdir()
    bin_path, cue_path = iso_builder.write_bin_cue(staging, "Disco CD")
    iso_path = iso_builder.write_iso(staging / "Disco DVD.iso", "SCES_500.01")
    path = settings.inbox_dir / f"pack.{kind}"
    opener = zipfile.ZipFile if kind == "zip" else py7zr.SevenZipFile
    with opener(path, "w") as packed:
        for file in (bin_path, cue_path, iso_path):
            packed.write(file, f"pasta/{file.name}")

    result = await processor.process(path)

    assert result.status is JobStatus.DONE, result.error
    assert library(settings) == ["CD/Disco CD.iso", "DVD/Disco DVD.iso"]
    assert inbox(settings) == []
    assert len(await processor.database.list_games()) == 2


@pytest.mark.parametrize(
    "writer",
    [
        iso_builder.write_truncated_iso,
        iso_builder.write_iso_without_cnf,
        iso_builder.write_iso_with_malformed_cnf,
        iso_builder.write_random_file,
    ],
)
async def test_quarantines_invalid_iso_and_keeps_working(
    processor: InboxProcessor, settings: Settings, writer
):
    bad = writer(settings.inbox_dir / "ruim.iso")

    result = await processor.process(bad)

    assert result.status is JobStatus.ERROR
    assert result.retained is False
    assert inbox(settings) == ["erro/ruim.iso"]
    assert library(settings) == []
    [job] = await processor.database.list_jobs()
    assert (job.status, job.stage) == (JobStatus.ERROR, JobStage.QUARANTINED)
    assert job.error
    assert Path(job.quarantine_path) == settings.inbox_dir / "erro" / "ruim.iso"
    good = await processor.process(put_iso(settings))
    assert good.status is JobStatus.DONE


async def test_quarantine_names_are_unique(processor: InboxProcessor, settings: Settings):
    for _ in range(2):
        await processor.process(iso_builder.write_random_file(settings.inbox_dir / "x.iso"))

    assert inbox(settings) == ["erro/x.1.iso", "erro/x.iso"]


async def test_zip_slip_is_quarantined(
    processor: InboxProcessor, settings: Settings, tmp_path: Path
):
    path = settings.inbox_dir / "ataque.zip"
    with zipfile.ZipFile(path, "w") as packed:
        packed.writestr("../../evil.iso", iso_builder.build_iso())

    result = await processor.process(path)

    assert result.status is JobStatus.ERROR
    assert inbox(settings) == ["erro/ataque.zip"]
    assert library(settings) == []
    assert not list(tmp_path.rglob("evil.iso"))


async def test_archive_over_limit_is_quarantined(settings: Settings):
    settings = settings.model_copy(update={"archive_max_extracted_bytes": 1000})
    processor = InboxProcessor(settings, Database(settings.database_path))
    await processor.prepare()
    path = settings.inbox_dir / "bomba.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as packed:
        packed.writestr("game.iso", bytes(100_000))

    result = await processor.process(path)

    assert "limite" in result.error
    assert inbox(settings) == ["erro/bomba.zip"]


async def test_archive_with_one_bad_image_installs_nothing(
    processor: InboxProcessor, settings: Settings
):
    path = settings.inbox_dir / "pack.zip"
    with zipfile.ZipFile(path, "w") as packed:
        packed.writestr("a.iso", iso_builder.build_iso())
        packed.writestr("b.iso", b"lixo")

    result = await processor.process(path)

    assert result.status is JobStatus.ERROR
    assert library(settings) == []
    assert inbox(settings) == ["erro/pack.zip"]


async def test_archive_without_images(processor: InboxProcessor, settings: Settings):
    path = settings.inbox_dir / "docs.zip"
    with zipfile.ZipFile(path, "w") as packed:
        packed.writestr("leia.txt", "nada")

    assert (await processor.process(path)).status is JobStatus.ERROR


async def test_cue_traversal_never_touches_referenced_file(
    processor: InboxProcessor, settings: Settings
):
    victim = settings.inbox_dir.parent / "victim.bin"
    victim.write_bytes(b"importante")
    cue = settings.inbox_dir / "ataque.cue"
    cue.write_text('FILE "../victim.bin" BINARY\nTRACK 01 MODE2/2352\n', encoding="utf-8")

    result = await processor.process(cue)

    assert result.status is JobStatus.ERROR
    assert inbox(settings) == ["erro/ataque.cue"]
    assert victim.read_bytes() == b"importante"


async def test_bad_bin_is_quarantined_with_its_cue(
    processor: InboxProcessor, settings: Settings
):
    bin_path, cue = iso_builder.write_bin_cue(settings.inbox_dir)
    bin_path.write_bytes(bytes(2352 * 30))

    await processor.process(cue)

    assert inbox(settings) == ["erro/game.bin", "erro/game.cue"]


@pytest.mark.parametrize("existing", ["DVD/Meu Jogo.iso", "DVD/Meu Jogo.zso"])
async def test_never_overwrites_library(
    processor: InboxProcessor, settings: Settings, existing: str
):
    (settings.smb_dir / existing).write_bytes(b"original")

    result = await processor.process(put_iso(settings))

    assert "já existe" in result.error
    assert library(settings) == [existing]
    assert (settings.smb_dir / existing).read_bytes() == b"original"
    assert inbox(settings) == ["erro/Meu Jogo.iso"]


async def test_environment_failure_keeps_file_in_inbox(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    def disk_full(source: Path, destination: Path) -> None:
        raise OSError(errno.ENOSPC, "disco cheio")

    monkeypatch.setattr(inbox_processor, "_install_file", disk_full)

    result = await processor.process(put_iso(settings))

    assert result.status is JobStatus.ERROR and result.retained
    assert inbox(settings) == ["Meu Jogo.iso"]
    [job] = await processor.database.list_jobs()
    assert job.stage is JobStage.FAILED


async def locked_database(*args: object) -> None:
    raise sqlite3.OperationalError("database is locked")


@pytest.mark.parametrize("cross_volume", [False, True])
async def test_database_failure_rolls_back_the_install(
    processor: InboxProcessor,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    cross_volume: bool,
):
    if cross_volume:
        monkeypatch.setattr(inbox_processor.os, "rename", cross_device)
    monkeypatch.setattr(processor.database, "add_games", locked_database)
    path = put_iso(settings)
    before = path.stat()

    result = await processor.process(path)

    assert result.status is JobStatus.ERROR and result.retained
    assert inbox(settings) == ["Meu Jogo.iso"]
    assert library(settings) == []
    assert await processor.database.list_games() == []
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


@pytest.mark.parametrize("source", ["cue", "zso"])
async def test_database_failure_keeps_derived_sources(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, source: str
):
    settings = settings.model_copy(update={"zso_auto_compress": source == "zso"})
    processor = InboxProcessor(settings, Database(settings.database_path))
    await processor.prepare()
    if source == "cue":
        path = iso_builder.write_bin_cue(settings.inbox_dir)[1]
    else:
        path = put_iso(settings, "game.iso")
    before = inbox(settings)
    monkeypatch.setattr(processor.database, "add_games", locked_database)

    result = await processor.process(path)

    assert result.retained
    assert inbox(settings) == before
    assert library(settings) == []


async def test_failed_second_install_rolls_back_and_can_be_retried(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    path = settings.inbox_dir / "pack.zip"
    with zipfile.ZipFile(path, "w") as packed:
        packed.writestr("a.iso", iso_builder.build_iso())
        packed.writestr("b.iso", iso_builder.build_iso("SCES_500.01"))
    real_install = inbox_processor._install_file
    calls = 0

    def second_fails(source: Path, destination: Path) -> bool:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError(errno.ENOSPC, "disco cheio")
        return real_install(source, destination)

    monkeypatch.setattr(inbox_processor, "_install_file", second_fails)

    result = await processor.process(path)

    assert result.retained
    assert library(settings) == []
    assert inbox(settings) == ["pack.zip"]
    assert await processor.database.list_games() == []

    retry = await processor.process(path)

    assert retry.status is JobStatus.DONE, retry.error
    assert library(settings) == ["DVD/a.iso", "DVD/b.iso"]
    assert inbox(settings) == []


async def test_ignores_macos_metadata_in_archive(
    processor: InboxProcessor, settings: Settings
):
    path = settings.inbox_dir / "mac.zip"
    with zipfile.ZipFile(path, "w") as packed:
        packed.writestr("Jogo.iso", iso_builder.build_iso())
        packed.writestr("__MACOSX/._Jogo.iso", b"metadados")

    result = await processor.process(path)

    assert result.status is JobStatus.DONE, result.error
    assert library(settings) == ["DVD/Jogo.iso"]


async def test_new_file_with_same_name_is_not_deleted(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    path = put_iso(settings)

    real_add = processor.database.add_games

    async def drop_then_add(games):
        path.write_bytes(b"arquivo novo")  # chega depois que o original foi movido
        return await real_add(games)

    monkeypatch.setattr(processor.database, "add_games", drop_then_add)

    result = await processor.process(path)

    assert result.status is JobStatus.DONE
    assert path.read_bytes() == b"arquivo novo"


async def test_install_across_volumes(
    processor: InboxProcessor, settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(inbox_processor.os, "rename", cross_device)
    content = iso_builder.build_iso()

    result = await processor.process(put_iso(settings))

    assert result.status is JobStatus.DONE
    assert (settings.smb_dir / "DVD" / "Meu Jogo.iso").read_bytes() == content
    assert library(settings) == ["DVD/Meu Jogo.iso"]
    assert inbox(settings) == []


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_events(processor: InboxProcessor, settings: Settings, asynchronous: bool):
    events: list[InboxEvent] = []

    async def record(event: InboxEvent) -> None:
        events.append(event)

    processor.on_event = record if asynchronous else events.append

    await processor.process(put_iso(settings))

    assert [event.stage for event in events] == [
        JobStage.READING,
        JobStage.INSTALLING,
        JobStage.DONE,
    ]
    assert [event.progress for event in events] == sorted(event.progress for event in events)


async def test_failing_callback_does_not_break_processing(
    processor: InboxProcessor, settings: Settings
):
    def explode(event: InboxEvent) -> None:
        raise RuntimeError("boom")

    processor.on_event = explode

    assert (await processor.process(put_iso(settings))).status is JobStatus.DONE


async def test_rejects_paths_outside_inbox(
    processor: InboxProcessor, tmp_path: Path
):
    outside = iso_builder.write_iso(tmp_path / "fora.iso")

    with pytest.raises(ValueError):
        await processor.process(outside)
    assert outside.is_file()


async def test_prepare_resets_interrupted_jobs_and_work_files(
    processor: InboxProcessor, settings: Settings
):
    await processor.database.create_job("antigo.iso")
    leftover = settings.inbox_dir / ".tmp" / "x" / "parcial.iso"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"x")

    await processor.prepare()

    [job] = await processor.database.list_jobs()
    assert (job.status, job.stage) == (JobStatus.ERROR, JobStage.FAILED)
    assert not leftover.exists()
