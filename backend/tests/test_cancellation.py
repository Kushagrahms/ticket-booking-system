from datetime import timedelta

from sqlalchemy import update

from app.clock import utcnow
from app.database import SessionLocal
from app.models import Event
from tests.helpers import book, event_state


def test_cancel_returns_tickets_and_marks_cancelled(client, user_headers, make_event):
    event = make_event(seats_available=10)
    booking = book(client, user_headers, event["id"], 4).json()
    r = client.post(f"/api/bookings/{booking['id']}/cancel", headers=user_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled" and r.json()["cancelled_at"] and r.json()["can_cancel"] is False
    assert event_state(client, user_headers, event["id"])["seats_available"] == 10


def test_cannot_cancel_twice_and_seats_not_restored_twice(client, user_headers, make_event):
    event = make_event(seats_available=10)
    booking = book(client, user_headers, event["id"], 4).json()
    assert client.post(f"/api/bookings/{booking['id']}/cancel", headers=user_headers).status_code == 200
    again = client.post(f"/api/bookings/{booking['id']}/cancel", headers=user_headers)
    assert again.status_code == 409
    assert event_state(client, user_headers, event["id"])["seats_available"] == 10


def test_cannot_cancel_someone_elses_booking(client, user_headers, other_headers, make_event):
    event = make_event(seats_available=10)
    booking = book(client, user_headers, event["id"], 2).json()
    r = client.post(f"/api/bookings/{booking['id']}/cancel", headers=other_headers)
    assert r.status_code == 403
    assert event_state(client, user_headers, event["id"])["seats_available"] == 8
    assert client.get("/api/bookings/me", headers=user_headers).json()[0]["status"] == "confirmed"


def test_cancel_unknown_booking_and_unauthenticated(client, user_headers):
    assert client.post("/api/bookings/999/cancel", headers=user_headers).status_code == 404
    assert client.post("/api/bookings/1/cancel").status_code == 401


def test_cannot_cancel_after_event_started(client, user_headers, make_event):
    event = make_event(seats_available=10)
    booking = book(client, user_headers, event["id"], 2).json()
    with SessionLocal() as db:  # move the event into the past, as if time had passed
        db.execute(update(Event).where(Event.id == event["id"]).values(starts_at=utcnow() - timedelta(minutes=1)))
        db.commit()
    r = client.post(f"/api/bookings/{booking['id']}/cancel", headers=user_headers)
    assert r.status_code == 400
    assert event_state(client, user_headers, event["id"])["seats_available"] == 8
    mine = client.get("/api/bookings/me", headers=user_headers).json()[0]
    assert mine["status"] == "confirmed" and mine["can_cancel"] is False