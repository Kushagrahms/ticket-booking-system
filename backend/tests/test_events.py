from decimal import Decimal

import pytest

from tests.helpers import book, event_payload, event_state, future


# ---------- role-based access ----------
def test_admin_can_create_event(client, admin_headers):
    r = client.post("/api/events", json=event_payload(), headers=admin_headers)
    assert r.status_code == 201
    body = r.json()
    assert body["code"] == "EVT-001" and body["seats_available"] == 10 and body["total_seats"] == 10


def test_normal_user_cannot_create_update_delete_or_add_seats(client, user_headers, make_event):
    event = make_event()
    eid = event["id"]
    assert client.post("/api/events", json=event_payload(code="X"), headers=user_headers).status_code == 403
    assert client.put(f"/api/events/{eid}", json={"name": "Hacked"}, headers=user_headers).status_code == 403
    assert client.delete(f"/api/events/{eid}", headers=user_headers).status_code == 403
    assert client.post(f"/api/events/{eid}/add-seats", json={"seats": 5}, headers=user_headers).status_code == 403


def test_anonymous_cannot_touch_events(client):
    assert client.post("/api/events", json=event_payload()).status_code == 401
    assert client.get("/api/events").status_code == 401


# ---------- unique code ----------
def test_duplicate_code_rejected_on_create_even_with_different_case(client, admin_headers, make_event):
    make_event(code="ABC-1")
    r = client.post("/api/events", json=event_payload(code="abc-1"), headers=admin_headers)
    assert r.status_code == 409 and "already exists" in r.json()["detail"]


def test_update_to_existing_code_rejected_but_keeping_own_code_is_fine(client, admin_headers, make_event):
    first = make_event(code="A-1")
    second = make_event(code="B-1")
    clash = client.put(f"/api/events/{second['id']}", json={"code": "A-1"}, headers=admin_headers)
    assert clash.status_code == 409
    same = client.put(f"/api/events/{first['id']}", json={"code": "A-1", "name": "Renamed"}, headers=admin_headers)
    assert same.status_code == 200 and same.json()["name"] == "Renamed"


# ---------- validation ----------
@pytest.mark.parametrize("override", [
    {"price": "-1"}, {"seats_available": -1}, {"seats_available": 1.5}, {"name": ""},
    {"starts_at": "2030-01-01T10:00:00"},  # no timezone
    {"image_url": "javascript:alert(1)"}, {"price": "abc"},
])
def test_create_event_validation(client, admin_headers, override):
    r = client.post("/api/events", json=event_payload(**override), headers=admin_headers)
    assert r.status_code == 422


# ---------- update / delete ----------
def test_update_changes_only_sent_fields(client, admin_headers, make_event):
    event = make_event()
    r = client.put(f"/api/events/{event['id']}", json={"venue": "New Venue"}, headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["venue"] == "New Venue" and r.json()["name"] == "Rock Night"


@pytest.mark.parametrize("body", [{}, {"name": None}, {"price": "-5"}])
def test_update_rejects_empty_null_or_invalid(client, admin_headers, make_event, body):
    event = make_event()
    assert client.put(f"/api/events/{event['id']}", json=body, headers=admin_headers).status_code == 422


def test_update_and_delete_unknown_event_return_404(client, admin_headers):
    assert client.put("/api/events/999", json={"name": "x"}, headers=admin_headers).status_code == 404
    assert client.delete("/api/events/999", headers=admin_headers).status_code == 404


def test_delete_event_without_bookings(client, admin_headers, make_event):
    event = make_event()
    assert client.delete(f"/api/events/{event['id']}", headers=admin_headers).status_code == 204
    assert client.get(f"/api/events/{event['id']}", headers=admin_headers).status_code == 404


def test_delete_event_with_bookings_is_blocked(client, admin_headers, user_headers, make_event):
    event = make_event()
    assert book(client, user_headers, event["id"], 1).status_code == 201
    assert client.delete(f"/api/events/{event['id']}", headers=admin_headers).status_code == 409


# ---------- add seats ----------
def test_admin_adds_seats(client, admin_headers, make_event):
    event = make_event(seats_available=10)
    r = client.post(f"/api/events/{event['id']}/add-seats", json={"seats": 50}, headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["seats_available"] == 60 and r.json()["total_seats"] == 60


@pytest.mark.parametrize("seats", [0, -5, 1.5, "10", None])
def test_add_seats_validation(client, admin_headers, make_event, seats):
    event = make_event()
    r = client.post(f"/api/events/{event['id']}/add-seats", json={"seats": seats}, headers=admin_headers)
    assert r.status_code == 422
    assert event_state(client, admin_headers, event["id"])["seats_available"] == 10


# ---------- listing & search ----------
def test_list_shows_only_upcoming_events_soonest_first(client, admin_headers, make_event):
    make_event(code="LATE", starts_at=future(20))
    make_event(code="SOON", starts_at=future(2))
    make_event(code="PAST", starts_at=future(-1))
    codes = [e["code"] for e in client.get("/api/events", headers=admin_headers).json()]
    assert codes == ["SOON", "LATE"]


@pytest.fixture
def catalogue(make_event):
    make_event(code="A", name="Rock Night", venue="City Arena", category="concert", price="500", starts_at=future(3))
    make_event(code="B", name="Tech Summit", venue="Convention Hall", category="conference", price="1500", starts_at=future(10))
    make_event(code="C", name="Drama Play", venue="Old Theatre", category="theatre", price="300", starts_at=future(20))


def _codes(response):
    assert response.status_code == 200, response.text
    return [e["code"] for e in response.json()]


def test_search_by_name_venue_category(client, admin_headers, catalogue):
    search = lambda **p: _codes(client.get("/api/events/search", params=p, headers=admin_headers))
    assert search(name="rock") == ["A"]
    assert search(venue="HALL") == ["B"]
    assert search(category="THEATRE") == ["C"]


def test_search_by_price_and_date_range(client, admin_headers, catalogue):
    search = lambda **p: _codes(client.get("/api/events/search", params=p, headers=admin_headers))
    assert search(min_price=400, max_price=1600) == ["A", "B"]
    assert search(date_from=future(5), date_to=future(15)) == ["B"]


def test_search_wildcards_are_literal(client, admin_headers, catalogue):
    r = client.get("/api/events/search", params={"name": "%"}, headers=admin_headers)
    assert r.status_code == 200 and r.json() == []


def test_search_invalid_ranges(client, admin_headers, catalogue):
    r1 = client.get("/api/events/search", params={"min_price": 10, "max_price": 5}, headers=admin_headers)
    r2 = client.get("/api/events/search", params={"date_from": future(10), "date_to": future(2)}, headers=admin_headers)
    assert r1.status_code == 400 and r2.status_code == 400


def test_get_event_price_is_exact_decimal(client, admin_headers, make_event):
    event = make_event(price="499.99")
    assert Decimal(client.get(f"/api/events/{event['id']}", headers=admin_headers).json()["price"]) == Decimal("499.99")