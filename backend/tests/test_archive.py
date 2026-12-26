import stat
import zipfile
from pathlib import Path

import py7zr
import pytest

from app.core.archive import (
    ArchiveError,
    ArchiveTooLargeError,
    UnsafeArchiveError,
    extract_archive,
)

LIMIT = 1024 * 1024
UNSAFE_NAMES = [
    "../../evil.iso",
    "a/../../evil.iso",
    "..\\..\\evil.iso",
    "/evil.iso",
    "C:\\evil.iso",
    ".. /evil.iso",
    "NUL.iso",
]


def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            info = zipfile.ZipInfo("placeholder")
            info.filename = name  # sem a normalização que o zipfile faria
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    return path


def make_7z(path: Path, members: dict[str, bytes]) -> Path:
    with py7zr.SevenZipFile(path, "w") as archive:
        for name, content in members.items():
            archive.writestr(content, name)
    return path


MAKERS = {"zip": make_zip, "7z": make_7z}


@pytest.fixture(params=MAKERS)
def kind(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def allow_unsafe_7z_names(monkeypatch: pytest.MonkeyPatch):
    """O py7zr se recusa a *criar* nomes maliciosos; desliga a proteção de escrita."""
    monkeypatch.setattr(py7zr.py7zr, "check_archive_path", lambda name: True)
    monkeypatch.setattr(
        py7zr.SevenZipFile, "_sanitize_archive_arcname", staticmethod(lambda name: name)
    )


def files_in(directory: Path) -> list[str]:
    return sorted(
        file.relative_to(directory).as_posix() for file in directory.rglob("*") if file.is_file()
    )


def test_extracts_valid_archive(tmp_path: Path, kind: str):
    members = {"game.iso": b"i" * 5000, "sub/notes.txt": b"texto", "empty.txt": b""}
    archive = MAKERS[kind](tmp_path / f"a.{kind}", members)

    created = extract_archive(archive, tmp_path / "out", max_total_bytes=LIMIT)

    assert files_in(tmp_path / "out") == sorted(members)
    assert len(created) == 3
    for name, content in members.items():
        assert (tmp_path / "out" / name).read_bytes() == content
    archive.unlink()  # nenhum handle ficou aberto


@pytest.mark.usefixtures("allow_unsafe_7z_names")
@pytest.mark.parametrize("name", UNSAFE_NAMES)
def test_zip_slip_extracts_nothing(tmp_path: Path, kind: str, name: str):
    root = tmp_path / "a" / "b"
    root.mkdir(parents=True)
    archive = MAKERS[kind](root / f"a.{kind}", {"good.iso": b"ok", name: b"evil"})
    with _names(archive) as names:
        assert name.replace("\\", "/") in [n.replace("\\", "/") for n in names]

    with pytest.raises(UnsafeArchiveError):
        extract_archive(archive, root / "out", max_total_bytes=LIMIT)

    assert files_in(tmp_path) == [f"a/b/a.{kind}"]


class _names:
    """Nomes gravados no arquivo, para garantir que o ataque foi mesmo montado."""

    def __init__(self, path: Path) -> None:
        opener = zipfile.ZipFile if path.suffix == ".zip" else py7zr.SevenZipFile
        self._archive = opener(path)

    def __enter__(self) -> list[str]:
        return self._archive.namelist()

    def __exit__(self, *exc_info: object) -> None:
        self._archive.close()


def test_zip_symlink_is_rejected(tmp_path: Path):
    path = tmp_path / "a.zip"
    with zipfile.ZipFile(path, "w") as archive:
        info = zipfile.ZipInfo("link.iso")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "/etc/passwd")

    with pytest.raises(UnsafeArchiveError):
        extract_archive(path, tmp_path / "out", max_total_bytes=LIMIT)


def test_7z_symlink_is_rejected(tmp_path: Path):
    path = tmp_path / "a.7z"
    with py7zr.SevenZipFile(path, "w") as archive:
        archive.writestr(b"/etc/passwd", "link.iso")
        unix_extension = 0x8000
        archive.files.files_list[-1]["attributes"] = unix_extension | (stat.S_IFLNK | 0o777) << 16

    with pytest.raises(UnsafeArchiveError):
        extract_archive(path, tmp_path / "out", max_total_bytes=LIMIT)


def test_size_limit(tmp_path: Path, kind: str):
    archive = MAKERS[kind](tmp_path / f"a.{kind}", {"a.iso": bytes(3000), "b.iso": bytes(3000)})

    with pytest.raises(ArchiveTooLargeError):
        extract_archive(archive, tmp_path / "out", max_total_bytes=5000)
    assert files_in(tmp_path / "out") == []

    extract_archive(archive, tmp_path / "exact", max_total_bytes=6000)


@pytest.mark.parametrize("content", [b"isto nao e um arquivo compactado", b""])
def test_rejects_garbage(tmp_path: Path, kind: str, content: bytes):
    path = tmp_path / f"a.{kind}"
    path.write_bytes(content)

    with pytest.raises(ArchiveError):
        extract_archive(path, tmp_path / "out", max_total_bytes=LIMIT)


def test_rejects_corrupted_content(tmp_path: Path, kind: str):
    path = MAKERS[kind](tmp_path / f"a.{kind}", {"a.iso": bytes(range(256)) * 50})
    raw = bytearray(path.read_bytes())
    start = 45 if kind == "zip" else 36  # dentro dos dados comprimidos
    raw[start : start + 8] = b"\xff" * 8
    path.write_bytes(raw)

    with pytest.raises(ArchiveError):
        extract_archive(path, tmp_path / "out", max_total_bytes=LIMIT)


def test_corrupted_bzip2_7z_is_an_archive_error(tmp_path: Path):
    """O `bz2` levanta `OSError` sem errno: é arquivo corrompido, não falha do ambiente."""
    path = tmp_path / "a.7z"
    with py7zr.SevenZipFile(path, "w", filters=[{"id": py7zr.FILTER_BZIP2}]) as archive:
        archive.writestr(bytes(range(256)) * 50, "a.iso")
    raw = bytearray(path.read_bytes())
    raw[32:40] = b"\xff" * 8  # início dos dados comprimidos
    path.write_bytes(raw)

    with pytest.raises(ArchiveError):
        extract_archive(path, tmp_path / "out", max_total_bytes=LIMIT)


def test_rejects_encrypted_7z(tmp_path: Path):
    path = tmp_path / "a.7z"
    with py7zr.SevenZipFile(path, "w", password="x") as archive:
        archive.writestr(b"data", "a.iso")

    with pytest.raises(ArchiveError):
        extract_archive(path, tmp_path / "out", max_total_bytes=LIMIT)


def test_rejects_unknown_format(tmp_path: Path):
    with pytest.raises(ArchiveError):
        extract_archive(tmp_path / "a.rar", tmp_path / "out", max_total_bytes=LIMIT)
