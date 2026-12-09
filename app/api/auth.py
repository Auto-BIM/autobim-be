"""Sign-up and login. Paths and request/response shapes are CONTRACT (see docs/api.md)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status

from app.auth import accounts
from app.auth.accounts import AccountError
from app.auth.deps import CurrentUser, DbSession, auth_error, require_auth_enabled
from app.auth.tokens import issue_token
from app.db import models
from app.schemas.auth import LoginRequest, SignupRequest, TokenResponse, User
from app.schemas.jobs import ErrorResponse

_401 = {401: {"model": ErrorResponse, "description": "Missing, invalid or expired token"}}
_503 = {503: {"model": ErrorResponse, "description": "Login is not configured (auth_disabled)"}}

router = APIRouter(
    prefix="/api/auth",
    tags=["auth"],
    dependencies=[Depends(require_auth_enabled)],
    responses=_503,
)


def user_out(user: models.User) -> User:
    return User(id=user.id, username=user.username, name=user.name, created_at=user.created_at)


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=User,
    responses={
        409: {"model": ErrorResponse, "description": "username_taken"},
        422: {
            "model": ErrorResponse,
            "description": "invalid_username, weak_password or invalid_name "
            "(a malformed body keeps FastAPI's validation error format)",
        },
    },
    summary="Create an account",
)
def signup(body: SignupRequest, session: DbSession) -> User:
    try:
        user = accounts.create_user(session, body.username, body.password, body.name)
    except AccountError as exc:
        code = 409 if exc.code == "username_taken" else 422
        raise auth_error(code, exc.code, exc.message) from exc
    return user_out(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    responses={401: {"model": ErrorResponse, "description": "invalid_credentials"}},
    summary="Exchange username and password for an access token",
)
def login(request: Request, body: LoginRequest, session: DbSession) -> TokenResponse:
    try:
        user = accounts.authenticate(session, body.username, body.password)
    except AccountError as exc:
        raise auth_error(401, exc.code, exc.message) from exc
    auth = request.app.state.settings.auth
    token, expires_in = issue_token(
        user.id, user.token_version, auth.jwt_secret, auth.access_token_minutes
    )
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=User, responses=_401, summary="The logged-in user")
def me(user: CurrentUser) -> User:
    return user_out(user)
