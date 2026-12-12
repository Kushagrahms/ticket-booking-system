from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.config import settings
from app.database import SessionLocal
from app.models import User
from app.services.auth import ensure_admin
from tests.helpers import PASSWORD


def test_register_creates_user_without_exposing_password(client):
    r = client.post("/api/auth/register", json={"name": "Asha", "email": "asha@test.io", "password": PASSWORD})
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "asha@test.io" and body["role"] == "user"
    assert "password" not in body and "password_hash" not in body


def test_register_cannot_self_assign_admin(client):
    r = client.post("/api/auth/register",
                    json={"name": "Eve", "email": "eve@test.io", "password": PASSWORD, "role": "admin"})
    assert r.status_code == 201 and r.json()["role"] == "user"


def test_register_duplicate_email_is_rejected_case_insensitively(client):
    payload = {"name": "A", "email": "dup@test.io", "password": PASSWORD}
    assert client.post("/api/auth/register", json=payload).status_code == 201
    r = client.post("/api/auth/register", json={**payload, "email": "DUP@test.io"})
    assert r.status_code == 409


@pytest.mark.parametrize("payload", [
    {"name": "A", "email": "a@test.io", "password": "short"},
    {"name": "A", "email": "not-an-email", "password": PASSWORD},
    {"name": "", "email": "a@test.io", "password": PASSWORD},
    {"email": "a@test.io", "password": PASSWORD},
    {"name": "A", "email": "a@test.io", "password": "x" * 80},
])
def test_register_validation(client, payload):
    assert client.post("/api/auth/register", json=payload).status_code == 422


def test_login_returns_token_and_user(client):
    client.post("/api/auth/register", json={"name": "A", "email": "a@test.io", "password": PASSWORD})
    r = client.post("/api/auth/login", json={"email": "A@test.io", "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer" and r.json()["access_token"]


def test_login_failures_do_not_reveal_which_part_was_wrong(client):
    client.post("/api/auth/register", json={"name": "A", "email": "a@test.io", "password": PASSWORD})
    wrong_pw = client.post("/api/auth/login", json={"email": "a@test.io", "password": "WrongPass1"})
    unknown = client.post("/api/auth/login", json={"email": "who@test.io", "password": PASSWORD})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()


def test_protected_route_requires_token(client):
    assert client.get("/api/events").status_code == 401


def test_garbage_token_is_rejected(client):
    assert client.get("/api/events", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


def test_expired_token_is_rejected(client):
    token = jwt.encode(
        {"sub": "1", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    assert client.get("/api/events", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_of_deleted_user_is_rejected(client, user_headers):
    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
    assert client.get("/api/events", headers=user_headers).status_code == 401


def test_me_returns_current_user(client, user_headers):
    r = client.get("/api/auth/me", headers=user_headers)
    assert r.status_code == 200 and r.json()["email"] == "user@test.io"


def test_ensure_admin_creates_admin_once(client, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "Boss@Test.io")
    monkeypatch.setattr(settings, "admin_password", PASSWORD)
    with SessionLocal() as db:
        ensure_admin(db)
        ensure_admin(db)  # second call must not create a duplicate
        assert db.query(User).filter(User.role == "admin").count() == 1
    r = client.post("/api/auth/login", json={"email": "boss@test.io", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"