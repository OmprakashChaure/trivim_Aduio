from __future__ import annotations
import hmac
from fastapi import Header, HTTPException, status

def require_session_token(expected_token: str):
    async def check_token(x_trivim_token: str | None = Header(default=None)) -> None:
        if x_trivim_token is None or not hmac.compare_digest(x_trivim_token, expected_token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "UNAUTHORIZED"})
    return check_token
