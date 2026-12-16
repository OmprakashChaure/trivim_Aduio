from fastapi import Depends, FastAPI
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.auth import require_session_token


@pytest.mark.asyncio
async def test_session_token_is_required_and_compared():
    app = FastAPI()
    app.get("/private", dependencies=[Depends(require_session_token("a" * 48))])(lambda: {"ok": True})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
        assert (await client.get("/private")).status_code == 401
        assert (await client.get("/private", headers={"X-Trivim-Token": "wrong"})).status_code == 401
        assert (await client.get("/private", headers={"X-Trivim-Token": "a" * 48})).status_code == 200
