"""Servidor FTP local que imita o `ps2ftpd` do wLaunchELF / PS2Net.

Reproduz as peculiaridades que importam para o cliente: formato do `LIST`, `CWD`
que sempre responde 250, `550` para `SIZE` e `MKD`, `500` para `LIST`/`RETR` de
algo inexistente e `502` para `MLSD`. O sistema de arquivos fica em memória.
"""

import contextlib
import socket
import threading
import time
from dataclasses import dataclass

USERNAME = "ps2dev"
PASSWORD = "ps2dev"

ORIGINAL_ELF = b"\x7fELF" + b"original-opl" * 4096
ORIGINAL_CFG = b"last_played=1\r\nvmode=0\r\neth_mode=2\r\n"

INITIAL_FILES: dict[str, bytes] = {
    "/mc/0/BESLES-50001/icon.sys": b"PS2D" + bytes(960),
    "/mc/0/BESLES-50001/save.dat": bytes(range(256)) * 64,
    "/mc/0/OPL/conf_opl.cfg": ORIGINAL_CFG,
    "/mc/0/BOOT/OPNPS2LD.ELF": ORIGINAL_ELF,
    "/mc/1/BASLUS-20312/save.bin": b"\x00\x01\x02\x03" * 512,
    "/mx4sio/DVD/jogo.iso": b"nunca acessar",
}


@dataclass
class Fault:
    """Falha injetada nas próximas `times` ocorrências de `command`.

    `disconnect` derruba a sessão (no `STOR`, grava só metade do arquivo antes);
    `truncate` grava metade e responde sucesso, como o `ps2ftpd` faz quando o envio
    é interrompido; `reply` responde `reply` sem executar o comando.
    """

    command: str
    kind: str = "disconnect"
    path: str | None = None
    times: int = 1
    skip: int = 0
    reply: str = "451 Falha transitoria."


class _Disconnect(Exception):
    pass


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] or "/"


def _join(cwd: str, argument: str) -> str:
    parts = [] if argument.startswith("/") else [p for p in cwd.split("/") if p]
    for part in argument.split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/" + "/".join(parts)


class MockPs2FtpServer:
    def __init__(
        self,
        files: dict[str, bytes] | None = None,
        *,
        size_supported: bool = True,
        command_delay: float = 0.0,
        anonymous: bool = False,
    ) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/"}
        for path, data in (INITIAL_FILES if files is None else files).items():
            self.add_file(path, data)
        self.size_supported = size_supported
        self.command_delay = command_delay
        self.anonymous = anonymous
        """Como o `-anonymous` do ps2ftpd: `USER anonymous` entra sem senha."""
        self.faults: list[Fault] = []
        self.commands: list[str] = []
        self.list_overrides: dict[str, list[str]] = {}
        self.connections = 0
        self.active_connections = 0
        self.max_concurrent_connections = 0
        self.gate = threading.Event()
        """Enquanto limpo, as transferências (`RETR`/`STOR`) ficam paradas."""
        self.gate.set()
        self.gated = {"RETR", "STOR"}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sockets: set[socket.socket] = set()
        self._threads: list[threading.Thread] = []
        self._listener: socket.socket | None = None
        self.port = 0

    # --- ciclo de vida ---

    def start(self) -> "MockPs2FtpServer":
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(0.05)
        self.port = self._listener.getsockname()[1]
        self._spawn(self._accept_loop)
        return self

    def stop(self) -> None:
        self._stop.set()
        self.gate.set()
        for sock in list(self._sockets):
            with contextlib.suppress(OSError):
                sock.close()
        for thread in self._threads:
            thread.join(timeout=5)
        if self._listener is not None:
            self._listener.close()

    def __enter__(self) -> "MockPs2FtpServer":
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    def _spawn(self, target, *args) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads.append(thread)
        thread.start()

    # --- conteúdo ---

    def add_dir(self, path: str) -> None:
        while path != "/":
            self.dirs.add(path)
            path = _parent(path)

    def add_file(self, path: str, data: bytes) -> None:
        self.add_dir(_parent(path))
        self.files[path] = data

    def inject(self, command: str, kind: str = "disconnect", **options: object) -> None:
        self.faults.append(Fault(command, kind, **options))

    def received(self, command: str) -> list[str]:
        return [line for line in self.commands if line.split(" ", 1)[0].upper() == command]

    def _take_fault(self, command: str, path: str) -> Fault | None:
        with self._lock:
            for fault in self.faults:
                if fault.command != command or fault.times <= 0:
                    continue
                if fault.path not in (None, path):
                    continue
                if fault.skip > 0:
                    fault.skip -= 1
                    return None
                fault.times -= 1
                return fault
        return None

    # --- protocolo ---

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with self._lock:
                self.connections += 1
                self.active_connections += 1
                self.max_concurrent_connections = max(
                    self.max_concurrent_connections, self.active_connections
                )
            self._sockets.add(connection)
            self._spawn(self._serve, connection)

    def _serve(self, connection: socket.socket) -> None:
        session = _Session(self, connection)
        try:
            connection.settimeout(10)
            session.run()
        except (_Disconnect, OSError):
            pass
        finally:
            session.release()
            session.close_passive()
            self._sockets.discard(connection)
            connection.close()


class _Session:
    def __init__(self, server: MockPs2FtpServer, connection: socket.socket) -> None:
        self.server = server
        self.connection = connection
        self.cwd = "/"
        self.user = ""
        self.logged_in = False
        self.passive: socket.socket | None = None
        self.released = False

    def release(self) -> None:
        """Desconta a conexão antes de o cliente poder perceber que ela acabou."""
        with self.server._lock:
            if not self.released:
                self.released = True
                self.server.active_connections -= 1

    def reply(self, line: str) -> None:
        self.connection.sendall(f"{line}\r\n".encode("latin-1"))

    def drop(self) -> None:
        self.release()
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)
        raise _Disconnect

    def run(self) -> None:
        self.reply("220 ps2ftpd ready.")
        reader = self.connection.makefile("rb")
        try:
            while True:
                raw = reader.readline()
                if not raw:
                    return
                line = raw.decode("latin-1").removesuffix("\n").removesuffix("\r")
                command, _, argument = line.partition(" ")
                command = command.upper()
                self.server.commands.append(line)
                if self.server.command_delay:
                    time.sleep(self.server.command_delay)
                if command == "QUIT":
                    self.release()
                    self.reply("221 Goodbye.")
                    return
                self.dispatch(command, argument)
        finally:
            reader.close()

    def dispatch(self, command: str, argument: str) -> None:
        if command == "USER":
            self.user = argument
            if argument == "anonymous" and self.server.anonymous:
                self.logged_in = True
                return self.reply("230 User logged in.")
            return self.reply("331 Password required.")
        if command == "PASS":
            if self.logged_in:
                return self.reply("503 Already authenticated.")
            self.logged_in = self.user == USERNAME and argument == PASSWORD
            return self.reply("230 User logged in." if self.logged_in else "530 Login incorrect.")
        if not self.logged_in:
            return self.reply("530 Please login with USER and PASS.")

        path = _join(self.cwd, argument) if argument else self.cwd
        # `STOR` trata as próprias falhas, depois de receber parte dos dados.
        if command != "STOR" and (fault := self.server._take_fault(command, path)):
            if fault.kind == "disconnect":
                self.drop()
            self.close_passive()
            return self.reply(fault.reply)

        handler = getattr(self, f"do_{command.lower()}", None)
        if command == "MLSD":
            self.close_passive()
            return self.reply("502 Command not implemented.")
        if handler is None:
            return self.reply("500 Not understood.")
        handler(path, argument)

    # --- comandos ---

    def do_syst(self, path: str, argument: str) -> None:
        self.reply("215 UNIX Type: L8")

    def do_noop(self, path: str, argument: str) -> None:
        self.reply("200 NOOP command successful.")

    def do_type(self, path: str, argument: str) -> None:
        self.reply("200 Type set.")

    def do_pwd(self, path: str, argument: str) -> None:
        self.reply(f'257 "{self.cwd}"')

    def do_cwd(self, path: str, argument: str) -> None:
        self.cwd = path  # o ps2ftpd não confere se existe
        self.reply("250 Command successful.")

    def do_cdup(self, path: str, argument: str) -> None:
        self.cwd = _join(self.cwd, "..")
        self.reply("250 Command successful.")

    def do_pasv(self, path: str, argument: str) -> None:
        self.close_passive()
        self.passive = socket.create_server(("127.0.0.1", 0))
        self.passive.settimeout(5)
        port = self.passive.getsockname()[1]
        self.reply(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255}).")

    def close_passive(self) -> None:
        if self.passive is not None:
            self.passive.close()
            self.passive = None

    def open_data(self) -> socket.socket:
        data, _ = self.passive.accept()
        data.settimeout(5)
        self.close_passive()
        self.reply("150 Opening BINARY connection.")
        return data

    def wait_gate(self, command: str) -> None:
        if command in self.server.gated:
            self.server.gate.wait(10)

    def send_data(self, payload: bytes) -> None:
        with self.open_data() as data:
            data.sendall(payload)
        self.reply("226 Command successful.")

    def children(self, path: str) -> list[tuple[str, bool, int]]:
        entries = [
            (name.rsplit("/", 1)[1], True, 0)
            for name in self.server.dirs
            if name != "/" and _parent(name) == path
        ]
        entries += [
            (name.rsplit("/", 1)[1], False, len(data))
            for name, data in self.server.files.items()
            if _parent(name) == path
        ]
        return sorted(entries)

    def do_list(self, path: str, argument: str) -> None:
        if path not in self.server.dirs:
            self.close_passive()
            return self.reply("500 Unable to open directory.")
        lines = self.server.list_overrides.get(path)
        if lines is None:
            entries = self.children(path)
            if path.startswith("/mc/") and path.count("/") > 2:
                entries = [(".", True, 0), ("..", True, 0), *entries]
            lines = [
                f"{'d' if is_dir else '-'}rwxrwxrwx   1 ps2      ps2 {size:>13} "
                f"Jan  5 12:00 {name}"
                for name, is_dir, size in entries
            ]
        self.send_data("".join(f"{line}\r\n" for line in lines).encode("latin-1"))

    def do_nlst(self, path: str, argument: str) -> None:
        if path not in self.server.dirs:
            self.close_passive()
            return self.reply("500 Unable to open directory.")
        names = "".join(f"{name}\r\n" for name, _, _ in self.children(path))
        self.send_data(names.encode("latin-1"))

    def do_retr(self, path: str, argument: str) -> None:
        if path not in self.server.files:
            self.close_passive()
            return self.reply("500 File not found.")
        self.wait_gate("RETR")
        self.send_data(self.server.files[path])

    def do_stor(self, path: str, argument: str) -> None:
        fault = self.server._take_fault("STOR", path)
        if fault and fault.kind == "reply":
            self.close_passive()
            return self.reply(fault.reply)
        if _parent(path) not in self.server.dirs or path in self.server.dirs:
            self.close_passive()
            return self.reply("500 Could not create file.")
        self.wait_gate("STOR")
        with self.open_data() as data:
            self.server.files[path] = b""  # O_TRUNC
            received = bytearray()
            while chunk := data.recv(65536):
                received += chunk
        if fault:
            self.server.files[path] = bytes(received[: len(received) // 2])
            if fault.kind == "disconnect":
                self.drop()
        else:
            self.server.files[path] = bytes(received)
        self.reply("226 Command successful.")

    def do_size(self, path: str, argument: str) -> None:
        if not self.server.size_supported:
            return self.reply("502 Command not implemented.")
        if path not in self.server.files:
            return self.reply("550 Could not get filesize.")
        self.reply(f"213 {len(self.server.files[path])}")

    def do_mkd(self, path: str, argument: str) -> None:
        taken = path in self.server.dirs or path in self.server.files
        if taken or _parent(path) not in self.server.dirs:
            return self.reply("550 Command failed.")
        self.server.dirs.add(path)
        self.reply("250 Command successful.")

    def do_dele(self, path: str, argument: str) -> None:
        if self.server.files.pop(path, None) is None:
            return self.reply("550 Command failed.")
        self.reply("250 Command successful.")
