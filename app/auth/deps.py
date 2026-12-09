"""FastAPI dependencies: per-request DB session and the logged-in user (JWT Bearer).

Auth is off when `auth.jwt_secret` is unset: login-only endpoints answer 503 `auth_disabled`,
and a request that sends a token anyway gets the same 503 instead of being served anonymously.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.accounts import user_for_token
from app.auth.tokens import InvalidToken
from app.db.models import User

bearer = HTTPBearer(auto_error=False, description="Access token from POST /api/auth/login")

_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


def auth_error(status_code: int, code: str, message: str) -> HTTPException:
    headers = _BEARER_CHALLENGE if status_code == 401 else None
    return HTTPException(status_code, detail={"code": code, "message": message}, headers=headers)


def _secret(request: Request) -> str:
    secret = request.app.state.settings.auth.jwt_secret
    if not secret:
        raise auth_error(503, "auth_disabled", "login is not configured on this server")
    return secret


def require_auth_enabled(request: Request) -> None:
    _secret(request)


def db_session(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as session:
        yield session


Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
DbSession = Annotated[Session, Depends(db_session)]


def _user(request: Request, credentials: HTTPAuthorizationCredentials | None, session: Session) -> User:
    secret = _secret(request)
    if credentials is None:  # HTTPBearer also gives None for a non-Bearer Authorization header
        raise auth_error(401, "invalid_token", "Authorization must be `Bearer <token>`")
    try:
        return user_for_token(session, credentials.credentials, secret)
    except InvalidToken:
        raise auth_error(401, "invalid_token", "access token is invalid or expired") from None


def current_user(request: Request, credentials: Credentials, session: DbSession) -> User:
    _secret(request)  # 503 before 401: a token cannot help while auth is off
    if credentials is None and "authorization" not in request.headers:
        raise auth_error(401, "not_authenticated", "log in and send `Authorization: Bearer <token>`")
    return _user(request, credentials, session)


def optional_user(request: Request, credentials: Credentials, session: DbSession) -> User | None:
    """None without an Authorization header; a bad token is 401, never silently anonymous."""
    if credentials is None and "authorization" not in request.headers:
        return None
    return _user(request, credentials, session)


CurrentUser = Annotated[User, Depends(current_user)]
OptionalUser = Annotated[User | None, Depends(optional_user)]
