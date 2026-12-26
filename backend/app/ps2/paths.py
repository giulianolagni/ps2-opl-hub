"""Validação e normalização de caminhos remotos do PS2.

Todo caminho enviado ao console passa por `validate_ps2_path`, que devolve a forma
absoluta usada pelo servidor FTP do wLaunchELF (`/mc/0/...`, `/hdd/0/...`).
"""

import re

# MC e HDD/PFS. `mass` fica de fora: o driver BDM do wLaunchELF pode expor o MX4SIO
# por ele.
ALLOWED_DEVICES = ("mc", "hdd", "pfs")
MC_SLOTS = ("0", "1")

# O ps2ftpd copia caminhos para buffers fixos de 512 bytes sem checar o tamanho.
MAX_PATH_LENGTH = 255

# Nome de dispositivo MX4SIO/BDM como um segmento inteiro ("mx4sio", "mx4sio0:").
_MX4SIO_SEGMENT_RE = re.compile(r"mx4sio\d*:?")
_BLOCKED_DEVICE_RE = re.compile(r".*mx4sio.*|(?:bdm|bdfs|mass)\d*(?::.*)?")
_DEVICE_RE = re.compile(rf"({'|'.join(ALLOWED_DEVICES)})(\d*)")

_FORBIDDEN_REASON = (
    "acesso bloqueado ao MX4SIO/BDM: no wLaunchELF, acessar esse dispositivo pela "
    "rede pode derrubar o IOP e travar o console"
)


class Ps2PathError(ValueError):
    """Caminho remoto inválido ou não permitido."""


class ForbiddenPs2PathError(Ps2PathError):
    """Caminho que leva ao MX4SIO/BDM, cujo acesso pode derrubar o IOP."""


def _has_control_characters(path: str) -> bool:
    # Os bytes 0x80-0x9F não entram: fazem parte de nomes em Shift-JIS, que chegam
    # aqui decodificados como latin-1 e precisam voltar intactos.
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in path)


def _split_device(path: str) -> list[str]:
    """Segmentos do caminho, com o dispositivo separado da unidade (`mc0:` -> `mc`, `0`)."""
    segments = [part for part in path.split("/") if part not in ("", ".")]
    if not segments:
        return []
    first, colon, rest = segments[0].partition(":")
    match = _DEVICE_RE.fullmatch(first.lower())
    if match is None:
        raise Ps2PathError(f"dispositivo não permitido: {segments[0][:40]!r}")
    device, unit = match.groups()
    head = [device, unit] if unit else [device]
    if colon and rest:
        head.append(rest)
    return head + segments[1:]


def validate_ps2_path(path: str, *, write: bool = False) -> str:
    """Normaliza e valida um caminho remoto.

    Com `write=True` (envio, criação, exclusão) o caminho precisa apontar para algo
    abaixo da unidade: a raiz, o dispositivo e a unidade são somente leitura.
    """
    if not isinstance(path, str) or not path:
        raise Ps2PathError("caminho vazio")
    if _has_control_characters(path):
        raise Ps2PathError("caminho com caracteres de controle")
    try:
        path.encode("latin-1")
    except UnicodeEncodeError as exc:
        raise Ps2PathError("caminho com caracteres que o PS2 não representa") from exc

    unified = path.replace("\\", "/")
    parts = [part for part in unified.split("/") if part not in ("", ".")]

    # O bloqueio vem antes de qualquer outra regra, para a mensagem ser a do risco.
    names = [part.strip(" .").lower() for part in parts]
    if names and (
        _BLOCKED_DEVICE_RE.fullmatch(names[0])
        or any(_MX4SIO_SEGMENT_RE.fullmatch(name) for name in names)
    ):
        raise ForbiddenPs2PathError(_FORBIDDEN_REASON)

    if ".." in parts:
        raise Ps2PathError("caminho com '..'")
    if not parts:
        if not unified.startswith("/"):
            raise Ps2PathError("caminho vazio")
        if write:
            raise Ps2PathError("a raiz é somente leitura")
        return "/"

    segments = _split_device(unified)
    if any(":" in segment for segment in segments[1:]):
        raise Ps2PathError("':' só é aceito no nome do dispositivo")
    if len(segments) > 1:
        unit = segments[1]
        if segments[0] == "mc" and unit not in MC_SLOTS:
            raise Ps2PathError(f"slot de Memory Card inválido: {unit[:10]!r}")
        if not (unit.isascii() and unit.isdigit()):
            raise Ps2PathError(f"unidade inválida: {unit[:10]!r}")
    if write and len(segments) < 3:
        raise Ps2PathError("escrita só é permitida dentro de uma unidade (p.ex. /mc/0/...)")

    normalized = "/" + "/".join(segments)
    if len(normalized) > MAX_PATH_LENGTH:
        raise Ps2PathError(f"caminho maior que {MAX_PATH_LENGTH} caracteres")
    return normalized
