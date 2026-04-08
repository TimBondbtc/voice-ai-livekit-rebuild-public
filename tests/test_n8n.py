import pytest

from voice_ai_livekit_rebuild.n8n import N8NClient, build_booking_idempotency_key


@pytest.mark.asyncio
async def test_fallback_booking_response_matches_requested_mode() -> None:
    client = N8NClient(base_url="http://unused", timeout_seconds=1.0, enabled=False)
    payload = await client.call(
        "book_appointment",
        args={
            "client_name": "Max Muster",
            "phone_number": "+41331234567",
            "datetime": "2026-04-05T09:00:00+02:00",
            "service_type": "wartung",
            "vehicle_info": "Ford Focus",
            "notes": "morgens",
        },
        metadata={"garage_id": "example-garage", "garage_name": "Example Garage AG"},
    )
    assert payload["success"] is True
    assert payload["status"] == "requested"
    assert payload["booking_mode"] == "manual_requested_only"


@pytest.mark.asyncio
async def test_fallback_transfer_uses_department_number() -> None:
    client = N8NClient(base_url="http://unused", timeout_seconds=1.0, enabled=False)
    payload = await client.call(
        "transfer_to_human",
        args={"reason": "Werkstatt bitte", "department": "werkstatt"},
        metadata={"transfer_numbers": {"werkstatt": "+41000000001"}},
    )
    assert payload["success"] is True
    assert payload["target_number"] == "+41000000001"


def test_booking_idempotency_key_is_stable_for_equivalent_payloads() -> None:
    left = build_booking_idempotency_key(
        {
            "client_name": " Max Muster ",
            "phone_number": "+41 33 123 45 67",
            "datetime": "2026-04-05T09:00:00+02:00",
            "service_type": "Wartung",
            "vehicle_info": "Ford Focus",
        },
        {"garage_id": "example-garage"},
    )
    right = build_booking_idempotency_key(
        {
            "client_name": "max muster",
            "phone_number": "+41 33 123 45 67",
            "datetime": "2026-04-05T09:00:00+02:00",
            "service_type": "wartung",
            "vehicle_info": "ford focus",
        },
        {"garage_id": "example-garage"},
    )
    assert left == right
