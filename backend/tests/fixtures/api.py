"""Apoio aos testes da API: aplicação com `lifespan` e cliente HTTP, sem rede."""

import io
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from PIL import Image

from app.config import Settings
from app.main import create_app


def png_bytes(size: tuple[int, int] = (32, 48), color: str = "red") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


@asynccontextmanager
async def running_app(
    settings: Settings, *, start_watcher: bool = False
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    app = create_app(settings, start_watcher=start_watcher)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client
