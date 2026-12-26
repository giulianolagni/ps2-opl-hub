"""Dependências das rotas: os serviços criados no `lifespan` e guardados em `app.state`."""

from fastapi import Request

from app.art.image_processor import list_game_art
from app.config import Settings, get_settings
from app.db.database import Database
from app.db.models import Game
from app.services.art_service import ArtService
from app.services.events import EventBus
from app.services.inbox_processor import InboxProcessor
from app.services.mx4sio_sync import Mx4sioSyncService
from app.services.ps2_ftp_service import Ps2FtpService


# Todas são `async` para rodar no event loop, e não no pool de threads.
async def get_app_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


async def get_database(request: Request) -> Database:
    return request.app.state.database


async def get_event_bus(request: Request) -> EventBus:
    return request.app.state.events


async def get_art_service(request: Request) -> ArtService:
    return request.app.state.art_service


async def get_inbox_processor(request: Request) -> InboxProcessor:
    return request.app.state.inbox_processor


async def get_mx4sio_service(request: Request) -> Mx4sioSyncService:
    return request.app.state.mx4sio_service


async def get_ps2_service(request: Request) -> Ps2FtpService:
    """Uma instância por aplicação (a conexão única com o PS2 depende disso).

    Sem `lifespan`, é criada no primeiro uso.
    """
    service = getattr(request.app.state, "ps2_ftp_service", None)
    if service is None:
        service = Ps2FtpService(await get_app_settings(request))
        request.app.state.ps2_ftp_service = service
    return service


def art_slots(settings: Settings, game: Game) -> list[str]:
    return [slot.value for slot in list_game_art(settings.smb_dir, game.game_id)]
