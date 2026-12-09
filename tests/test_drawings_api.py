"""Logged-in uploads keep the original as a drawing; jobs and drawings are owner-only."""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256

import pytest

from app.jobs import store as store_module


def _code(response) -> str:
    return response.json()["detail"]["code"]


@pytest.fixture
def alice(login) -> dict[str, str]:
    return login("alice_01")


@pytest.fixture
def bob(login) -> dict[str, str]:
    return login("bob_0001")


def _upload(client, png_bytes, headers=None, filename="평면도.png"):
    response = client.post(
        "/api/jobs", files={"file": (filename, png_bytes, "image/png")}, headers=headers or {}
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_logged_in_upload_saves_drawing(auth_client, png_bytes, alice):
    job = _upload(auth_client, png_bytes, alice)
    assert job["drawing_id"]
    listed = auth_client.get("/api/drawings", headers=alice)
    assert listed.status_code == 200
    (drawing,) = listed.json()
    assert drawing["id"] == job["drawing_id"]
    assert drawing["filename"] == "평면도.png"
    assert drawing["source_type"] == "image"
    assert drawing["content_type"] == "image/png"
    assert drawing["size_bytes"] == len(png_bytes)
    assert drawing["sha256"] == sha256(png_bytes).hexdigest()
    assert drawing["latest_job_id"] == job["id"]
    assert "storage_path" not in drawing
    assert auth_client.get(f"/api/drawings/{drawing['id']}", headers=alice).json() == drawing
    owned = auth_client.get(f"/api/jobs/{job['id']}", headers=alice).json()
    assert owned["status"] == "succeeded"
    assert owned["drawing_id"] == drawing["id"]


def test_download_original(auth_client, png_bytes, alice):
    job = _upload(auth_client, png_bytes, alice)
    response = auth_client.get(f"/api/drawings/{job['drawing_id']}/file", headers=alice)
    assert response.status_code == 200
    assert response.content == png_bytes
    assert response.headers["content-type"] == "image/png"
    assert "filename*=utf-8''%ED%8F%89%EB%A9%B4%EB%8F%84.png" in response.headers[
        "content-disposition"
    ]


def test_drawings_require_login(auth_client):
    response = auth_client.get("/api/drawings")
    assert response.status_code == 401
    assert _code(response) == "not_authenticated"


def test_anonymous_upload_is_not_saved(auth_client, png_bytes, alice, auth_settings):
    job = _upload(auth_client, png_bytes)
    assert job["drawing_id"] is None
    assert auth_client.get("/api/drawings", headers=alice).json() == []
    assert not auth_settings.drawings_dir.exists()
    # Anonymous jobs stay open to anyone with the ID, logged in or not.
    assert auth_client.get(f"/api/jobs/{job['id']}", headers=alice).status_code == 200
    assert auth_client.get(f"/api/jobs/{job['id']}").status_code == 200


def test_rejected_upload_saves_nothing(auth_client, alice, auth_settings):
    response = auth_client.post(
        "/api/jobs", files={"file": ("notes.txt", b"hello", "text/plain")}, headers=alice
    )
    assert response.status_code == 415
    assert auth_client.get("/api/drawings", headers=alice).json() == []
    assert not auth_settings.drawings_dir.exists()


def test_others_job_is_404(auth_client, png_bytes, alice, bob):
    job = _upload(auth_client, png_bytes, alice)
    for headers in (bob, {}):
        get = auth_client.get(f"/api/jobs/{job['id']}", headers=headers)
        assert get.status_code == 404
        assert _code(get) == "job_not_found"
        supplement = auth_client.post(
            f"/api/jobs/{job['id']}/supplement", json={}, headers=headers
        )
        assert supplement.status_code == 404
        assert _code(supplement) == "job_not_found"
        file = auth_client.get(f"/api/jobs/{job['id']}/files/glb", headers=headers)
        assert file.status_code == 404
        assert _code(file) == "job_not_found"
    store = auth_client.app.state.store
    assert store.get(job["id"]).downloads == 0  # the refused download released its pin
    # The owner can do all three.
    assert auth_client.get(f"/api/jobs/{job['id']}/files/glb", headers=alice).status_code == 200
    assert (
        auth_client.post(f"/api/jobs/{job['id']}/supplement", json={}, headers=alice).status_code
        == 202
    )


def test_others_drawing_is_404(auth_client, png_bytes, alice, bob):
    drawing_id = _upload(auth_client, png_bytes, alice)["drawing_id"]
    assert auth_client.get("/api/drawings", headers=bob).json() == []
    for method, path in [
        ("get", f"/api/drawings/{drawing_id}"),
        ("get", f"/api/drawings/{drawing_id}/file"),
        ("delete", f"/api/drawings/{drawing_id}"),
        ("post", f"/api/drawings/{drawing_id}/jobs"),
    ]:
        response = getattr(auth_client, method)(path, headers=bob)
        assert response.status_code == 404, path
        assert _code(response) == "drawing_not_found"
    assert auth_client.get(f"/api/drawings/{drawing_id}", headers=alice).status_code == 200


def test_unknown_drawing_is_404(auth_client, alice):
    response = auth_client.get("/api/drawings/nope", headers=alice)
    assert response.status_code == 404
    assert _code(response) == "drawing_not_found"


def test_delete_removes_row_and_file(auth_client, png_bytes, alice, auth_settings):
    drawing_id = _upload(auth_client, png_bytes, alice)["drawing_id"]
    (path,) = (auth_settings.drawings_dir).rglob("*.png")
    response = auth_client.delete(f"/api/drawings/{drawing_id}", headers=alice)
    assert response.status_code == 204
    assert response.content == b""
    assert not path.exists()
    assert auth_client.get(f"/api/drawings/{drawing_id}", headers=alice).status_code == 404
    assert auth_client.get(f"/api/drawings/{drawing_id}/file", headers=alice).status_code == 404


def test_delete_removes_its_jobs(auth_client, png_bytes, alice):
    first = _upload(auth_client, png_bytes, alice)
    other = _upload(auth_client, png_bytes, alice)  # another drawing; must survive
    second = auth_client.post(f"/api/drawings/{first['drawing_id']}/jobs", headers=alice).json()
    store = auth_client.app.state.store
    dirs = [store.get(job["id"]).dir for job in (first, second)]
    assert all(path.is_dir() for path in dirs)
    assert auth_client.delete(f"/api/drawings/{first['drawing_id']}", headers=alice).status_code == 204
    assert not any(path.exists() for path in dirs)  # input copy and outputs are gone
    for job in (first, second):
        assert store.get(job["id"]) is None
        response = auth_client.get(f"/api/jobs/{job['id']}", headers=alice)
        assert response.status_code == 404
        assert _code(response) == "job_not_found"
    assert auth_client.get(f"/api/jobs/{other['id']}", headers=alice).status_code == 200
    assert store.get(other["id"]).dir.is_dir()


def test_delete_waits_for_active_download(auth_client, png_bytes, alice):
    job = _upload(auth_client, png_bytes, alice)
    store = auth_client.app.state.store
    record = store.acquire_download(job["id"])  # a response is still sending its file
    assert auth_client.delete(f"/api/drawings/{job['drawing_id']}", headers=alice).status_code == 204
    assert record.dir.is_dir()  # kept while the download runs
    assert auth_client.get(f"/api/jobs/{job['id']}", headers=alice).status_code == 404
    assert auth_client.get(f"/api/jobs/{job['id']}/files/glb", headers=alice).status_code == 404
    store.release_download(job["id"])
    assert not record.dir.exists()
    assert store.get(job["id"]) is None


def test_rerun_drawing_creates_new_job(auth_client, png_bytes, alice):
    first = _upload(auth_client, png_bytes, alice)
    response = auth_client.post(f"/api/drawings/{first['drawing_id']}/jobs", headers=alice)
    assert response.status_code == 202
    second = response.json()
    assert second["id"] != first["id"]
    assert second["drawing_id"] == first["drawing_id"]
    assert second["input"] == first["input"]
    assert auth_client.get(f"/api/jobs/{second['id']}", headers=alice).json()["status"] == "succeeded"
    drawing = auth_client.get(f"/api/drawings/{first['drawing_id']}", headers=alice).json()
    assert drawing["latest_job_id"] == second["id"]
    assert len(auth_client.get("/api/drawings", headers=alice).json()) == 1  # no new drawing


def test_drawing_outlives_job_ttl(auth_client, png_bytes, alice, monkeypatch):
    job = _upload(auth_client, png_bytes, alice)
    store = auth_client.app.state.store
    now = store_module._now()
    monkeypatch.setattr(store_module, "_now", lambda: now + timedelta(hours=73))
    store.cleanup()
    assert store.get(job["id"]) is None
    assert auth_client.get(f"/api/jobs/{job['id']}", headers=alice).status_code == 404
    drawing = auth_client.get(f"/api/drawings/{job['drawing_id']}", headers=alice)
    assert drawing.status_code == 200
    assert drawing.json()["latest_job_id"] == job["id"]  # kept; the job itself has expired
    file = auth_client.get(f"/api/drawings/{job['drawing_id']}/file", headers=alice)
    assert file.content == png_bytes
    # And it can be converted again.
    rerun = auth_client.post(f"/api/drawings/{job['drawing_id']}/jobs", headers=alice)
    assert rerun.status_code == 202
