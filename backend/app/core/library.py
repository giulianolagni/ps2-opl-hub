"""Estrutura de diretórios da biblioteca do OPL."""

from pathlib import Path

OPL_DIRECTORIES = ("CD", "DVD", "ART", "CFG", "VMC", "CHT", "THM", "APPS")


def ensure_opl_directories(smb_dir: Path) -> None:
    """Cria em `smb_dir` as pastas que o OPL espera. Só tem efeito quando chamada."""
    for name in OPL_DIRECTORIES:
        (smb_dir / name).mkdir(parents=True, exist_ok=True)
