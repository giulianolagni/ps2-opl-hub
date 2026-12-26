from pathlib import Path

import pytest

from app.art.catalog import GameCatalog
from app.art.cfg import CfgFile, cfg_path, read_cfg, write_game_cfg
from app.db.models import Game
from tests.fixtures import iso_builder

GAME_ID = "SLUS_203.12"


def make_game(file_format: str = "iso", game_id: str = GAME_ID) -> Game:
    return Game(
        game_id=game_id,
        title="Meu Jogo",
        relative_path=f"DVD/Meu Jogo.{file_format}",
        media="DVD",
        format=file_format,
        size_bytes=1,
        file_size_bytes=1,
        vmode="NTSC",
    )


def write(tmp_path: Path, file_format: str = "iso", overrides=None) -> dict[str, str]:
    metadata = GameCatalog().resolve(GAME_ID, "Meu Jogo")
    path = write_game_cfg(tmp_path, make_game(file_format), metadata, overrides)
    return read_cfg(path).as_dict()


def existing(tmp_path: Path, content: bytes) -> Path:
    path = tmp_path / "CFG" / f"{GAME_ID}.cfg"
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    return path


def test_full_generation(tmp_path: Path):
    values = write(tmp_path)

    assert values["CfgVersion"] == "8"
    assert values["Title"] == "Final Fantasy X"
    assert values["TitleID"] == GAME_ID
    assert values["Players"] == "players/1"
    assert values["Vmode"] == "vmode/ntsc"
    assert values["Genre"] == "RPG"
    assert values["Developer"] == "Square"
    assert values["Release"] == "2001"
    assert values["Description"]
    assert "$Compatibility" not in values
    content = (tmp_path / "CFG" / f"{GAME_ID}.cfg").read_bytes()
    assert content.startswith(b"CfgVersion=8\r\n")
    assert content.count(b"\n") == content.count(b"\r\n")


@pytest.mark.parametrize("game_id", iso_builder.GAME_IDS)
def test_catalog_covers_fixture_ids(game_id: str):
    metadata = GameCatalog().lookup(game_id)

    assert metadata is not None
    assert all(
        (metadata.title, metadata.region, metadata.genre, metadata.developer,
         metadata.release, metadata.players, metadata.vmode, metadata.description)
    )


def test_catalog_overlay_and_fallback(tmp_path: Path):
    (tmp_path / "a.json").write_text(
        '{"games": [{"game_id": "SLUS_203.12", "genre": "Outro", "players": "x"},'
        ' {"game_id": "ABCD_123.45", "title": "Novo"}, {"game_id": "../x"}]}',
        encoding="utf-8",
    )
    (tmp_path / "b.json").write_text("{quebrado", encoding="utf-8")
    catalog = GameCatalog(tmp_path)

    known = catalog.lookup(GAME_ID)
    assert (known.title, known.genre, known.players) == ("Final Fantasy X", "Outro", 1)
    assert catalog.lookup("ABCD_123.45").title == "Novo"
    unknown = catalog.resolve("ZZZZ_000.00", "ZZZZ_000.00.Jogo Caseiro")
    assert (unknown.title, unknown.genre) == ("Jogo Caseiro", None)


def test_parse_round_trip():
    text = "CfgVersion=8\r\nTitle=A=B\r\n#comentario\r\n  secao=1\r\nsem separador\r\nX=\r\n"

    cfg = CfgFile.parse("\ufeff" + text)

    assert cfg.serialize() == text
    assert cfg.get("Title") == "A=B"
    assert cfg.get("X") == ""
    assert CfgFile.parse(cfg.serialize()).as_dict() == cfg.as_dict()


def test_preserves_unknown_keys_and_user_values(tmp_path: Path):
    path = existing(tmp_path, b"Title=Meu Nome\nMinhaChave=valor\n$VMC_0=save\nBytes=\xe9\n")

    values = write(tmp_path)

    assert values["Title"] == "Meu Nome"
    assert values["MinhaChave"] == "valor"
    assert values["$VMC_0"] == "save"
    assert values["Genre"] == "RPG"
    assert b"Bytes=\xe9\r\n" in path.read_bytes()


def test_overrides_win_and_persist(tmp_path: Path):
    write(tmp_path, overrides={"Title": "Outro", "Device": "device/1", "Genre": None})

    values = read_cfg(cfg_path(tmp_path, GAME_ID)).as_dict()
    assert (values["Title"], values["Device"]) == ("Outro", "device/1")
    assert "Genre" not in values
    assert write(tmp_path)["Title"] == "Outro"  # regenerar não apaga a escolha


def test_values_cannot_inject_lines_and_are_truncated(tmp_path: Path):
    values = write(
        tmp_path, overrides={"Title": "A\r\n$Compatibility=32", "Description": "é" * 400}
    )

    assert "$Compatibility" not in values
    assert len(values["Description"].encode("utf-8")) <= 255


@pytest.mark.parametrize("key", ["", "a=b", "a\nb", " x", "k" * 32])
def test_rejects_invalid_override_keys(tmp_path: Path, key: str):
    with pytest.raises(ValueError):
        write(tmp_path, overrides={key: "1"})


def test_zso_enables_compatibility(tmp_path: Path):
    assert write(tmp_path, "zso")["$Compatibility"] == "1"


@pytest.mark.parametrize(
    ("current", "expected"), [("2", "3"), ("6", "7"), ("1", "1"), ("lixo", "1"), ("", "1")]
)
def test_zso_ors_existing_compatibility(tmp_path: Path, current: str, expected: str):
    existing(tmp_path, f"$Compatibility={current}\r\n".encode())

    assert write(tmp_path, "zso")["$Compatibility"] == expected


@pytest.mark.parametrize(("override", "expected"), [(0, "1"), (8, "9"), (None, "1")])
def test_zso_rule_applies_over_overrides(tmp_path: Path, override: int | None, expected: str):
    assert write(tmp_path, "zso", {"$Compatibility": override})["$Compatibility"] == expected


@pytest.mark.parametrize("current", [None, "0", "2"])
def test_iso_does_not_force_compatibility(tmp_path: Path, current: str | None):
    if current is not None:
        existing(tmp_path, f"$Compatibility={current}\r\n".encode())

    assert write(tmp_path).get("$Compatibility") == current


@pytest.mark.parametrize("game_id", ["../x", "SLUS_203.12/..", "SLUS_203.12\n"])
def test_cfg_path_traversal(tmp_path: Path, game_id: str):
    with pytest.raises(ValueError):
        cfg_path(tmp_path, game_id)
