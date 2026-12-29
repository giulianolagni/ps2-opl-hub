"""Stack Docker (compose, Dockerfiles, Samba) e smoke test do servidor real.

Nenhum teste precisa do Docker. O `entrypoint.sh` do Samba roda num `sh` local,
com os comandos do Alpine substituídos por funções: isso confere a lógica do
script, não o comportamento do `smbd`.
"""

import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
import yaml
from pydantic import SecretStr

from app import main
from app.config import REPO_ROOT, Settings
from app.core.library import OPL_DIRECTORIES

SMB_DIR = REPO_ROOT / "docker" / "smb"
SMB_SERVICE = "ps2-smb"


def read(*parts: str) -> str:
    return REPO_ROOT.joinpath(*parts).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(read("docker-compose.yml"))


def directives(text: str) -> list[str]:
    """Linhas de um `smb.conf` sem comentários nem indentação."""
    return [line.strip() for line in text.splitlines() if line.strip()[:1] not in ("", "#", ";")]


# --- docker-compose.yml ---


def test_compose_services_and_profile(compose: dict):
    services = compose["services"]

    assert set(services) == {"ps2-opl-hub", SMB_SERVICE, "ps2-udpbd"}
    assert services["ps2-udpbd"]["profiles"] == ["udpbd"]
    assert "profiles" not in services["ps2-opl-hub"]
    assert "profiles" not in services[SMB_SERVICE]
    for service in services.values():
        assert service["restart"] == "unless-stopped"


def test_compose_app_service(compose: dict):
    app = compose["services"]["ps2-opl-hub"]

    assert app["build"] == "."
    assert app["ports"] == ["${APP_BIND:-127.0.0.1}:${PS2HUB_WEB_PORT:-8095}:${PS2HUB_WEB_PORT:-8095}"]
    assert app["volumes"] == ["./data:/app/data"]
    assert app["env_file"] == [{"path": ".env", "required": False}]
    # Valores do `.env` que não valem dentro do container são substituídos.
    environment = app["environment"]
    assert environment["PS2HUB_WEB_HOST"] == "0.0.0.0"
    assert environment["PS2HUB_MX4SIO_MOUNT_DIR"] == ""
    assert environment["PS2HUB_SMB_DIR"] == "/app/data/PS2SMB"


def test_smb_service_sees_only_the_share(compose: dict):
    smb = compose["services"][SMB_SERVICE]

    assert smb["build"] == "./docker/smb"
    assert smb["volumes"] == ["./data/PS2SMB:/ps2smb"]
    assert smb["ports"] == ["${SMB_BIND:-127.0.0.1}:${PS2HUB_SMB_PORT:-445}:445"]
    # Sem `env_file`: o Samba não recebe os outros segredos do `.env`.
    assert "env_file" not in smb
    assert smb.get("network_mode") is None and not smb.get("privileged")
    assert smb["networks"] == ["smb"]
    for name in ("PS2HUB_SMB_SHARE_NAME", "PS2HUB_SMB_USERNAME", "PS2HUB_SMB_PASSWORD"):
        assert smb["environment"][name].startswith("${" + name + ":-")
    assert smb["environment"]["PS2HUB_SMB_PASSWORD"] == "${PS2HUB_SMB_PASSWORD:-}"


def test_udpbd_port_and_read_only_image(compose: dict):
    udpbd = compose["services"]["ps2-udpbd"]

    assert udpbd["ports"] == ["48573:48573/udp"]
    [volume] = udpbd["volumes"]
    assert volume["source"] == "${PS2HUB_UDPBD_IMAGE:-./data/udpbd/ps2games.img}"
    assert volume["target"] == "/image.img"
    assert volume["read_only"] is True


def test_no_fixed_ips_in_docker_files():
    files = [REPO_ROOT / "docker-compose.yml", REPO_ROOT / "Dockerfile"]
    files += [path for path in (REPO_ROOT / "docker").rglob("*") if path.is_file()]

    for path in files:
        found = set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", path.read_text(encoding="utf-8")))
        assert found <= {"0.0.0.0", "127.0.0.1"}, path.name


# --- Samba ---


def test_smb_conf_template():
    lines = directives(read("docker", "smb", "smb.conf.template"))

    for expected in (
        "workgroup = WORKGROUP",
        "server min protocol = NT1",
        "client min protocol = NT1",
        "ntlm auth = ntlmv1-permitted",
        "lanman auth = yes",
        "[@SHARE_NAME@]",
        "path = /ps2smb",
        "browsable = yes",
        "read only = no",
    ):
        assert expected in lines
    # Nada restringe a escrita em VMC/ e CFG/.
    assert not [line for line in lines if line.startswith(("veto files", "write list"))]


def test_smb_image_creates_samba_runtime_directories():
    dockerfile = read("docker", "smb", "Dockerfile")

    for directory in ("/run/samba", "/var/cache/samba", "/var/lib/samba/private"):
        assert re.search(rf"mkdir -p [^\n]*{directory}\b", dockerfile)


def test_both_services_share_the_file_owner(compose: dict):
    app, smb = (compose["services"][name]["environment"] for name in ("ps2-opl-hub", SMB_SERVICE))

    for name in ("PS2HUB_PUID", "PS2HUB_PGID"):
        assert app[name] == smb[name] == "${" + name + ":-1000}"


def test_entrypoint_creates_opl_directories():
    script = read("docker", "smb", "entrypoint.sh")
    match = re.search(r"^for name in ([A-Z ]+); do$", script, re.MULTILINE)

    assert match and tuple(match[1].split()) == OPL_DIRECTORIES
    assert "exec smbd --foreground --no-process-group" in script


@pytest.mark.parametrize(
    "path",
    [
        *sorted((REPO_ROOT / "docker").rglob("*.sh")),
        SMB_DIR / "smb.conf.template",
    ],
    ids=lambda path: path.relative_to(REPO_ROOT).as_posix(),
)
def test_container_files_use_lf(path: Path):
    assert b"\r" not in path.read_bytes()


def test_gitattributes_keeps_lf():
    """Com `core.autocrlf=true`, o checkout no Windows traria CRLF."""
    lines = read(".gitattributes").splitlines()

    assert "*.sh text eol=lf" in lines
    assert "docker/** text eol=lf" in lines


def find_sh() -> str | None:
    found = shutil.which("sh")
    if found:
        return found
    git = shutil.which("git")  # Git for Windows fora do PATH de `sh`
    if git:
        candidate = Path(git).resolve().parents[1] / "bin" / "sh.exe"
        if candidate.is_file():
            return str(candidate)
    return None


# `getent` só conhece o root; o resto apenas registra o que recebeu.
STUBS = """
getent() { [ "$1 $2" = "passwd root" ]; }
id() { echo 0; }
addgroup() { :; }
adduser() { echo "$*" >"$STUB_DIR/adduser"; }
smbpasswd() { echo "$*" >"$STUB_DIR/smbpasswd.args"; cat >"$STUB_DIR/smbpasswd.stdin"; }
testparm() { :; }
smbd() { echo "$*" >"$STUB_DIR/smbd"; }
find() { :; }
chmod() { :; }
"""


def run_entrypoint(tmp_path: Path, **variables: str) -> subprocess.CompletedProcess[str]:
    sh = find_sh()
    if sh is None:
        pytest.skip("sem um `sh` neste computador")
    shutil.copy(SMB_DIR / "smb.conf.template", tmp_path / "smb.conf.template")
    script = read("docker", "smb", "entrypoint.sh")
    for old, new in (
        ("SHARE_DIR=/ps2smb\n", f"SHARE_DIR='{(tmp_path / 'share').as_posix()}'\n"),
        ("CONFIG=/etc/samba/smb.conf\n", f"CONFIG='{(tmp_path / 'smb.conf').as_posix()}'\n"),
        ("exec smbd ", "smbd "),
    ):
        assert old in script
        script = script.replace(old, new)
    harness = tmp_path / "harness.sh"
    stubs = f"STUB_DIR='{tmp_path.as_posix()}'\n{STUBS}"
    harness.write_text(stubs + script, encoding="utf-8", newline="\n")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PS2HUB_")}
    return subprocess.run(
        [sh, harness.as_posix()],
        env={**env, **variables},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def test_entrypoint_guest_access(tmp_path: Path):
    result = run_entrypoint(tmp_path, SMB_ALLOW_GUEST="1")

    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in (tmp_path / "share").iterdir()) == sorted(OPL_DIRECTORIES)
    conf = (tmp_path / "smb.conf").read_text(encoding="utf-8")
    lines = directives(conf)
    assert "[PS2SMB]" in lines
    assert "map to guest = Bad User" in lines
    assert "guest ok = yes" in lines
    assert "guest account = ps2hub" in lines
    assert "force user = ps2hub" in lines
    assert not [line for line in lines if line.startswith("valid users")]
    assert not re.search(r"@[A-Z_]+@", "\n".join(lines))
    assert not (tmp_path / "smbpasswd.args").exists()
    assert (tmp_path / "smbd").is_file()


def test_entrypoint_authenticated_access(tmp_path: Path):
    password = f"{uuid.uuid4().hex[:10]} |&\\"  # caracteres que quebrariam um `sed`

    result = run_entrypoint(
        tmp_path,
        PS2HUB_SMB_SHARE_NAME="JOGOS",
        PS2HUB_SMB_USERNAME="Console",
        PS2HUB_SMB_PASSWORD=password,
    )

    assert result.returncode == 0, result.stderr
    conf = (tmp_path / "smb.conf").read_text(encoding="utf-8")
    lines = directives(conf)
    assert "[JOGOS]" in lines
    assert "map to guest = Never" in lines
    assert "guest ok = no" in lines
    assert "guest account = nobody" in lines
    assert "valid users = console" in lines
    # A senha chega só pela entrada padrão do `smbpasswd`.
    stdin = (tmp_path / "smbpasswd.stdin").read_text(encoding="utf-8")
    assert stdin.splitlines() == [password, password]
    for text in (conf, (tmp_path / "smbpasswd.args").read_text(), result.stdout, result.stderr):
        assert password not in text


@pytest.mark.parametrize(
    "variables",
    [
        {},  # guest exige SMB_ALLOW_GUEST=1
        {"PS2HUB_SMB_USERNAME": "console"},  # sem senha: nunca vira guest
        {"PS2HUB_SMB_PASSWORD": "sem-usuario"},
        {"PS2HUB_SMB_USERNAME": "root", "PS2HUB_SMB_PASSWORD": "x"},
        {"PS2HUB_SMB_USERNAME": "Root", "PS2HUB_SMB_PASSWORD": "x"},
        {"PS2HUB_SMB_USERNAME": "a b", "PS2HUB_SMB_PASSWORD": "x"},
        {"PS2HUB_SMB_USERNAME": "-a", "PS2HUB_SMB_PASSWORD": "x"},
        {"PS2HUB_SMB_USERNAME": "1000", "PS2HUB_SMB_PASSWORD": "x"},
        {"PS2HUB_SMB_USERNAME": "console", "PS2HUB_SMB_PASSWORD": "a\nb"},
        {"PS2HUB_SMB_SHARE_NAME": "global"},
        {"PS2HUB_SMB_SHARE_NAME": "a|b"},
        {"PS2HUB_PUID": "0"},
    ],
)
def test_entrypoint_rejects_invalid_configuration(tmp_path: Path, variables: dict[str, str]):
    result = run_entrypoint(tmp_path, **variables)

    assert result.returncode == 1, result.stderr
    assert result.stderr.startswith("ps2-smb: ")
    assert not (tmp_path / "smbd").exists()


# --- Imagem da aplicação ---


def test_app_dockerfile():
    dockerfile = read("Dockerfile")

    stages = re.findall(r"^FROM (\S+)", dockerfile, re.MULTILINE)
    assert stages == ["node:22-alpine", "python:3.12-slim"]
    assert "RUN npm ci" in dockerfile and "RUN npm run build" in dockerfile
    assert "COPY --from=frontend /build/dist /app/frontend/dist" in dockerfile
    assert re.search(r"HEALTHCHECK[^\n]*\\\n\s+CMD .*/api/health", dockerfile)
    assert "uvicorn app.main:app" in dockerfile
    assert "${PS2HUB_WEB_HOST:-0.0.0.0}" in dockerfile
    assert "${PS2HUB_WEB_PORT:-8095}" in dockerfile
    assert "setpriv --reuid=" in read("docker", "app", "entrypoint.sh")


def test_dockerignore():
    lines = set(read(".dockerignore").splitlines())

    assert {
        ".git", "data/", "**/.env", "**/.venv", "**/node_modules",
        "**/.pytest_cache", "**/.pytest_tmp",
    } <= lines


# --- Smoke test ---


def _secret() -> SecretStr:
    return SecretStr(uuid.uuid4().hex)


@pytest.fixture
def live_server(settings: Settings) -> Iterator[str]:
    """`uvicorn` de verdade, em uma porta livre, servindo o `frontend/dist` real."""
    if not (main.FRONTEND_DIST / "index.html").is_file():
        pytest.skip("rode `npm run build` em frontend/ antes do smoke test")
    server = uvicorn.Server(
        uvicorn.Config(main.create_app(settings), host="127.0.0.1", port=0, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "o servidor não subiu"
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=30)


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """A configuração de teste com segredos falsos, para conferir que não saem."""
    return settings.model_copy(
        update={
            "smb_username": "console",
            "smb_password": _secret(),
            "ps2_ftp_password": _secret(),
        }
    )


def test_smoke_real_server(live_server: str, settings: Settings):
    with httpx.Client(base_url=live_server, timeout=30, trust_env=False) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert '<div id="root">' in page.text
        [script] = re.findall(r'src="(/assets/[^"]+\.js)"', page.text)
        bundle = client.get(script)
        assert bundle.headers["content-type"].startswith("text/javascript")
        # O build servido é o do código atual.
        assert "ps2-smb" in bundle.text

        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["watcher_running"] is True

        response = client.get("/api/settings")
        assert response.status_code == 200
        card = response.json()["opl_network_card"]
        assert card["share_name"] == "PS2SMB"
        assert card["username"] == "console"
        assert card["password_configured"] is True
        for secret in (settings.smb_password, settings.ps2_ftp_password):
            assert secret.get_secret_value() not in response.text
