"""Shared management-token authentication for console and public endpoints."""
import secrets

from fastapi import HTTPException


def require_admin(authorization: str, token: str):
    expected = "Bearer " + token
    if (not token or not isinstance(authorization, str)
            or not secrets.compare_digest(authorization.encode(), expected.encode())):
        raise HTTPException(401, "管理令牌不正确")
