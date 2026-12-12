from decimal import Decimal

import pytest

from tests.helpers import book, event_state, future


def test_booking_decreases_seats_and_stores_full_record(client, user_headers, make_event):
    event = make_event(price="500.00", seats_available=10)
    r = book(client, user_headers, event["id"], 2)
    assert r.status_code == 201
    body = r.json()
    assert body["tickets"] == 2 and body["status"] == "confirmed"
    assert Decimal(body["total_price"]) == Decimal("1000.00")
    assert body["event_id"] == event["id"] and body["user_id"] and body["booked_at"]
    assert event_state(client, user_headers, event["id"])["seats_available"] == 8


def test_price_is_frozen_at_booking_time(client, admin_headers, user_headers, make_event):
    event = make_event(price="500.00")
    book(client, user_headers, event["id"], 2)
    client.put(f"/api/events/{event['id']}", json={"price": "900.00"}, headers=admin_headers)
    mine = client.get("/api/bookings/me", headers=user_headers).json()
    assert Decimal(mine[0]["total_price"]) == Decimal("1000.00")


@pytest.mark.parametrize("bad", [0, -1, 1.5, "2", None, True, [1]])
def test_invalid_ticket_counts_are_rejected_and_seats_unchanged(client, user_headers, make_event, bad):
    event = make_event(seats_available=10)
    r = client.post(f"/api/events/{event['id']}/book", json={"tickets": bad}, headers=user_headers)
    assert r.status_code == 422
    assert event_state(client, user_headers, event["id"])["seats_available"] == 10
    assert client.get("/api/bookings/me", headers=user_headers).json() == []


def test_missing_tickets_field_is_rejected(client, user_headers, make_event):
    event = make_event()
    assert client.post(f"/api/events/{event['id']}/book", json={}, headers=user_headers).status_code == 422


def test_cannot_book_more_than_available(client, user_headers, make_event):
    event = make_event(seats_available=3)
    r = book(client, user_headers, event["id"], 4)
    assert r.status_code == 409
    assert event_state(client, user_headers, event["id"])["seats_available"] == 3


def test_exact_capacity_then_sold_out(client, user_headers, other_headers, make_event):
    event = make_event(seats_available=3)
    assert book(client, user_headers, event["id"], 3).status_code == 201
    assert event_state(client, user_headers, event["id"])["seats_available"] == 0
    assert book(client, other_headers, event["id"], 1).status_code == 409


def test_cannot_book_past_event(client, user_headers, make_event):
    event = make_event(starts_at=future(-1))
    r = book(client, user_headers, event["id"], 1)
    assert r.status_code == 400 and "started" in r.json()["detail"]
    assert event_state(client, user_headers, event["id"])["seats_available"] == 10


def test_book_unknown_event_and_unauthenticated(client, user_headers, make_event):
    assert book(client, user_headers, 999, 1).status_code == 404
    event = make_event()
    assert client.post(f"/api/events/{event['id']}/book", json={"tickets": 1}).status_code == 401


def test_idempotency_key_prevents_double_booking(client, user_headers, make_event):
    event = make_event(seats_available=10)
    key = {"Idempotency-Key": "click-1"}
    first = book(client, user_headers, event["id"], 2, key)
    second = book(client, user_headers, event["id"], 2, key)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert event_state(client, user_headers, event["id"])["seats_available"] == 8
    assert len(client.get("/api/bookings/me", headers=user_headers).json()) == 1


def test_idempotency_key_reused_for_different_request_is_rejected(client, user_headers, make_event):
    event = make_event()
    key = {"Idempotency-Key": "same"}
    assert book(client, user_headers, event["id"], 1, key).status_code == 201
    assert book(client, user_headers, event["id"], 3, key).status_code == 409


def test_failure_mid_booking_rolls_everything_back(client, user_headers, make_event, monkeypatch):
    """The seat UPDATE has already been sent when the booking insert blows up; it must be undone."""
    event = make_event(seats_available=10)

    def explode(*args, **kwargs):
        raise RuntimeError("simulated crash after seats were decremented")

    monkeypatch.setattr("app.services.bookings._new_booking", explode)
    with pytest.raises(RuntimeError):
        book(client, user_headers, event["id"], 3)
    monkeypatch.undo()

    assert event_state(client, user_headers, event["id"])["seats_available"] == 10
    assert client.get("/api/bookings/me", headers=user_headers).json() == []


def test_my_bookings_lists_only_own_newest_first(client, user_headers, other_headers, make_event):
    first = make_event(code="E1")
    second = make_event(code="E2")
    book(client, user_headers, first["id"], 1)
    book(client, user_headers, second["id"], 2)
    book(client, other_headers, first["id"], 1)
    mine = client.get("/api/bookings/me", headers=user_headers).json()
    assert [b["event_id"] for b in mine] == [second["id"], first["id"]]
    assert all(b["can_cancel"] for b in mine)
    assert client.get("/api/bookings/me").status_code == 401