"""Ponto de entrada da API."""

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

from app import __version__
from app.api import ps2_ftp
from app.config import get_settings


class HealthResponse(BaseModel):
    status: str
    version: str


def create_app() -> FastAPI:
    app = FastAPI(title="ps2-opl-hub", version=__version__)
    app.include_router(ps2_ftp.router)

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        # Não expor configuração aqui: caminhos, IPs e credenciais são privados.
        return HealthResponse(status="ok", version=__version__)

    return app


app = create_app()


if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(app, host=settings.web_host, port=settings.web_port)
