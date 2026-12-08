"""Save, list, read and delete a user's drawings.

Files live at <drawings_dir>/<user_id>/<drawing_id><suffix>; the row stores that path relative
to drawings_dir so the folder can move (another volume, another machine) without a migration.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Drawing, User

_SUFFIX = re.compile(r"\.[a-z0-9]{1,10}")


def _suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return suffix if _SUFFIX.fullmatch(suffix) else ".bin"


def drawing_file(drawings_dir: Path, drawing: Drawing) -> Path:
    return drawings_dir / drawing.storage_path


def save_drawing(
    session: Session,
    drawings_dir: Path,
    user: User,
    *,
    filename: str,
    source_type: str,
    content_type: str | None,
    data: bytes,
) -> Drawing:
    drawing_id = uuid.uuid4().hex
    relative = f"{user.id}/{drawing_id}{_suffix(filename)}"
    path = drawings_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(data)
    os.replace(partial, path)  # a crash never leaves a half-written file under the final name
    drawing = Drawing(
        id=drawing_id,
        user_id=user.id,
        filename=filename,
        source_type=source_type,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        storage_path=relative,
    )
    session.add(drawing)
    try:
        session.commit()
    except BaseException:
        session.rollback()
        path.unlink(missing_ok=True)
        raise
    return drawing


def list_drawings(session: Session, user: User) -> list[Drawing]:
    query = (
        select(Drawing)
        .where(Drawing.user_id == user.id)
        .order_by(Drawing.created_at.desc(), Drawing.id)
    )
    return list(session.scalars(query))


def get_drawing(session: Session, user: User, drawing_id: str) -> Drawing | None:
    """None when it does not exist or belongs to someone else (callers answer 404 for both)."""
    drawing = session.get(Drawing, drawing_id)
    return drawing if drawing is not None and drawing.user_id == user.id else None


def set_latest_job(session: Session, drawing: Drawing, job_id: str) -> None:
    drawing.latest_job_id = job_id
    session.commit()


def delete_drawing(session: Session, drawings_dir: Path, drawing: Drawing) -> None:
    path = drawing_file(drawings_dir, drawing)
    session.delete(drawing)
    session.commit()
    try:  # the row is the source of truth; a leftover file is only logged
        path.unlink(missing_ok=True)
    except OSError:
        logging.getLogger(__name__).warning("drawing %s file_delete_failed", drawing.id)
