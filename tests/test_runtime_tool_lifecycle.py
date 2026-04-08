from pathlib import Path
from types import SimpleNamespace

from voice_ai_livekit_rebuild.policy import CallState
from voice_ai_livekit_rebuild.runtime import CallRuntime


class _ReporterStub:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def note_event(self, event_type: str, created_at: float | None = None, **payload: object) -> None:
        event = {"type": event_type, **payload}
        if created_at is not None:
            event["created_at"] = created_at
        self.events.append(event)


def _runtime() -> CallRuntime:
    runtime = CallRuntime.__new__(CallRuntime)
    runtime.settings = SimpleNamespace()
    runtime.garage = SimpleNamespace(
        garage_id="garage-1",
        public_name="Example Garage",
        transfer_numbers={},
        build_system_prompt=lambda guidance: guidance,
    )
    runtime.room_name = "call-test"
    runtime.session_id = "AJ_test"
    runtime.session_directory = Path(".")
    runtime.n8n = None
    runtime.state = CallState()
    runtime.started_at = 0.0
    runtime.active_model = "models/gemini-3.1-flash-live-preview"
    runtime.reporter = _ReporterStub()
    runtime.startup_prompt_sent = False
    return runtime


def test_stale_tool_completion_does_not_mutate_booking_state() -> None:
    runtime = _runtime()

    runtime.register_tool_call(
        function_name="book_appointment",
        function_call=SimpleNamespace(call_id="tool-book-1"),
        created_at=1.0,
    )
    runtime.note_tool_started(
        function_name="book_appointment",
        tool_call_id="tool-book-1",
        created_at=1.1,
        backend_request_id="breq-1",
        idempotency_key="book-1",
    )
    runtime.note_user_message("Ich habe noch eine andere Frage.", created_at=2.0)

    payload = runtime.complete_tool_call(
        function_name="book_appointment",
        tool_call_id="tool-book-1",
        payload={
            "success": True,
            "status": "requested",
            "booking_id": "BK-1",
            "spoken_guidance": "Termin aufgenommen.",
        },
        created_at=3.0,
        booking_key="book-1",
    )

    assert payload["status"] == "ignored_stale_result"
    assert runtime.state.successful_booking_ids == []
    assert runtime.state.cached_booking_results == {}
    assert runtime.state.conversation_state == "active"
    assert runtime.state.tool_lifecycle["tool-book-1"].status == "completed_stale"
    assert any(
        event["type"] == "state_transition" and event.get("reason") == "tool_canceled"
        for event in runtime.reporter.events
    )


def test_valid_booking_completion_updates_state_and_logs_transition() -> None:
    runtime = _runtime()

    runtime.register_tool_call(
        function_name="book_appointment",
        function_call=SimpleNamespace(call_id="tool-book-2"),
        created_at=1.0,
    )
    runtime.note_tool_started(
        function_name="book_appointment",
        tool_call_id="tool-book-2",
        created_at=1.1,
        backend_request_id="breq-2",
        idempotency_key="book-2",
    )

    payload = runtime.complete_tool_call(
        function_name="book_appointment",
        tool_call_id="tool-book-2",
        payload={
            "success": True,
            "status": "requested",
            "booking_id": "BK-2",
            "spoken_guidance": "Termin aufgenommen.",
        },
        created_at=2.0,
        booking_key="book-2",
    )

    assert payload["status"] == "requested"
    assert runtime.state.successful_booking_ids == ["BK-2"]
    assert runtime.state.cached_booking_results["book-2"]["booking_id"] == "BK-2"
    assert runtime.state.conversation_state == "booking_saved"
    assert runtime.state.expected_tool_call_id is None
    assert runtime.state.tool_lifecycle["tool-book-2"].status == "completed_valid"
    assert any(
        event["type"] == "state_transition" and event.get("to_state") == "booking_saved"
        for event in runtime.reporter.events
    )
