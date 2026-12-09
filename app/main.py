"""FastAPI application entry point: `uvicorn app.main:app`."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.drawings import router as drawings_router
from app.api.jobs import router as jobs_router
from app.core.config import ModelSettings, Settings, get_settings
from app.db.engine import make_engine, make_sessionmaker
from app.db.migrate import upgrade
from app.jobs.store import JobStore
from app.models.registry import Models, build_models
from app.schemas.jobs import HealthResponse

API_VERSION = "0.4.0"

log = logging.getLogger("uvicorn.error")


def _model_name(models: Models, configured: ModelSettings) -> str:
    """`/health` `model`: the bundle name if the segmenter reports one, else what is configured.

    A model adapter that loads a bundle (issue #5) exposes its name as `model_name`.
    """
    name = getattr(models.wall_segmenter, "model_name", None)
    if isinstance(name, str) and name:
        return name
    names = dict.fromkeys([configured.wall_segmenter, configured.opening_detector])  # unique
    return "+".join(names)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="Auto-BIM API",
        version=API_VERSION,
        description="2D floor plan (image/DXF) -> Plan -> 3D (.glb) / per-wall .dxf / IFC / JSON",
    )
    if settings.cors.allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors.allow_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.state.settings = settings
    app.state.store = JobStore(settings.data_dir, settings.jobs)
    app.state.models = build_models(settings.models)
    # Migrate at startup: safe because the server runs a single uvicorn worker.
    upgrade(settings.database_url)
    app.state.db_engine = make_engine(settings.database_url)
    app.state.sessionmaker = make_sessionmaker(app.state.db_engine)
    if not settings.auth.jwt_secret:
        log.warning(
            "AUTOBIM_JWT_SECRET is not set: login is off "
            "(/api/auth/* and /api/drawings/* answer 503 auth_disabled)"
        )
    app.include_router(jobs_router)
    app.include_router(auth_router)
    app.include_router(drawings_router)

    @app.get("/health", tags=["meta"], summary="Liveness check and the configured models")
    def health() -> HealthResponse:
        configured = settings.models
        return HealthResponse(
            status="ok",
            wall_segmenter=configured.wall_segmenter,
            opening_detector=configured.opening_detector,
            model=_model_name(app.state.models, configured),
        )

    return app


def __getattr__(name: str) -> FastAPI:
    """Build `app` on first access (`uvicorn app.main:app`), not on import.

    create_app migrates the configured database, so importing this module (tests, the OpenAPI
    exporter) must not create data/user/autobim.db as a side effect.
    """
    if name == "app":
        built = globals()["app"] = create_app()
        return built
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
