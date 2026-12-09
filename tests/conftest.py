from __future__ import annotations

import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import AuthSettings, ModelSettings, Settings, StorageSettings
from app.main import create_app
from app.models.registry import build_models
from app.recognition.pipeline import image_to_plan
from app.schemas.plan import Plan


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        models=ModelSettings(wall_segmenter="fake", opening_detector="fake", dimension_reader="fake"),
        # user_dir holds the SQLite DB and saved drawings; never the repo's data/.
        storage=StorageSettings(data_dir=str(tmp_path / "jobs"), user_dir=str(tmp_path / "user")),
    )


@pytest.fixture
def client(settings) -> TestClient:
    return TestClient(create_app(settings))


JWT_SECRET = "test-secret-" + "x" * 32


@pytest.fixture
def auth_settings(settings) -> Settings:
    """`settings` with login turned on (a JWT secret is set)."""
    return settings.model_copy(update={"auth": AuthSettings(jwt_secret=JWT_SECRET)})


@pytest.fixture
def auth_client(auth_settings) -> TestClient:
    return TestClient(create_app(auth_settings))


@pytest.fixture
def png_bytes() -> bytes:
    """Any image works: the fake models ignore its content. Generated, not committed."""
    buf = io.BytesIO()
    Image.fromarray(np.full((70, 100, 3), 255, dtype=np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def fake_plan() -> Plan:
    return image_to_plan(np.zeros((8, 8, 3), np.uint8), build_models(ModelSettings()))


@pytest.fixture
def login(auth_client):
    """Sign up (if needed) and log in on `auth_client`; returns the Authorization header."""

    def _login(username: str = "alice_01", password: str = "correct horse") -> dict[str, str]:
        auth_client.post(
            "/api/auth/signup", json={"username": username, "password": password, "name": username}
        )
        response = auth_client.post(
            "/api/auth/login", json={"username": username, "password": password}
        )
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _login
