"""Ponto de entrada da API."""

import asyncio
import logging
import os
import signal
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from app import __version__
from app.api import art, events, games, inbox, mx4sio, ps2_ftp, settings as settings_api
from app.api.errors import register_error_handlers
from app.config import REPO_ROOT, Settings, get_settings
from app.db.database import Database
from app.services import runtime_settings
from app.services.art_service import ArtService
from app.services.events import EventBus
from app.services.inbox_processor import InboxEvent, InboxProcessor
from app.services.mx4sio_sync import Mx4sioSyncService
from app.services.ps2_ftp_service import Ps2FtpService
from app.services.watcher import InboxWatcher

logger = logging.getLogger(__name__)

FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
# Contra DNS rebinding; `ALLOWED_HOSTS` acrescenta nomes e IPs de LAN/Tailscale.
DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]", "testserver")
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# No Windows o `mimetypes` lê o registro, que pode dar `text/plain` para `.js`;
# o navegador então recusa o módulo e a página fica em branco.
_STATIC_MEDIA_TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
}


class HealthResponse(BaseModel):
    status: str
    version: str
    watcher_running: bool
    games_count: int
    pending_art_count: int


@contextmanager
def _close_streams_on_signal(bus: EventBus) -> Iterator[None]:
    """O uvicorn espera as respostas abertas antes de encerrar o `lifespan`.

    Sem isto, um cliente SSE conectado impediria o Ctrl+C de parar o servidor.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    loop = asyncio.get_running_loop()
    previous = {}
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        handler = signal.getsignal(number) if number is not None else None
        if not callable(handler):
            continue

        def chained(signum, frame, handler=handler) -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(bus.close)
            handler(signum, frame)

        signal.signal(number, chained)
        previous[number] = handler
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _serve_frontend(app: FastAPI, dist: Path) -> None:
    """Build estático da SPA; rotas desconhecidas devolvem o `index.html`."""
    root = dist.resolve()

    def respond(file: Path) -> FileResponse:
        return FileResponse(file, media_type=_STATIC_MEDIA_TYPES.get(file.suffix.lower()))

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        # Caminho absoluto ou UNC: nem chega a ser consultado.
        if path.startswith(("/", "\\")) or PureWindowsPath(path).drive:
            return respond(root / "index.html")
        try:
            target = (root / path).resolve()
            is_file = target.is_relative_to(root) and target.is_file()
        except (OSError, ValueError):
            is_file = False
        return respond(target if is_file else root / "index.html")


def create_app(settings: Settings | None = None, *, start_watcher: bool = True) -> FastAPI:
    """Monta a aplicação. Nada é criado em disco antes do `lifespan`."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        current = runtime_settings.load(settings or get_settings())
        database = Database(current.database_path)
        bus = EventBus()
        art_service = ArtService(current, database)

        def on_inbox_event(event: InboxEvent) -> None:
            bus.publish("inbox", asdict(event))

        processor = InboxProcessor(
            current, database, on_event=on_inbox_event, art_service=art_service
        )
        app.state.settings = current
        app.state.database = database
        app.state.events = bus
        app.state.art_service = art_service
        app.state.inbox_processor = processor
        app.state.ps2_ftp_service = Ps2FtpService(current, events=bus)
        app.state.mx4sio_service = Mx4sioSyncService(current, database, events=bus)

        watcher = InboxWatcher(processor) if start_watcher else None
        if watcher is None:
            await processor.prepare()
        else:
            await watcher.start()
        app.state.watcher = watcher
        try:
            with _close_streams_on_signal(bus):
                yield
        finally:
            bus.close()
            if watcher is not None:
                await watcher.stop()

    app = FastAPI(title="ps2-opl-hub", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def reject_cross_site_writes(request: Request, call_next):
        # O CORS não impede o envio de formulários (multipart) por outro site.
        origin = request.headers.get("origin")
        if (
            request.method not in _SAFE_METHODS
            and origin is not None
            and origin not in DEV_ORIGINS
            and urlsplit(origin).netloc != request.headers.get("host")
        ):
            return JSONResponse({"detail": "origem não permitida"}, status_code=403)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(DEV_ORIGINS),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    extra_hosts = (host.strip() for host in os.environ.get("ALLOWED_HOSTS", "").split(","))
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[*DEFAULT_HOSTS, *filter(None, extra_hosts)],
    )
    register_error_handlers(app)
    for module in (games, art, inbox, ps2_ftp, mx4sio, settings_api, events):
        app.include_router(module.router)

    @app.get("/api/health", response_model=HealthResponse)
    async def health(request: Request) -> HealthResponse:
        # Não expor configuração aqui: caminhos, IPs e credenciais são privados.
        database = getattr(request.app.state, "database", None)
        total, pending = await database.count_games() if database else (0, 0)
        watcher = getattr(request.app.state, "watcher", None)
        return HealthResponse(
            status="ok",
            version=__version__,
            watcher_running=watcher is not None and watcher.running,
            games_count=total,
            pending_art_count=pending,
        )

    if (FRONTEND_DIST / "index.html").is_file():
        _serve_frontend(app, FRONTEND_DIST)
    return app


app = create_app()


if __name__ == "__main__":
    config = get_settings()
    uvicorn.run(app, host=config.web_host, port=config.web_port)
