from datetime import datetime, timedelta, timezone

PASSWORD = "Passw0rd!"


def future(days: float = 7) -> str:
    """ISO timestamp `days` from now (negative = in the past)."""
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def event_payload(**overrides) -> dict:
    payload = {
        "code": "EVT-001", "name": "Rock Night", "venue": "City Arena", "category": "concert",
        "description": "Live band", "image_url": None, "starts_at": future(7),
        "price": "500.00", "seats_available": 10,
    }
    payload.update(overrides)
    return payload


def book(client, headers, event_id, tickets, extra_headers=None):
    return client.post(
        f"/api/events/{event_id}/book", json={"tickets": tickets}, headers={**headers, **(extra_headers or {})}
    )


def event_state(client, headers, event_id) -> dict:
    return client.get(f"/api/events/{event_id}", headers=headers).json()