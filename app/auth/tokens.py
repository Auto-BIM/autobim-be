"""HS256 JWT access tokens. Claims: sub (user id), ver (users.token_version), iat, exp."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

ALGORITHM = "HS256"


class InvalidToken(Exception):
    """Malformed, badly signed, or expired token."""


@dataclass(frozen=True)
class TokenClaims:
    user_id: int
    token_version: int


def issue_token(
    user_id: int, token_version: int, secret: str, minutes: int, now: datetime | None = None
) -> tuple[str, int]:
    """Return (token, lifetime in seconds)."""
    now = now or datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "ver": token_version,
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM), minutes * 60


def decode_token(token: str, secret: str) -> TokenClaims:
    try:
        payload = jwt.decode(
            token, secret, algorithms=[ALGORITHM], options={"require": ["sub", "ver", "exp"]}
        )
        return TokenClaims(user_id=int(payload["sub"]), token_version=int(payload["ver"]))
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        raise InvalidToken(str(exc)) from exc
