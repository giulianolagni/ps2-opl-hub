"""Cliente FTP para o `ps2ftpd` do wLaunchELF / PS2Net.

O servidor do PS2 é frágil, por isso o cliente:

- mantém **uma única conexão por vez**: toda operação passa pelo lock do cliente;
- não usa `MLSD` (o servidor não o implementa), só `LIST` e, se preciso, `NLST`;
- não confia em `CWD` (responde 250 até para pasta inexistente) nem no `226` de um
  envio (um envio interrompido também recebe sucesso);
- repete apenas falhas transitórias (socket, EOF, 4xx), sempre em conexão nova.

O `ftplib` é bloqueante e roda em threads. Cancelar uma tarefa não interrompe a
thread, então o lock só é solto depois que ela termina.

Para sequências que não podem ser intercaladas (backup, restauração, atualização),
use `async with client.session()`. O lock não é reentrante: dentro da sessão, chame
os métodos da sessão, nunca os do cliente.
"""

import asyncio
import ftplib
import io
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO, TypeVar

from app.ps2.paths import Ps2PathError, validate_ps2_path

T = TypeVar("T")

# Os nomes vêm como bytes arbitrários; latin-1 os leva e traz sem perda.
ENCODING = "latin-1"
MAX_LISTING_BYTES = 4 * 1024 * 1024

_TRANSIENT_ERRORS = (OSError, EOFError, ftplib.error_temp, ftplib.error_reply, ftplib.error_proto)


class Ps2FtpError(Exception):
    """Falha em uma operação no PS2."""


class Ps2ConnectionError(Ps2FtpError):
    """Falha de rede que persistiu depois das tentativas."""


class Ps2CommandError(Ps2FtpError):
    """O PS2 recusou o comando (resposta 5xx)."""


class Ps2NotFoundError(Ps2FtpError):
    """O arquivo não existe no PS2."""


class Ps2LocalError(Ps2FtpError):
    """Falha no disco local durante uma transferência (não é repetida)."""


class Ps2ListError(Ps2FtpError):
    """Listagem que não pôde ser interpretada."""


class EntryType(StrEnum):
    FILE = "file"
    DIRECTORY = "dir"
    LINK = "link"


@dataclass(frozen=True)
class Ps2Entry:
    name: str
    type: EntryType
    size: int

    @property
    def is_dir(self) -> bool:
        return self.type is EntryType.DIRECTORY


@dataclass(frozen=True)
class ProbeResult:
    online: bool
    latency_ms: float | None = None
    banner: str | None = None
    error: str | None = None


_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_UNIX_LINE_RE = re.compile(
    r"(?P<type>[-dl])[-rwxsStT]{9}[+.@]?"
    r"(?:[ \t]+[^ \t]+){0,3}?"  # links, dono e grupo (servidores enxutos omitem)
    r"[ \t]+(?P<size>\d+)"
    rf"[ \t]+(?:{_MONTHS})[ \t]+\d{{1,2}}[ \t]+(?:\d{{1,2}}:\d{{2}}|\d{{1,4}})"  # ano sem preenchimento
    r" (?P<name>.+)"  # um único espaço: o nome pode começar com espaços
)
_DOS_LINE_RE = re.compile(
    r"\d{2}-\d{2}-\d{2,4}[ \t]+\d{1,2}:\d{2}[ \t]*[AaPp][Mm]"
    r"[ \t]+(?:(?P<dir><DIR>)|(?P<size>\d+))[ \t]+(?P<name>.+)"
)


def _check_name(name: str) -> str:
    """Um nome vindo do PS2 é só um nome: nada de separadores ou controle."""
    if "/" in name or "\\" in name or any(ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        raise Ps2ListError(f"nome inválido na listagem: {name[:60]!r}")
    return name


def parse_list(lines: list[str]) -> list[Ps2Entry]:
    """Interpreta um `LIST`. Uma linha desconhecida é erro, nunca é ignorada."""
    entries: list[Ps2Entry] = []
    for line in lines:
        if not line.strip() or re.fullmatch(r"total \d+", line.strip()):
            continue
        if match := _UNIX_LINE_RE.fullmatch(line):
            kind = {"d": EntryType.DIRECTORY, "l": EntryType.LINK}.get(
                match["type"], EntryType.FILE
            )
            size, name = int(match["size"]), match["name"]
            if kind is EntryType.LINK:
                name = name.split(" -> ", 1)[0]
        elif match := _DOS_LINE_RE.fullmatch(line):
            kind = EntryType.DIRECTORY if match["dir"] else EntryType.FILE
            size, name = int(match["size"] or 0), match["name"]
        else:
            raise Ps2ListError(f"linha de LIST não reconhecida: {line[:80]!r}")
        if name in (".", ".."):
            continue
        entries.append(Ps2Entry(_check_name(name), kind, size))
    return entries


async def run_uncancellable(awaitable: Awaitable[T]) -> T:
    """Espera `awaitable` terminar mesmo se a tarefa atual for cancelada.

    O cancelamento é propagado depois, quando não há mais nada em andamento.
    """
    task = asyncio.ensure_future(awaitable)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                continue
        if not task.cancelled():
            task.exception()  # o cancelamento prevalece sobre o resultado
        raise


def _describe(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    if isinstance(exc, TimeoutError):
        text = "tempo esgotado"
    return "".join(c for c in text if c.isprintable())[:200]


class Ps2FtpSession:
    """Uma conexão, aberta na primeira operação. Criada por `Ps2FtpClient.session()`."""

    def __init__(self, client: "Ps2FtpClient") -> None:
        self._client = client
        self._ftp: ftplib.FTP | None = None
        self._lock = asyncio.Lock()  # o ftplib não aceita uso concorrente
        self._closed = False

    # --- execução ---

    def _attempt(self, operation: Callable[[ftplib.FTP], T]) -> T:
        """Roda em uma thread: conecta se preciso e descarta a conexão que falhar."""
        if self._ftp is None:
            self._ftp = self._client._connect_blocking()
        try:
            return operation(self._ftp)
        except ftplib.error_perm:
            raise  # comando recusado; a conexão continua boa
        except (ftplib.error_temp, ftplib.error_reply):
            self._disconnect(graceful=True)
            raise
        except BaseException:
            self._disconnect(graceful=False)
            raise

    def _disconnect(self, *, graceful: bool) -> None:
        ftp, self._ftp = self._ftp, None
        if ftp is None:
            return
        try:
            if graceful and ftp.sock is not None:
                ftp.sock.settimeout(self._client.connect_timeout)
                ftp.quit()
        except ftplib.all_errors:
            pass
        finally:
            ftp.close()

    async def _run(self, operation: Callable[[ftplib.FTP], T]) -> T:
        async with self._lock:
            if self._closed:
                raise RuntimeError("sessão FTP encerrada")
            attempt = 1
            while True:
                try:
                    return await run_uncancellable(asyncio.to_thread(self._attempt, operation))
                except ftplib.error_perm as exc:
                    raise Ps2CommandError(_describe(exc)) from exc
                except _TRANSIENT_ERRORS as exc:
                    if attempt >= self._client.max_attempts:
                        raise Ps2ConnectionError(
                            f"falha de comunicação com o PS2 após {attempt} tentativa(s): "
                            f"{_describe(exc)}"
                        ) from exc
                await asyncio.sleep(self._client.backoff_seconds * attempt)
                attempt += 1

    async def _close(self) -> None:
        async with self._lock:
            self._closed = True
            await run_uncancellable(asyncio.to_thread(self._disconnect, graceful=True))

    # --- leitura ---

    async def _read_lines(self, command: str) -> list[str]:
        def operation(ftp: ftplib.FTP) -> list[str]:
            data = bytearray()

            def collect(block: bytes) -> None:
                data.extend(block)
                if len(data) > MAX_LISTING_BYTES:
                    raise Ps2ListError("listagem grande demais")

            ftp.retrbinary(command, collect)
            return [line.removesuffix("\r") for line in data.decode(ENCODING).split("\n")]

        return await self._run(operation)

    async def list_dir(self, path: str) -> list[Ps2Entry]:
        remote = validate_ps2_path(path)
        try:
            entries = parse_list(await self._read_lines(f"LIST {remote}"))
        except Ps2ListError:
            entries = await self._list_with_nlst(remote)
        if remote.count("/") == 1:  # raiz ou dispositivo: não exibir o que é bloqueado
            entries = [entry for entry in entries if _is_allowed(remote, entry.name)]
        return entries

    async def _list_with_nlst(self, remote: str) -> list[Ps2Entry]:
        """Alternativa para um `LIST` em formato desconhecido: `NLST` + `SIZE`/`LIST`."""
        entries = []
        for name in await self._read_lines(f"NLST {remote}"):
            if name in ("", ".", ".."):
                continue
            child = f"{remote.rstrip('/')}/{_check_name(name)}"
            if not _is_allowed(remote, name):
                if remote.count("/") == 1:
                    continue
                validate_ps2_path(child)  # explica o motivo
            size = await self._size(child)
            if size is not None:
                entries.append(Ps2Entry(name, EntryType.FILE, size))
                continue
            try:
                await self._read_lines(f"LIST {child}")
            except Ps2CommandError as exc:
                raise Ps2ListError(f"não foi possível identificar {child!r}") from exc
            entries.append(Ps2Entry(name, EntryType.DIRECTORY, 0))
        return entries

    async def _size(self, remote: str) -> int | None:
        try:
            return await self._run(lambda ftp: ftp.size(remote))
        except Ps2CommandError:  # inexistente, diretório ou SIZE não suportado
            return None

    async def stat(self, path: str) -> Ps2Entry | None:
        """Entrada de `path`, ou `None` se **comprovadamente** não existe.

        Uma falha que não permita decidir é propagada: quem sobrescreve um arquivo
        não pode confundir "não consegui olhar" com "não existe".
        """
        remote = validate_ps2_path(path)
        parent, _, name = remote.rpartition("/")
        if remote.count("/") <= 2:  # raiz, dispositivo ou unidade
            await self.list_dir(remote)
            return Ps2Entry(name, EntryType.DIRECTORY, 0)
        try:
            entries = await self.list_dir(parent)
        except Ps2CommandError:
            parent_entry = await self.stat(parent)
            if parent_entry is None or not parent_entry.is_dir:
                return None
            raise
        return next((entry for entry in entries if entry.name == name), None)

    async def exists(self, path: str) -> bool:
        return await self.stat(path) is not None

    async def file_size(self, path: str) -> int:
        remote = validate_ps2_path(path)
        size = await self._size(remote)
        if size is not None:
            return size
        entry = await self.stat(remote)
        if entry is None:
            raise Ps2NotFoundError(f"não existe no PS2: {remote}")
        if entry.is_dir:
            raise Ps2FtpError(f"é um diretório: {remote}")
        return entry.size

    async def download_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        remote = validate_ps2_path(path)

        def operation(ftp: ftplib.FTP) -> bytes:
            buffer = io.BytesIO()

            def collect(block: bytes) -> None:
                buffer.write(block)
                if max_bytes is not None and buffer.tell() > max_bytes:
                    raise Ps2FtpError(f"arquivo maior que {max_bytes} bytes: {remote}")

            ftp.retrbinary(f"RETR {remote}", collect)
            return buffer.getvalue()

        return await self._run(operation)

    async def download_file(self, path: str, destination: Path) -> int:
        """Baixa para `destination` (só aparece completo). Devolve o tamanho."""
        remote = validate_ps2_path(path)

        def operation(ftp: ftplib.FTP) -> int:
            partial = destination.with_name(f".{uuid.uuid4().hex}.part")
            try:
                with _local_errors():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    handle = partial.open("xb")
                with handle:

                    def write(block: bytes) -> None:
                        with _local_errors():
                            handle.write(block)

                    ftp.retrbinary(f"RETR {remote}", write)
                with _local_errors():
                    size = partial.stat().st_size
                    os.replace(partial, destination)
                return size
            finally:
                partial.unlink(missing_ok=True)

        return await self._run(operation)

    # --- escrita ---

    async def upload_bytes(self, path: str, data: bytes) -> None:
        remote = validate_ps2_path(path, write=True)
        await self._run(lambda ftp: ftp.storbinary(f"STOR {remote}", io.BytesIO(data)))

    async def upload_file(self, path: str, source: Path) -> None:
        remote = validate_ps2_path(path, write=True)

        def operation(ftp: ftplib.FTP) -> None:
            with _local_errors():
                handle = source.open("rb")
            with handle:
                ftp.storbinary(f"STOR {remote}", _LocalReader(handle))

        await self._run(operation)

    async def delete(self, path: str) -> None:
        """Apaga um arquivo. Não é erro se ele já não existir."""
        remote = validate_ps2_path(path, write=True)
        try:
            await self._run(lambda ftp: ftp.voidcmd(f"DELE {remote}"))
        except Ps2CommandError:
            if await self.exists(remote):
                raise

    async def ensure_dir(self, path: str) -> None:
        """Cria o diretório e os pais que faltarem (abaixo da unidade)."""
        segments = validate_ps2_path(path).split("/")[1:]
        if len(segments) < 2:
            raise Ps2PathError("ensure_dir exige um caminho dentro de uma unidade")
        for depth in range(3, len(segments) + 1):
            prefix = "/" + "/".join(segments[:depth])
            try:
                await self._run(lambda ftp, p=prefix: ftp.voidcmd(f"MKD {p}"))
            except Ps2CommandError as error:
                try:  # já existe? `CWD` não serve para conferir no ps2ftpd
                    await self.list_dir(prefix)
                except Ps2CommandError:
                    raise error from None


def _is_allowed(parent: str, name: str) -> bool:
    try:
        validate_ps2_path(f"{parent.rstrip('/')}/{name}")
    except Ps2PathError:
        return False
    return True


class _local_errors:
    """Converte `OSError` do disco local, que não deve ser repetido como falha de rede."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: object, exc: BaseException | None, traceback: object) -> None:
        if isinstance(exc, OSError):
            raise Ps2LocalError(f"falha no disco local: {exc}") from exc


class _LocalReader:
    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle

    def read(self, size: int = -1) -> bytes:
        with _local_errors():
            return self._handle.read(size)


class Ps2FtpClient:
    def __init__(
        self,
        host: str,
        port: int = 21,
        *,
        username: str | None = None,
        password: str | None = None,
        connect_timeout: float = 10.0,
        transfer_timeout: float = 120.0,
        max_attempts: int = 3,
        backoff_seconds: float = 0.5,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts deve ser pelo menos 1")
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.transfer_timeout = transfer_timeout
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self._username = username
        self._password = password
        self._lock = asyncio.Lock()
        self._owner: asyncio.Task | None = None
        self._sessions = 0  # sessões abertas ou na fila
        self._probe_task: asyncio.Task[ProbeResult] | None = None
        self._last_probe: ProbeResult | None = None

    @property
    def busy(self) -> bool:
        """Há uma sessão ou sondagem usando (ou esperando) a conexão."""
        return bool(self._sessions) or self._lock.locked()

    def _connect_blocking(self) -> ftplib.FTP:
        started = time.perf_counter()
        ftp = ftplib.FTP(encoding=ENCODING)
        banner = None
        try:
            banner = ftp.connect(self.host, self.port, timeout=self.connect_timeout)
            ftp.login(self._username or "anonymous", self._password or "")
            ftp.voidcmd("TYPE I")
        except BaseException as exc:
            ftp.close()
            self._last_probe = ProbeResult(False, banner=_banner(banner), error=_describe(exc))
            raise
        latency = round((time.perf_counter() - started) * 1000, 1)
        self._last_probe = ProbeResult(True, latency_ms=latency, banner=_banner(banner))
        # O `ftplib` usa `ftp.timeout` nas conexões de dados.
        ftp.timeout = self.transfer_timeout
        ftp.sock.settimeout(self.transfer_timeout)
        return ftp

    @asynccontextmanager
    async def session(self) -> AsyncIterator[Ps2FtpSession]:
        """Acesso exclusivo ao PS2 até o fim do bloco."""
        current = asyncio.current_task()
        if current is not None and current is self._owner:
            raise RuntimeError("sessão FTP já aberta nesta tarefa (o lock não é reentrante)")
        self._sessions += 1
        try:
            async with self._lock:
                self._owner = current
                session = Ps2FtpSession(self)
                try:
                    yield session
                finally:
                    try:
                        await run_uncancellable(session._close())
                    finally:
                        self._owner = None
        finally:
            self._sessions -= 1

    async def probe_status(self) -> ProbeResult:
        """Testa a conexão, sem repetir. Nunca espera por uma sessão longa.

        Com o PS2 ocupado, devolve o resultado da última conexão.
        """
        if self._sessions:
            return self._last_probe or ProbeResult(
                False, error="conexão FTP ocupada; estado ainda desconhecido"
            )
        if self._probe_task is None or self._probe_task.done():
            self._probe_task = asyncio.create_task(self._probe())
        return await asyncio.shield(self._probe_task)

    async def _probe(self) -> ProbeResult:
        def operation() -> ProbeResult:
            try:
                ftp = self._connect_blocking()
            except ftplib.all_errors:
                return self._last_probe
            result = self._last_probe
            try:
                ftp.sock.settimeout(self.connect_timeout)
                ftp.quit()
            except ftplib.all_errors:
                pass
            finally:
                ftp.close()
            return result

        async with self._lock:
            return await run_uncancellable(asyncio.to_thread(operation))

    # --- atalhos de uma operação só ---

    async def list_dir(self, path: str) -> list[Ps2Entry]:
        async with self.session() as session:
            return await session.list_dir(path)

    async def stat(self, path: str) -> Ps2Entry | None:
        async with self.session() as session:
            return await session.stat(path)

    async def exists(self, path: str) -> bool:
        async with self.session() as session:
            return await session.exists(path)

    async def file_size(self, path: str) -> int:
        async with self.session() as session:
            return await session.file_size(path)

    async def download_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        async with self.session() as session:
            return await session.download_bytes(path, max_bytes=max_bytes)

    async def download_file(self, path: str, destination: Path) -> int:
        async with self.session() as session:
            return await session.download_file(path, destination)

    async def upload_bytes(self, path: str, data: bytes) -> None:
        async with self.session() as session:
            await session.upload_bytes(path, data)

    async def upload_file(self, path: str, source: Path) -> None:
        async with self.session() as session:
            await session.upload_file(path, source)

    async def delete(self, path: str) -> None:
        async with self.session() as session:
            await session.delete(path)

    async def ensure_dir(self, path: str) -> None:
        async with self.session() as session:
            await session.ensure_dir(path)


def _banner(welcome: str | None) -> str | None:
    if not welcome:
        return None
    text = welcome.split("\n", 1)[0].removeprefix("220").lstrip("- ")
    return "".join(c for c in text if c.isprintable())[:200] or None
