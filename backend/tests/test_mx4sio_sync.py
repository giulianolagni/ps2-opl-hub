import hashlib
import json
import os
from pathlib import Path

import pytest

from app.config import REPO_ROOT, Settings
from app.db.models import Game
from app.services.events import EventBus
from app.services.inbox_processor import InboxProcessor
from app.services.mx4sio_sync import (
    MARKER_NAME,
    ForbiddenMountError,
    InvalidMountError,
    MissingMx4sioMarkerError,
    Mx4sioError,
    Mx4sioSyncService,
    UnknownGameError,
)
from tests.fixtures import iso_builder

GAME_ID = iso_builder.GAME_IDS[0]
SAVE = b"vmc-save" * 1000


@pytest.fixture
def card(tmp_path: Path) -> Path:
    mount = tmp_path / "card"
    (mount / "VMC").mkdir(parents=True)
    (mount / "VMC" / "slot0.bin").write_bytes(SAVE)
    (mount / "VMC" / "SLOT1.BIN").write_bytes(SAVE[::-1])
    (mount / MARKER_NAME).write_text("{}", encoding="utf-8")
    return mount


@pytest.fixture
async def game(processor: InboxProcessor) -> Game:
    """Um jogo na biblioteca, com artes e CFG."""
    iso_builder.write_iso(processor.inbox_dir / "Meu Jogo.iso", GAME_ID)
    result = await processor.process(processor.inbox_dir / "Meu Jogo.iso")
    smb = processor.smb_dir
    (smb / "ART" / f"{GAME_ID}_COV.jpg").write_bytes(b"capa-1")
    (smb / "ART" / f"{GAME_ID}_ICO.png").write_bytes(b"icone")
    (smb / "CFG" / f"{GAME_ID}.cfg").write_bytes(b"Title=Meu Jogo\r\n")
    return result.games[0]


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


@pytest.fixture
def service(processor: InboxProcessor, bus: EventBus) -> Mx4sioSyncService:
    return Mx4sioSyncService(processor.settings, processor.database, events=bus)


def tree(root: Path) -> dict[str, bytes | None]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


@pytest.mark.parametrize("marker", [None, "não é json", "[1, 2]", "", b"\xff\xfe\x00", "directory"])
async def test_refuses_without_valid_marker(
    service: Mx4sioSyncService, game: Game, card: Path, marker: str | bytes | None
):
    path = card / MARKER_NAME
    path.unlink()
    if marker == "directory":
        path.mkdir()
    elif isinstance(marker, bytes):
        path.write_bytes(marker)
    elif marker is not None:
        path.write_text(marker, encoding="utf-8")
    before = tree(card)

    with pytest.raises(MissingMx4sioMarkerError):
        await service.sync([game.id], card)

    assert tree(card) == before
    assert not (service.settings.backups_dir / "vmc").exists()
    status = await service.get_status(card)
    assert status.mounted and not status.marker_found and status.games == ()


async def test_full_sync_then_delta(
    service: Mx4sioSyncService, game: Game, card: Path, bus: EventBus
):
    smb = service.settings.smb_dir
    with bus.subscribe() as queue:
        first = await service.sync([game.id], card)
        stages = [queue.get_nowait().data["stage"] for _ in range(queue.qsize())]

    expected = {
        game.relative_path,
        f"ART/{GAME_ID}_COV.jpg",
        f"ART/{GAME_ID}_ICO.png",
        f"CFG/{GAME_ID}.cfg",
    }
    assert set(first.copied_files) == expected and first.skipped_files == ()
    assert first.bytes_copied == sum((smb / name).stat().st_size for name in expected)
    for name in expected:
        assert (card / name).read_bytes() == (smb / name).read_bytes()
    for folder in ("CD", "DVD", "ART", "CFG", "VMC"):
        assert (card / folder).is_dir()
    assert not list(card.rglob("*.part"))
    assert stages[0] == "vmc_backup" and stages[-1] == "done" and "copy" in stages

    backup = service.settings.backups_dir / "vmc" / first.vmc_backup_id
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert {f["name"]: (f["size"], f["sha256"]) for f in manifest["files"]} == {
        name: (len(data), hashlib.sha256(data).hexdigest())
        for name, data in (("slot0.bin", SAVE), ("SLOT1.BIN", SAVE[::-1]))
    }
    assert (backup / "slot0.bin").read_bytes() == SAVE

    second = await service.sync([game.id], card)
    assert second.copied_files == () and set(second.skipped_files) == expected
    assert second.vmc_backup_id != first.vmc_backup_id

    # Mesmo tamanho e data: a arte é comparada pelo conteúdo.
    cover = smb / "ART" / f"{GAME_ID}_COV.jpg"
    stat = cover.stat()
    cover.write_bytes(b"capa-2")
    os.utime(cover, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    third = await service.sync([game.id], card)
    assert third.copied_files == (f"ART/{GAME_ID}_COV.jpg",)
    assert (card / "ART" / cover.name).read_bytes() == b"capa-2"

    assert [b.backup_id for b in service.list_vmc_backups()] == [
        third.vmc_backup_id, second.vmc_backup_id, first.vmc_backup_id,
    ]


async def test_syncs_zso(processor: InboxProcessor, service: Mx4sioSyncService, card: Path):
    processor.settings = processor.settings.model_copy(update={"zso_auto_compress": True})
    iso_builder.write_iso(processor.inbox_dir / "Zip.iso", GAME_ID)
    game = (await processor.process(processor.inbox_dir / "Zip.iso")).games[0]

    result = await service.sync([game.id], card)

    assert game.format == "zso" and game.relative_path in result.copied_files
    status = await service.get_status(card)
    assert [(g.name, g.media) for g in status.games] == [("Zip.zso", game.media)]
    assert status.marker_found and status.free_bytes > 0


async def test_without_vmc_cards(service: Mx4sioSyncService, game: Game, card: Path):
    for file in (card / "VMC").iterdir():
        file.unlink()

    result = await service.sync([game.id], card)

    assert result.vmc_backup_id is None and service.list_vmc_backups() == []


async def test_backup_failure_prevents_copy(
    service: Mx4sioSyncService, game: Game, card: Path, monkeypatch: pytest.MonkeyPatch
):
    def fail(*_: object) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(service, "_backup_vmc", fail)
    before = tree(card)

    with pytest.raises(Mx4sioError, match="disco cheio"):
        await service.sync([game.id], card)

    assert tree(card) == before


async def test_unknown_game_and_missing_image(
    service: Mx4sioSyncService, game: Game, card: Path
):
    with pytest.raises(UnknownGameError):
        await service.sync([game.id, 999], card)
    (service.settings.smb_dir / game.relative_path).unlink()
    with pytest.raises(Mx4sioError, match="ausente"):
        await service.sync([game.id], card)
    assert not (card / "DVD").exists()


async def test_mount_validation(
    service: Mx4sioSyncService, settings: Settings, card: Path, tmp_path: Path
):
    for invalid in (None, "relativo", card / ".." / "card", tmp_path / "ausente"):
        with pytest.raises(InvalidMountError):
            service.resolve_mount(invalid)
    (settings.smb_dir / "CD").mkdir(parents=True, exist_ok=True)
    for forbidden in (settings.smb_dir, settings.smb_dir / "CD", tmp_path, REPO_ROOT, Path.home()):
        with pytest.raises(ForbiddenMountError):
            service.resolve_mount(forbidden)

    service.settings = settings.model_copy(update={"mx4sio_mount_dir": card})
    assert service.resolve_mount() == card.resolve()


@pytest.mark.parametrize("path", [r"\\host\share", "//host/share", r"\\?\C:\x", r"\\.\C:"])
def test_network_paths_are_never_touched(
    service: Mx4sioSyncService, monkeypatch: pytest.MonkeyPatch, path: str
):
    def touched(*_: object, **__: object) -> None:
        raise AssertionError("o caminho de rede foi consultado")

    monkeypatch.setattr(Path, "resolve", touched)
    monkeypatch.setattr(Path, "is_dir", touched)

    with pytest.raises(InvalidMountError, match="rede"):
        service.resolve_mount(path)


async def test_status_without_card(service: Mx4sioSyncService, tmp_path: Path):
    assert (await service.get_status()).mounted is False
    service.settings = service.settings.model_copy(
        update={"mx4sio_mount_dir": tmp_path / "removido"}
    )
    status = await service.get_status()
    assert not status.mounted and status.error
