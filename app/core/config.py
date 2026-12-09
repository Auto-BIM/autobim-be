"""Settings loaded from config/settings.yaml with env overrides."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = ROOT_DIR / "config" / "settings.yaml"


class SegSettings(BaseModel):
    bundle_dir: str | None = None  # model bundle folder (SYSTEM_SPEC 3.1); required when `seg` is used
    threads: int = Field(default=2, gt=0)  # ONNX Runtime intra-op threads


class ReplaySettings(BaseModel):
    pack_dir: str | None = None
    variant: str = "gt"


class ModelSettings(BaseModel):
    wall_segmenter: str = "fake"
    opening_detector: str = "fake"
    dimension_reader: str = "fake"
    seg: SegSettings = Field(default_factory=SegSettings)
    replay: ReplaySettings = Field(default_factory=ReplaySettings)


class StorageSettings(BaseModel):
    data_dir: str = "data/jobs"
    # Account data kept past job TTL: the SQLite database and users' uploaded drawings.
    user_dir: str = "data/user"


class DatabaseSettings(BaseModel):
    url: str | None = None  # SQLAlchemy URL; None = SQLite file <user_dir>/autobim.db


class AuthSettings(BaseModel):
    jwt_secret: str | None = None  # from AUTOBIM_JWT_SECRET only; never put it in settings.yaml
    access_token_minutes: int = Field(default=24 * 60, gt=0)


class LimitsSettings(BaseModel):
    max_upload_mb: int = Field(default=30, gt=0)
    max_pixels: int = Field(default=40_000_000, gt=0)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


class JobsSettings(BaseModel):
    max_concurrent: int = Field(default=1, gt=0)
    ttl_hours: float = Field(default=72, gt=0, le=24 * 365 * 100, allow_inf_nan=False)


class CorsSettings(BaseModel):
    allow_origins: list[str] = Field(default_factory=lambda: ["*"])  # [] turns CORS off


class RecognitionSettings(BaseModel):
    """Image-path recognition. Every length factor is relative to the drawing's wall thickness."""

    review_confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    min_component_area_factor: float = Field(default=4.0, gt=0)  # R1: drop blobs < f * t^2
    run_len_factor: float = Field(default=2.5, gt=0)  # R3: min run length max(f * t, 15)
    thin_factor: float = Field(default=0.4, ge=0)  # R3: drop bands thinner than f * t
    collinear_tol_factor: float = Field(default=0.5, ge=0)  # R5: same line if centers <= f * t
    noise_gap_factor: float = Field(default=1.0, ge=0)  # R5: join gaps <= f * t w/o an opening
    gap_cover_ratio: float = Field(default=0.5, gt=0, le=1.0)  # R5: share of a gap a box covers
    snap_factor: float = Field(default=1.0, ge=0)  # R6: snap ends within t_other / 2 + f * t
    min_len_factor: float = Field(default=1.0, ge=0)  # R6c: drop walls shorter than f * t
    duplicate_overlap_ratio: float = Field(default=0.25, gt=0, le=1.0)  # same wall seen twice
    building_link_factor: float = Field(default=1.0, ge=0)  # R5b: walls <= f * t apart are linked
    other_plan_ratio: float = Field(default=0.3, gt=0, le=1.0)  # R5b: 2nd body >= r * largest
    max_opening_dist_factor: float = Field(default=20.0, gt=0)  # R9: drop nearest > f * t away


class Settings(BaseModel):
    models: ModelSettings = Field(default_factory=ModelSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    limits: LimitsSettings = Field(default_factory=LimitsSettings)
    jobs: JobsSettings = Field(default_factory=JobsSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    cors: CorsSettings = Field(default_factory=CorsSettings)
    recognition: RecognitionSettings = Field(default_factory=RecognitionSettings)

    @property
    def data_dir(self) -> Path:
        path = Path(self.storage.data_dir)
        return path if path.is_absolute() else ROOT_DIR / path

    @property
    def user_dir(self) -> Path:
        path = Path(self.storage.user_dir)
        return path if path.is_absolute() else ROOT_DIR / path

    @property
    def drawings_dir(self) -> Path:
        return self.user_dir / "drawings"

    @property
    def database_url(self) -> str:
        return self.database.url or f"sqlite:///{self.user_dir / 'autobim.db'}"


_ENV_MODEL_OVERRIDES = {
    "AUTOBIM_WALL_SEGMENTER": "wall_segmenter",
    "AUTOBIM_OPENING_DETECTOR": "opening_detector",
    "AUTOBIM_DIMENSION_READER": "dimension_reader",
}
_ENV_SEG_OVERRIDES = {
    "AUTOBIM_SEG_BUNDLE": "bundle_dir",
    "AUTOBIM_SEG_THREADS": "threads",
}
_ENV_REPLAY_OVERRIDES = {
    "AUTOBIM_REPLAY_PACK": "pack_dir",
    "AUTOBIM_REPLAY_VARIANT": "variant",
}
_ENV_LIMIT_OVERRIDES = {
    "AUTOBIM_MAX_UPLOAD_MB": "max_upload_mb",
    "AUTOBIM_MAX_PIXELS": "max_pixels",
}


def load_settings(path: str | Path | None = None) -> Settings:
    path = Path(path or os.environ.get("AUTOBIM_CONFIG") or DEFAULT_CONFIG_PATH)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    limits = raw["limits"] = raw.get("limits") or {}
    for env, field in _ENV_LIMIT_OVERRIDES.items():
        if value := os.environ.get(env):
            limits[field] = value  # validated (and coerced to int) with the rest of the file
    if value := os.environ.get("AUTOBIM_CORS_ORIGINS"):
        cors = raw["cors"] = raw.get("cors") or {}
        cors["allow_origins"] = [origin.strip() for origin in value.split(",") if origin.strip()]
    models = raw["models"] = raw.get("models") or {}
    seg = models["seg"] = models.get("seg") or {}
    for env, field in _ENV_SEG_OVERRIDES.items():
        if value := os.environ.get(env):
            seg[field] = value  # validated (and coerced to int) with the rest of the file
    replay = models["replay"] = models.get("replay") or {}
    for env, field in _ENV_REPLAY_OVERRIDES.items():
        if value := os.environ.get(env):
            replay[field] = value
    settings = Settings.model_validate(raw)
    for env, field in _ENV_MODEL_OVERRIDES.items():
        if value := os.environ.get(env):
            setattr(settings.models, field, value)
    if data_dir := os.environ.get("AUTOBIM_DATA_DIR"):
        settings.storage.data_dir = data_dir
    if user_dir := os.environ.get("AUTOBIM_USER_DIR"):
        settings.storage.user_dir = user_dir
    if url := os.environ.get("AUTOBIM_DATABASE_URL"):
        settings.database.url = url
    if secret := os.environ.get("AUTOBIM_JWT_SECRET"):
        settings.auth.jwt_secret = secret
    return settings


@lru_cache
def get_settings() -> Settings:
    return load_settings()
