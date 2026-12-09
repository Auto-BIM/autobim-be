"""Response models for the drawings API.

CONTRACT — change only in a contract PR. docs/openapi.json is generated from these.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from app.schemas.jobs import _Model
from app.schemas.plan import SourceType


class Drawing(_Model):
    """An uploaded floor plan kept for its owner until deleted (job TTL does not apply)."""

    id: str
    filename: str = Field(description="Original upload file name")
    source_type: SourceType
    content_type: str | None = Field(default=None, description="Upload `Content-Type`")
    size_bytes: int
    sha256: str = Field(description="Hex SHA-256 of the file")
    latest_job_id: str | None = Field(
        default=None,
        description="Most recent conversion job of this drawing; it may have expired (job TTL)",
    )
    created_at: datetime
