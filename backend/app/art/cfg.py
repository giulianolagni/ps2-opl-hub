"""Leitura e escrita de `CFG/<GAME_ID>.cfg` no formato `chave=valor` do OPL.

O OPL divide cada linha no primeiro `=`, limita chaves a 31 bytes e valores a 255
(`CONFIG_KEY_NAME_LEN`/`CONFIG_KEY_VALUE_LEN`) e grava com CRLF. Linhas que o
parser não entende (p.ex. indentadas, que no OPL são seções) são preservadas.
"""

from collections.abc import Mapping
from pathlib import Path

from app.art.catalog import GameMetadata
from app.art.paths import library_target, validate_game_id, write_atomic
from app.db.models import Game

CFG_DIR_NAME = "CFG"
CFG_VERSION = "8"
COMPATIBILITY_KEY = "$Compatibility"
ZSO_COMPATIBILITY = 1
MAX_KEY_BYTES = 31
MAX_VALUE_BYTES = 255
_MAX_CFG_BYTES = 1024 * 1024


def _clean_value(value: object) -> str:
    """Uma linha só (uma quebra injetaria chaves) e dentro do limite do OPL."""
    text = "".join(
        # Surrogates são bytes não UTF-8 de um arquivo existente: preservados.
        char if char.isprintable() or "\udc80" <= char <= "\udcff" else " "
        for char in str(value)
    )
    text = text.strip()
    while len(text.encode("utf-8", "surrogateescape")) > MAX_VALUE_BYTES:
        text = text[:-1]
    return text


def _check_key(key: str) -> str:
    if (
        not key
        or key != key.strip()
        or "=" in key
        or not key.isprintable()
        or len(key.encode("utf-8")) > MAX_KEY_BYTES
    ):
        raise ValueError(f"chave de CFG inválida: {key[:40]!r}")
    return key


def validate_cfg_key(key: str) -> str:
    """Levanta `ValueError` para uma chave que o OPL não aceitaria."""
    return _check_key(key)


class CfgFile:
    """Linhas de um `.cfg`, na ordem original."""

    def __init__(self) -> None:
        # (chave, valor); chave `None` é uma linha preservada como está.
        self._lines: list[tuple[str | None, str]] = []

    @classmethod
    def parse(cls, text: str) -> "CfgFile":
        cfg = cls()
        for line in text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n"):
            key, separator, value = line.partition("=")
            if separator and key and not key[0].isspace():
                cfg._lines.append((key, value))
            elif line:
                cfg._lines.append((None, line))
        return cfg

    def get(self, key: str) -> str | None:
        return next((value for name, value in reversed(self._lines) if name == key), None)

    def set(self, key: str, value: object) -> None:
        """Atualiza no lugar (removendo repetições) ou acrescenta no fim."""
        line = (_check_key(key), _clean_value(value))
        positions = [index for index, (name, _) in enumerate(self._lines) if name == key]
        if not positions:
            self._lines.append(line)
            return
        self._lines[positions[0]] = line
        for index in reversed(positions[1:]):
            del self._lines[index]

    def remove(self, key: str) -> None:
        self._lines = [line for line in self._lines if line[0] != key]

    def as_dict(self) -> dict[str, str]:
        return {key: value for key, value in self._lines if key is not None}

    def serialize(self) -> str:
        return "".join(
            f"{value}\r\n" if key is None else f"{key}={value}\r\n" for key, value in self._lines
        )


def cfg_path(smb_dir: Path, game_id: str) -> Path:
    return library_target(smb_dir, CFG_DIR_NAME, f"{validate_game_id(game_id)}.cfg")


def read_cfg(path: Path) -> CfgFile:
    """`.cfg` existente, ou vazio. Bytes que não são UTF-8 são preservados."""
    if not path.is_file():
        return CfgFile()
    if path.stat().st_size > _MAX_CFG_BYTES:
        raise ValueError(f"CFG grande demais: {path.name}")
    return CfgFile.parse(path.read_bytes().decode("utf-8", "surrogateescape"))


def _generated_values(game: Game, metadata: GameMetadata) -> dict[str, object]:
    vmode = game.vmode or metadata.vmode
    values: dict[str, object | None] = {
        "CfgVersion": CFG_VERSION,
        "Title": metadata.title,
        "TitleID": game.game_id,
        "Genre": metadata.genre,
        "Release": metadata.release,
        "Developer": metadata.developer,
        "Description": metadata.description,
        # O tema do OPL usa o trecho depois de "/" para escolher o ícone.
        "Players": f"players/{metadata.players}" if metadata.players else None,
        "Vmode": f"vmode/{vmode.lower()}" if vmode else None,
    }
    return {key: value for key, value in values.items() if value is not None}


def write_game_cfg(
    smb_dir: Path,
    game: Game,
    metadata: GameMetadata,
    overrides: Mapping[str, object] | None = None,
) -> Path:
    """Cria ou atualiza o `.cfg` do jogo.

    Precedência: `overrides` (valor `None` remove a chave), depois o que já está no
    arquivo, depois o catálogo. Para ZSO o bit 1 de `$Compatibility` é sempre
    ligado, mesmo contra um override.
    """
    path = cfg_path(smb_dir, game.game_id)
    cfg = read_cfg(path)
    for key, value in _generated_values(game, metadata).items():
        if cfg.get(key) is None:
            cfg.set(key, value)
    for key, value in (overrides or {}).items():
        if value is None:
            cfg.remove(_check_key(key))
        else:
            cfg.set(key, value)

    if game.format == "zso":
        try:
            current = int(cfg.get(COMPATIBILITY_KEY) or 0)
        except ValueError:
            current = 0
        cfg.set(COMPATIBILITY_KEY, max(current, 0) | ZSO_COMPATIBILITY)

    write_atomic(path, cfg.serialize().encode("utf-8", "surrogateescape"))
    return path
