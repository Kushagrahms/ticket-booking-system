from datetime import timedelta

import pytest
from sqlalchemy import update

from app.clock import utcnow
from app.config import settings
from app.database import SessionLocal
from app.models import SeatHold
from tests.helpers import book, event_state, future


def hold(client, headers, event_id, quantity):
    return client.post(f"/api/events/{event_id}/hold", json={"quantity": quantity}, headers=headers)


def expire_all_holds():
    with SessionLocal() as db:
        db.execute(update(SeatHold).values(expires_at=utcnow() - timedelta(seconds=1)))
        db.commit()


def test_hold_protects_tickets_from_other_buyers(client, user_headers, other_headers, make_event):
    event = make_event(seats_available=5)
    assert hold(client, user_headers, event["id"], 4).status_code == 201
    state = event_state(client, other_headers, event["id"])
    assert (state["seats_available"], state["seats_on_hold"], state["seats_bookable"]) == (5, 4, 1)
    assert book(client, other_headers, event["id"], 2).status_code == 409
    assert book(client, other_headers, event["id"], 1).status_code == 201
    state = event_state(client, other_headers, event["id"])
    assert (state["seats_available"], state["seats_bookable"]) == (4, 0)


def test_holder_can_complete_booking_and_hold_is_consumed(client, user_headers, make_event):
    event = make_event(seats_available=5)
    hold(client, user_headers, event["id"], 4)
    assert book(client, user_headers, event["id"], 4).status_code == 201
    state = event_state(client, user_headers, event["id"])
    assert (state["seats_available"], state["seats_on_hold"]) == (1, 0)


def test_expired_hold_frees_tickets_for_everyone(client, user_headers, other_headers, make_event):
    event = make_event(seats_available=5)
    hold(client, user_headers, event["id"], 4)
    expire_all_holds()
    assert event_state(client, other_headers, event["id"])["seats_on_hold"] == 0
    assert book(client, other_headers, event["id"], 5).status_code == 201


def test_hold_cannot_exceed_free_seats(client, user_headers, other_headers, make_event):
    event = make_event(seats_available=5)
    hold(client, user_headers, event["id"], 4)
    assert hold(client, other_headers, event["id"], 2).status_code == 409


def test_new_hold_replaces_previous_one(client, user_headers, make_event):
    event = make_event(seats_available=5)
    hold(client, user_headers, event["id"], 2)
    hold(client, user_headers, event["id"], 3)
    assert event_state(client, user_headers, event["id"])["seats_on_hold"] == 3


def test_release_hold_frees_tickets(client, user_headers, other_headers, make_event):
    event = make_event(seats_available=5)
    hold(client, user_headers, event["id"], 5)
    assert client.delete(f"/api/events/{event['id']}/hold", headers=user_headers).status_code == 204
    assert client.delete(f"/api/events/{event['id']}/hold", headers=user_headers).status_code == 204  # idempotent
    assert book(client, other_headers, event["id"], 5).status_code == 201


def test_hold_response_has_countdown(client, user_headers, make_event):
    event = make_event()
    body = hold(client, user_headers, event["id"], 1).json()
    assert 0 < body["expires_in_seconds"] <= settings.hold_seconds


@pytest.mark.parametrize("quantity", [0, -1, 1.5, "2", None])
def test_invalid_hold_quantity(client, user_headers, make_event, quantity):
    event = make_event()
    assert hold(client, user_headers, event["id"], quantity).status_code == 422


def test_cannot_hold_past_event(client, user_headers, make_event):
    event = make_event(starts_at=future(-1))
    assert hold(client, user_headers, event["id"], 1).status_code == 400