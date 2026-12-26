"""Rotas do PS2 via FTP."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.config import get_settings
from app.services.ps2_ftp_service import Ps2FtpService

router = APIRouter(prefix="/api/ps2/ftp", tags=["ps2-ftp"])


class Ps2StatusResponse(BaseModel):
    configured: bool
    online: bool
    ip: str | None
    port: int
    latency_ms: float | None
    banner: str | None
    error: str | None


async def get_ps2_service(request: Request) -> Ps2FtpService:
    """Uma instância por aplicação, criada no primeiro uso.

    É `async` para rodar no event loop: não há duas criações simultâneas.
    """
    service = getattr(request.app.state, "ps2_ftp_service", None)
    if service is None:
        service = request.app.state.ps2_ftp_service = Ps2FtpService(get_settings())
    return service


@router.get("/status", response_model=Ps2StatusResponse)
async def ftp_status(service: Ps2FtpService = Depends(get_ps2_service)) -> Ps2StatusResponse:
    return Ps2StatusResponse(**asdict(await service.get_status()))
