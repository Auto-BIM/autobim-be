"""A logged-in user's saved drawings. Paths and response shapes are CONTRACT (see docs/api.md)."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse

from app.api.jobs import schedule_job
from app.auth.deps import CurrentUser, DbSession, require_auth_enabled
from app.db import models
from app.drawings import service
from app.schemas.drawings import Drawing
from app.schemas.jobs import ErrorResponse, Job, JobInput
from app.schemas.plan import SourceType

_404 = {404: {"model": ErrorResponse, "description": "Drawing not found (or owned by someone else)"}}

router = APIRouter(
    prefix="/api/drawings",
    tags=["drawings"],
    dependencies=[Depends(require_auth_enabled)],
    responses={
        401: {"model": ErrorResponse, "description": "Missing, invalid or expired token"},
        503: {"model": ErrorResponse, "description": "Login is not configured (auth_disabled)"},
    },
)


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _out(drawing: models.Drawing) -> Drawing:
    return Drawing(
        id=drawing.id,
        filename=drawing.filename,
        source_type=SourceType(drawing.source_type),
        content_type=drawing.content_type,
        size_bytes=drawing.size_bytes,
        sha256=drawing.sha256,
        latest_job_id=drawing.latest_job_id,
        created_at=drawing.created_at,
    )


def _drawing(session: DbSession, user: models.User, drawing_id: str) -> models.Drawing:
    drawing = service.get_drawing(session, user, drawing_id)
    if drawing is None:
        raise _error(404, "drawing_not_found", f"drawing {drawing_id!r} not found")
    return drawing


@router.get("", response_model=list[Drawing], summary="My drawings, newest first")
def list_drawings(user: CurrentUser, session: DbSession) -> list[Drawing]:
    return [_out(drawing) for drawing in service.list_drawings(session, user)]


@router.get("/{drawing_id}", response_model=Drawing, responses=_404, summary="One of my drawings")
def get_drawing(drawing_id: str, user: CurrentUser, session: DbSession) -> Drawing:
    return _out(_drawing(session, user, drawing_id))


@router.get(
    "/{drawing_id}/file",
    response_class=FileResponse,
    responses={
        **_404,
        200: {"description": "The original upload, with its file name and Content-Type"},
    },
    summary="Download the original upload",
)
def get_drawing_file(
    request: Request, drawing_id: str, user: CurrentUser, session: DbSession
) -> FileResponse:
    drawing = _drawing(session, user, drawing_id)
    path = service.drawing_file(request.app.state.settings.drawings_dir, drawing)
    if not path.is_file():
        raise _error(404, "file_not_found", f"drawing {drawing_id!r} file is missing")
    return FileResponse(
        path,
        filename=drawing.filename,
        media_type=drawing.content_type or "application/octet-stream",
    )


@router.delete(
    "/{drawing_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=_404,
    summary="Delete a drawing, its file, and the jobs made from it",
)
def delete_drawing(
    request: Request, drawing_id: str, user: CurrentUser, session: DbSession
) -> Response:
    drawing = _drawing(session, user, drawing_id)
    service.delete_drawing(session, request.app.state.settings.drawings_dir, drawing)
    request.app.state.store.delete_drawing_jobs(drawing_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{drawing_id}/jobs",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Job,
    responses=_404,
    summary="Convert the saved drawing again as a new job (updates latest_job_id)",
)
def create_drawing_job(
    request: Request,
    background: BackgroundTasks,
    drawing_id: str,
    user: CurrentUser,
    session: DbSession,
) -> Job:
    drawing = _drawing(session, user, drawing_id)
    path = service.drawing_file(request.app.state.settings.drawings_dir, drawing)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise _error(404, "file_not_found", f"drawing {drawing_id!r} file is missing") from None
    job_input = JobInput(
        filename=drawing.filename,
        type=SourceType(drawing.source_type),
        content_type=drawing.content_type,
    )
    job = request.app.state.store.create(job_input, data, owner_id=user.id, drawing_id=drawing.id)
    service.set_latest_job(session, drawing, job.id)
    schedule_job(request, background, job.id)
    return job
