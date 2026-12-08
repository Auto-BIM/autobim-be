"""Sign-up, login, and token lookup on top of the users table."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.tokens import InvalidToken, decode_token
from app.db.models import User, utcnow

USERNAME_PATTERN = re.compile(r"[A-Za-z0-9_]{4,32}")
PASSWORD_MIN_LENGTH = 8
NAME_MAX_LENGTH = 100


class AccountError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_username(username: str) -> str:
    """Usernames are case-insensitive: stored and compared lowercased."""
    if not USERNAME_PATTERN.fullmatch(username):
        raise AccountError(
            "invalid_username", "username must be 4-32 characters of letters, digits or _"
        )
    return username.lower()


def check_password_rule(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise AccountError(
            "weak_password", f"password must be at least {PASSWORD_MIN_LENGTH} characters"
        )


def create_user(session: Session, username: str, password: str, name: str) -> User:
    username = normalize_username(username)
    check_password_rule(password)
    name = name.strip()
    if not name or len(name) > NAME_MAX_LENGTH:
        raise AccountError("invalid_name", f"name must be 1-{NAME_MAX_LENGTH} characters")
    if session.scalar(select(User.id).where(User.username == username)) is not None:
        raise AccountError("username_taken", f"username {username!r} is already taken")
    user = User(username=username, password_hash=hash_password(password), name=name)
    session.add(user)
    try:
        session.commit()
    except IntegrityError:  # a concurrent sign-up took the name between the check and the insert
        session.rollback()
        raise AccountError("username_taken", f"username {username!r} is already taken") from None
    return user


def authenticate(session: Session, username: str, password: str) -> User:
    """Return the user or raise `invalid_credentials` (same error for unknown name and bad password)."""
    user = None
    if USERNAME_PATTERN.fullmatch(username):
        user = session.scalar(select(User).where(User.username == username.lower()))
    if not verify_password(user.password_hash if user else None, password) or user is None:
        raise AccountError("invalid_credentials", "wrong username or password")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    session.commit()
    return user


def user_for_token(session: Session, token: str, secret: str) -> User:
    """Raise InvalidToken for a bad token, a deleted user, or a revoked token version."""
    claims = decode_token(token, secret)
    user = session.get(User, claims.user_id)
    if user is None or user.token_version != claims.token_version:
        raise InvalidToken("token is revoked or its user no longer exists")
    return user


def revoke_tokens(session: Session, user: User) -> None:
    """Invalidate every token issued to this user so far (password change, log out everywhere)."""
    user.token_version += 1
    session.commit()


def change_password(session: Session, user: User, old_password: str, new_password: str) -> None:
    if not verify_password(user.password_hash, old_password):
        raise AccountError("invalid_credentials", "wrong password")
    check_password_rule(new_password)
    user.password_hash = hash_password(new_password)
    revoke_tokens(session, user)
