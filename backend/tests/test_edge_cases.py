"""Edge cases found by reading the coverage report: deployment URLs, startup, bad hashes, races."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal, _normalise_url
from app.errors import BadRequestError, ConflictError
from app.models import Event, User
from app.schemas import EventCreate, RegisterIn
from app.security import hash_password, verify_password
from app.services import events as events_service
from app.services.auth import ensure_admin, register_user
from app.services.bookings import book_tickets
from tests.helpers import PASSWORD, event_payload, event_state


# ---------- deployment & startup ----------
@pytest.mark.parametrize("given, expected", [
    ("postgres://u:p@host:5432/db", "postgresql+psycopg2://u:p@host:5432/db"),
    ("postgresql://u:p@host/db", "postgresql+psycopg2://u:p@host/db"),
    ("postgresql+psycopg2://u:p@host/db", "postgresql+psycopg2://u:p@host/db"),
])
def test_database_url_is_normalised_for_hosting_providers(given, expected):
    assert _normalise_url(given) == expected


def test_health_endpoint_checks_database(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_startup_seeds_admin_from_settings(monkeypatch):
    from app.main import app
    monkeypatch.setattr(settings, "admin_email", "boot@test.io")
    monkeypatch.setattr(settings, "admin_password", PASSWORD)
    with TestClient(app) as started:  # `with` runs the startup hook, plain TestClient does not
        r = started.post("/api/auth/login", json={"email": "boot@test.io", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"


def test_ensure_admin_does_nothing_when_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", None)
    monkeypatch.setattr(settings, "admin_password", None)
    with SessionLocal() as db:
        ensure_admin(db)
        assert db.query(User).count() == 0


# ---------- security & validation safety nets ----------
def test_malformed_password_hash_never_validates():
    assert verify_password(PASSWORD, "not-a-bcrypt-hash") is False
    assert verify_password(PASSWORD, hash_password(PASSWORD)) is True


@pytest.mark.parametrize("bad", [0, -3])
def test_service_rejects_non_positive_tickets_even_if_api_validation_is_bypassed(
    client, user_headers, make_event, bad
):
    event = make_event(seats_available=10)
    with SessionLocal() as db:
        user = db.query(User).filter_by(email="user@test.io").one()
        with pytest.raises(BadRequestError):
            book_tickets(db, user, event["id"], bad)
    assert event_state(client, user_headers, event["id"])["seats_available"] == 10


def test_search_treats_timezone_less_dates_as_utc(client, admin_headers, make_event):
    make_event(code="N1", starts_at="2099-06-01T12:00:00+00:00")
    r = client.get(
        "/api/events/search",
        params={"date_from": "2099-06-01T00:00:00", "date_to": "2099-06-01T23:59:59"},
        headers=admin_headers,
    )
    assert r.status_code == 200 and [e["code"] for e in r.json()] == ["N1"]


# ---------- races between two simultaneous writers ----------
@pytest.fixture
def two_writers_meet_before_insert(monkeypatch):
    """Make two threads finish their 'does it already exist?' check BEFORE either one inserts."""
    barrier = threading.Barrier(2, timeout=15)
    real_add = Session.add

    def add_after_meeting(self, instance, *args, **kwargs):
        barrier.wait()
        return real_add(self, instance, *args, **kwargs)

    monkeypatch.setattr(Session, "add", add_after_meeting)


def _run_two(worker, items):
    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(worker, items))


def test_simultaneous_registration_with_same_email_creates_one_account(two_writers_meet_before_insert):
    def attempt(_):
        with SessionLocal() as db:
            try:
                register_user(db, RegisterIn(name="Race", email="race@test.io", password=PASSWORD))
                return "ok"
            except ConflictError:
                return "conflict"

    assert _run_two(attempt, range(2)) == ["conflict", "ok"]
    with SessionLocal() as db:
        assert db.query(User).count() == 1


def test_simultaneous_creation_with_same_event_code_creates_one_event(two_writers_meet_before_insert):
    def attempt(_):
        with SessionLocal() as db:
            try:
                events_service.create_event(db, EventCreate(**event_payload(code="RACE-CODE")))
                return "ok"
            except ConflictError:
                return "conflict"

    assert _run_two(attempt, range(2)) == ["conflict", "ok"]
    with SessionLocal() as db:
        assert db.query(Event).count() == 1


def test_simultaneous_update_to_same_code_lets_only_one_win(make_event, monkeypatch):
    first, second = make_event(code="U1"), make_event(code="U2")
    barrier = threading.Barrier(2, timeout=15)
    real_lock = events_service.lock_event

    def lock_then_meet(db, event_id):
        event = real_lock(db, event_id)  # different rows, so neither thread blocks the other
        barrier.wait()                   # both have passed the lock before either checks the code
        return event

    monkeypatch.setattr(events_service, "lock_event", lock_then_meet)

    def attempt(event_id):
        with SessionLocal() as db:
            try:
                events_service.update_event(db, event_id, {"code": "SAME"})
                return "ok"
            except ConflictError:
                return "conflict"

    assert _run_two(attempt, [first["id"], second["id"]]) == ["conflict", "ok"]