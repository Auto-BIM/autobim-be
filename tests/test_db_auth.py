"""DB layer, accounts, tokens and drawing storage (no API yet)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app.auth import accounts
from app.auth.accounts import AccountError
from app.auth.tokens import InvalidToken, decode_token, issue_token
from app.core.config import load_settings
from app.db.engine import make_engine, make_sessionmaker
from app.db.migrate import upgrade
from app.db.models import Base, Drawing, User
from app.drawings import service

SECRET = "test-secret-" + "x" * 32


@pytest.fixture
def db_url(tmp_path) -> str:
    url = f"sqlite:///{tmp_path / 'user' / 'autobim.db'}"
    upgrade(url)
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    with make_sessionmaker(engine)() as session:
        yield session


@pytest.fixture
def user(session) -> User:
    return accounts.create_user(session, "Alice_01", "correct horse", "앨리스")


# --- migrations ------------------------------------------------------------------------------


def test_migration_matches_models(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_migration_creates_tables(engine):
    assert {"users", "drawings", "alembic_version"} <= set(inspect(engine).get_table_names())


def test_upgrade_is_idempotent(db_url):
    upgrade(db_url)  # already at head


# --- settings --------------------------------------------------------------------------------


def test_settings_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOBIM_USER_DIR", str(tmp_path / "u"))
    monkeypatch.setenv("AUTOBIM_JWT_SECRET", "s3cret")
    settings = load_settings()
    assert settings.drawings_dir == tmp_path / "u" / "drawings"
    assert settings.database_url == f"sqlite:///{tmp_path / 'u' / 'autobim.db'}"
    assert settings.auth.jwt_secret == "s3cret"
    assert settings.auth.access_token_minutes == 24 * 60
    monkeypatch.setenv("AUTOBIM_DATABASE_URL", "sqlite:///elsewhere.db")
    assert load_settings().database_url == "sqlite:///elsewhere.db"


def test_settings_file_has_no_secret(monkeypatch):
    monkeypatch.delenv("AUTOBIM_JWT_SECRET", raising=False)
    assert load_settings().auth.jwt_secret is None


# --- accounts --------------------------------------------------------------------------------


def test_create_user_normalizes_and_hashes(user):
    assert user.username == "alice_01"
    assert user.password_hash.startswith("$argon2id$")
    assert "correct horse" not in user.password_hash
    assert user.token_version == 0
    assert user.created_at.tzinfo is UTC


@pytest.mark.parametrize("name", ["abc", "a" * 33, "with space", "한글아이디", "dash-name"])
def test_invalid_username(session, name):
    with pytest.raises(AccountError) as exc:
        accounts.create_user(session, name, "long enough", "n")
    assert exc.value.code == "invalid_username"


def test_username_boundaries(session):
    accounts.create_user(session, "abcd", "long enough", "n")
    accounts.create_user(session, "a" * 32, "long enough", "n")


def test_weak_password(session):
    with pytest.raises(AccountError) as exc:
        accounts.create_user(session, "bobby", "1234567", "n")
    assert exc.value.code == "weak_password"
    accounts.create_user(session, "bobby", "12345678", "n")


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_invalid_name(session, name):
    with pytest.raises(AccountError) as exc:
        accounts.create_user(session, "carol", "long enough", name)
    assert exc.value.code == "invalid_name"


def test_duplicate_username_is_case_insensitive(session, user):
    with pytest.raises(AccountError) as exc:
        accounts.create_user(session, "ALICE_01", "another pw", "x")
    assert exc.value.code == "username_taken"


def test_authenticate(session, user):
    found = accounts.authenticate(session, "ALICE_01", "correct horse")
    assert found.id == user.id
    assert found.last_login_at is not None


@pytest.mark.parametrize(
    ("username", "password"),
    [("alice_01", "wrong password"), ("nobody", "correct horse"), ("bad name!", "x")],
)
def test_authenticate_rejects(session, user, username, password):
    with pytest.raises(AccountError) as exc:
        accounts.authenticate(session, username, password)
    assert exc.value.code == "invalid_credentials"


def test_change_password_revokes_tokens(session, user):
    token, _ = issue_token(user.id, user.token_version, SECRET, 60)
    with pytest.raises(AccountError):
        accounts.change_password(session, user, "wrong", "new password")
    accounts.change_password(session, user, "correct horse", "new password")
    with pytest.raises(InvalidToken):
        accounts.user_for_token(session, token, SECRET)
    accounts.authenticate(session, "alice_01", "new password")


# --- tokens ----------------------------------------------------------------------------------


def test_token_round_trip(session, user):
    token, expires_in = issue_token(user.id, user.token_version, SECRET, 24 * 60)
    assert expires_in == 24 * 60 * 60
    assert decode_token(token, SECRET).user_id == user.id
    assert accounts.user_for_token(session, token, SECRET).id == user.id


def test_expired_token():
    past = datetime.now(UTC) - timedelta(days=2)
    token, _ = issue_token(1, 0, SECRET, 60, now=past)
    with pytest.raises(InvalidToken):
        decode_token(token, SECRET)


@pytest.mark.parametrize("token", ["", "not.a.jwt", "a.b.c"])
def test_malformed_token(token):
    with pytest.raises(InvalidToken):
        decode_token(token, SECRET)


def test_wrong_secret_and_tampering():
    token, _ = issue_token(1, 0, SECRET, 60)
    with pytest.raises(InvalidToken):
        decode_token(token, "another secret " + "y" * 32)
    header, payload, signature = token.split(".")
    with pytest.raises(InvalidToken):
        decode_token(f"{header}.{payload}x.{signature}", SECRET)


def test_alg_none_rejected():
    import jwt

    forged = jwt.encode({"sub": "1", "ver": 0, "exp": 9999999999}, key=None, algorithm="none")
    with pytest.raises(InvalidToken):
        decode_token(forged, SECRET)


def test_revoked_and_deleted_user(session, user):
    token, _ = issue_token(user.id, user.token_version, SECRET, 60)
    accounts.revoke_tokens(session, user)
    with pytest.raises(InvalidToken):
        accounts.user_for_token(session, token, SECRET)
    token, _ = issue_token(user.id, user.token_version, SECRET, 60)
    session.delete(user)
    session.commit()
    with pytest.raises(InvalidToken):
        accounts.user_for_token(session, token, SECRET)


# --- drawings --------------------------------------------------------------------------------


def _save(session, drawings_dir, user, data=b"png-bytes", filename="plan.PNG"):
    return service.save_drawing(
        session, drawings_dir, user,
        filename=filename, source_type="image", content_type="image/png", data=data,
    )


def test_save_and_read_drawing(session, tmp_path, user):
    drawings_dir = tmp_path / "drawings"
    drawing = _save(session, drawings_dir, user)
    path = service.drawing_file(drawings_dir, drawing)
    assert path.read_bytes() == b"png-bytes"
    assert path == drawings_dir / str(user.id) / f"{drawing.id}.png"
    assert drawing.size_bytes == 9 and len(drawing.sha256) == 64
    assert not list(path.parent.glob("*.part"))
    assert service.get_drawing(session, user, drawing.id).filename == "plan.PNG"


def test_odd_suffix_is_not_trusted(session, tmp_path, user):
    drawing = _save(session, tmp_path, user, filename="../../evil.sh;rm -rf")
    assert drawing.storage_path == f"{user.id}/{drawing.id}.bin"


def test_list_is_per_user_and_newest_first(session, tmp_path, user):
    other = accounts.create_user(session, "bob_b", "long enough", "밥")
    first = _save(session, tmp_path, user)
    second = _save(session, tmp_path, user)
    second.created_at = first.created_at + timedelta(seconds=1)
    session.commit()
    _save(session, tmp_path, other)
    assert [d.id for d in service.list_drawings(session, user)] == [second.id, first.id]
    assert service.get_drawing(session, other, first.id) is None
    assert service.get_drawing(session, user, "missing") is None


def test_set_latest_job(session, tmp_path, user):
    drawing = _save(session, tmp_path, user)
    service.set_latest_job(session, drawing, "f" * 32)
    session.expire_all()
    assert session.get(Drawing, drawing.id).latest_job_id == "f" * 32


def test_delete_drawing_removes_file(session, tmp_path, user):
    drawing = _save(session, tmp_path, user)
    path = service.drawing_file(tmp_path, drawing)
    service.delete_drawing(session, tmp_path, drawing)
    assert not path.exists()
    assert session.get(Drawing, drawing.id) is None


def test_deleting_user_cascades_rows(session, tmp_path, user):
    drawing_id = _save(session, tmp_path, user).id
    session.delete(user)
    session.commit()
    assert session.get(Drawing, drawing_id) is None


def test_fk_enforced_at_db_level(engine, session, tmp_path, user):
    drawing_id = _save(session, tmp_path, user).id
    with engine.begin() as conn:  # bypass the ORM cascade
        conn.exec_driver_sql("DELETE FROM users WHERE id = ?", (user.id,))
    session.expire_all()
    assert session.get(Drawing, drawing_id) is None


def test_failed_commit_removes_file(session, tmp_path, user, monkeypatch):
    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(session, "commit", boom)
    with pytest.raises(RuntimeError):
        _save(session, tmp_path, user)
    assert not [p for p in (tmp_path / str(user.id)).iterdir()]


# --- review regressions ----------------------------------------------------------------------


def test_batch_migration_keeps_child_rows(tmp_path):
    """Recreating users in batch mode must not cascade-delete drawings (FKs off while migrating)."""
    import shutil

    from alembic import command

    from app.db.migrate import MIGRATIONS_DIR, alembic_config

    scripts = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "versions" / "0002_test.py").write_text(
        "import sqlalchemy as sa\nfrom alembic import op\n"
        "revision = '0002'\ndown_revision = '0001'\nbranch_labels = None\ndepends_on = None\n"
        "def upgrade():\n"
        "    with op.batch_alter_table('users', recreate='always') as batch:\n"
        "        batch.alter_column('name', type_=sa.String(200))\n"
        "def downgrade():\n    pass\n"
    )
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    config = alembic_config(url)
    config.set_main_option("script_location", str(scripts))
    command.upgrade(config, "0001")
    engine = make_engine(url)
    with make_sessionmaker(engine)() as session:
        user = accounts.create_user(session, "keeper", "long enough", "n")
        _save(session, tmp_path / "drawings", user)
    command.upgrade(config, "0002")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM drawings").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
    engine.dispose()


def test_user_ids_are_never_reused(session):
    """A deleted user's token must not authenticate whoever gets the next id."""
    old = accounts.create_user(session, "first_user", "long enough", "n")
    token, _ = issue_token(old.id, old.token_version, SECRET, 60)
    old_id = old.id
    session.delete(old)
    session.commit()
    new = accounts.create_user(session, "second_user", "long enough", "n")
    assert new.id != old_id
    with pytest.raises(InvalidToken):
        accounts.user_for_token(session, token, SECRET)
