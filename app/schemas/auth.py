"""Request/response models for the auth API.

CONTRACT — change only in a contract PR. docs/openapi.json is generated from these.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.jobs import _Model


# Fields are plain strings on purpose: the account rules (app/auth/accounts.py) answer with
# `{detail: {code, message}}`, which a pydantic constraint here would preempt.
class SignupRequest(_Model):
    username: str = Field(description="4-32 letters, digits or _; case-insensitive")
    password: str = Field(description="At least 8 characters")
    name: str = Field(description="Display name, 1-100 characters after trimming")


class LoginRequest(_Model):
    username: str
    password: str


class TokenResponse(_Model):
    access_token: str = Field(description="JWT; send as `Authorization: Bearer <token>`")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Lifetime in seconds")


class User(_Model):
    id: int
    username: str = Field(description="Stored lowercased")
    name: str
    created_at: datetime
