"""/api/auth: sign-up, login, /me, token errors, and auth turned off (no JWT secret)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.auth.tokens import issue_token
from tests.conftest import JWT_SECRET

SIGNUP = {"username": "Alice_01", "password": "correct horse", "name": "앨리스"}


def _code(response) -> str:
    return response.json()["detail"]["code"]


# --- sign-up ---------------------------------------------------------------------------------


def test_signup_returns_user(auth_client):
    response = auth_client.post("/api/auth/signup", json=SIGNUP)
    assert response.status_code == 201
    body = response.json()
    assert body["username"] == "alice_01"  # stored lowercased
    assert body["name"] == "앨리스"
    assert set(body) == {"id", "username", "name", "created_at"}  # no password hash


def test_signup_duplicate_is_409(auth_client):
    assert auth_client.post("/api/auth/signup", json=SIGNUP).status_code == 201
    again = auth_client.post("/api/auth/signup", json={**SIGNUP, "username": "ALICE_01"})
    assert again.status_code == 409
    assert _code(again) == "username_taken"


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("username", "ab", "invalid_username"),
        ("username", "bad name!", "invalid_username"),
        ("password", "short", "weak_password"),
        ("name", "   ", "invalid_name"),
        ("name", "x" * 101, "invalid_name"),
    ],
)
def test_signup_rule_violation_is_422(auth_client, field, value, code):
    response = auth_client.post("/api/auth/signup", json={**SIGNUP, field: value})
    assert response.status_code == 422
    assert _code(response) == code


def test_signup_malformed_body_keeps_fastapi_422(auth_client):
    response = auth_client.post("/api/auth/signup", json={"username": "alice_01"})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


# --- login and /me ---------------------------------------------------------------------------


def test_login_and_me(auth_client):
    auth_client.post("/api/auth/signup", json=SIGNUP)
    response = auth_client.post(
        "/api/auth/login", json={"username": "ALICE_01", "password": "correct horse"}
    )
    assert response.status_code == 200
    token = response.json()
    assert token["token_type"] == "bearer"
    assert token["expires_in"] == 24 * 60 * 60
    me = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "alice_01"


@pytest.mark.parametrize(
    "credentials",
    [
        {"username": "alice_01", "password": "wrong password"},
        {"username": "nobody_here", "password": "correct horse"},
        {"username": "x", "password": "correct horse"},
    ],
)
def test_login_failure_is_401(auth_client, credentials):
    auth_client.post("/api/auth/signup", json=SIGNUP)
    response = auth_client.post("/api/auth/login", json=credentials)
    assert response.status_code == 401
    assert _code(response) == "invalid_credentials"


# --- token errors ----------------------------------------------------------------------------


def test_me_without_token_is_401(auth_client):
    response = auth_client.get("/api/auth/me")
    assert response.status_code == 401
    assert _code(response) == "not_authenticated"
    assert response.headers["www-authenticate"] == "Bearer"


def test_tampered_token_is_401(auth_client, login):
    headers = login()
    token = headers["Authorization"].removeprefix("Bearer ")
    tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    response = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {tampered}"})
    assert response.status_code == 401
    assert _code(response) == "invalid_token"
    assert response.headers["www-authenticate"] == "Bearer"


def test_token_signed_with_another_secret_is_401(auth_client, login):
    login()
    token, _ = issue_token(1, 0, "another-secret-" + "y" * 32, 60)
    response = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert _code(response) == "invalid_token"


def test_expired_token_is_401(auth_client, login):
    login()
    token, _ = issue_token(1, 0, JWT_SECRET, 60, now=datetime.now(UTC) - timedelta(days=2))
    response = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert _code(response) == "invalid_token"


def test_non_bearer_authorization_is_401(auth_client):
    response = auth_client.get("/api/auth/me", headers={"Authorization": "Basic YTpi"})
    assert response.status_code == 401
    assert _code(response) == "invalid_token"


def test_bad_token_on_jobs_is_401_not_anonymous(auth_client, png_bytes):
    for header in ("Bearer not-a-jwt", "Basic YTpi"):
        response = auth_client.post(
            "/api/jobs",
            files={"file": ("plan.png", png_bytes, "image/png")},
            headers={"Authorization": header},
        )
        assert response.status_code == 401
        assert _code(response) == "invalid_token"
        assert response.headers["www-authenticate"] == "Bearer"


# --- auth turned off -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/auth/signup"),
        ("post", "/api/auth/login"),
        ("get", "/api/auth/me"),
        ("get", "/api/drawings"),
        ("get", "/api/drawings/abc"),
        ("get", "/api/drawings/abc/file"),
        ("delete", "/api/drawings/abc"),
        ("post", "/api/drawings/abc/jobs"),
    ],
)
def test_without_secret_auth_routes_are_503(client, method, path):
    kwargs = {"json": SIGNUP} if method == "post" else {}
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 503
    assert _code(response) == "auth_disabled"


def test_without_secret_anonymous_jobs_work(client, png_bytes):
    created = client.post("/api/jobs", files={"file": ("plan.png", png_bytes, "image/png")})
    assert created.status_code == 202
    assert created.json()["drawing_id"] is None
    job = client.get(f"/api/jobs/{created.json()['id']}").json()
    assert job["status"] == "succeeded"
    assert client.get(job["files"]["glb"]).status_code == 200


def test_without_secret_jobs_with_token_is_503(client, png_bytes):
    response = client.post(
        "/api/jobs",
        files={"file": ("plan.png", png_bytes, "image/png")},
        headers={"Authorization": "Bearer whatever"},
    )
    assert response.status_code == 503
    assert _code(response) == "auth_disabled"


def test_startup_migrates_into_user_dir(auth_client, auth_settings, tmp_path):
    assert auth_settings.user_dir == tmp_path / "user"
    assert (auth_settings.user_dir / "autobim.db").is_file()


def test_openapi_same_with_and_without_secret(client, auth_client):
    assert client.app.openapi() == auth_client.app.openapi()
