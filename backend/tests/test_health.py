import httpx

from app import __version__
from app.config import Settings
from app.main import create_app


async def test_health(settings: Settings):
    app = create_app(settings, start_watcher=False)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": __version__,
        "watcher_running": False,
        "games_count": 0,
        "pending_art_count": 0,
    }
