"""Test setup: a REAL PostgreSQL test database (never mocks), cleaned between tests."""
import os

# These must be set BEFORE the app is imported, because settings are read at import time.
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-123456")
os.environ.setdefault("BCRYPT_ROUNDS", "4")  # minimum cost; keeps the suite fast
TEST_DB_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+psycopg2://ticket:ticket@localhost:5432/ticketdb_test"
)
os.environ["DATABASE_URL"] = TEST_DB_URL

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from tests.helpers import PASSWORD, event_payload  # noqa: E402


def _ensure_test_database() -> None:
    """Create the test database on first run so no manual SQL is needed."""
    url = make_url(TEST_DB_URL)
    admin_engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin_engine.dispose()


_ensure_test_database()

from app.database import Base, SessionLocal, engine  # noqa: E402
from app import models  # noqa: E402,F401
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables():
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE bookings, seat_holds, events, users RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    from app.main import app  # imported lazily; TestClient without `with` skips the startup hook
    return TestClient(app)


def _make_user(email: str, role: str) -> None:
    with SessionLocal() as db:
        db.add(User(name=email.split("@")[0], email=email, password_hash=hash_password(PASSWORD), role=role))
        db.commit()


def _login(client, email: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin_headers(client):
    _make_user("admin@test.io", "admin")
    return _login(client, "admin@test.io")


@pytest.fixture
def user_headers(client):
    _make_user("user@test.io", "user")
    return _login(client, "user@test.io")


@pytest.fixture
def other_headers(client):
    _make_user("other@test.io", "user")
    return _login(client, "other@test.io")


@pytest.fixture
def make_event(client, admin_headers):
    def _make(**overrides):
        r = client.post("/api/events", json=event_payload(**overrides), headers=admin_headers)
        assert r.status_code == 201, r.text
        return r.json()
    return _make