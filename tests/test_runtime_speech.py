import asyncio
from types import SimpleNamespace

from voice_ai_livekit_rebuild.agent import (
    SIP_CALL_STATUS_ACTIVE,
    _participant_call_status,
    _request_initial_greeting,
    _request_programmatic_reply,
    _use_native_realtime_input_for_initial_greeting,
    _wait_for_audio_output_subscription,
    _wait_for_sip_call_active,
)
from voice_ai_livekit_rebuild.policy import CallState
from voice_ai_livekit_rebuild.runtime import CallRuntime
from voice_ai_livekit_rebuild.speech_phrases import (
    FINAL_GOODBYE_PROMPT_BERNESE,
    INITIAL_GREETING_PROMPT_BERNESE,
)


class _Participant:
    def __init__(self, identity: str, attributes: dict[str, str] | None = None) -> None:
        self.identity = identity
        self.attributes = attributes or {}


class _RealtimeSessionStub:
    def __init__(self) -> None:
        self.generated: list[dict[str, object]] = []
        self.events: list[object] = []
        self._room_io = None
        self._pending_generation_fut = None
        self._current_generation = None

    async def generate_reply(self, **kwargs: object) -> None:
        self.generated.append(kwargs)

    def _send_client_event(self, event: object) -> None:
        self.events.append(event)


class _RoomIOStub:
    def __init__(self, subscribed, room=None) -> None:
        self.subscribed_fut = subscribed
        self.room = room


class _SessionWithRoomIO:
    def __init__(self, subscribed, room=None) -> None:
        self._room_io = _RoomIOStub(subscribed, room=room)


class _RoomStub:
    def __init__(self, participant: _Participant) -> None:
        self.remote_participants = {participant.identity: participant}
        self._handlers: dict[str, list[object]] = {}

    def on(self, name: str, handler: object) -> None:
        self._handlers.setdefault(name, []).append(handler)

    def off(self, name: str, handler: object) -> None:
        self._handlers.get(name, []).remove(handler)

    def emit_attributes_changed(self, participant: _Participant) -> None:
        for handler in list(self._handlers.get("participant_attributes_changed", [])):
            handler(["sip.callStatus"], participant)


def _runtime() -> CallRuntime:
    runtime = CallRuntime.__new__(CallRuntime)
    runtime.state = CallState()
    runtime.reporter = None
    runtime.startup_prompt_sent = False
    runtime.active_model = "models/gemini-3.1-flash-live-preview"
    runtime.settings = SimpleNamespace(google_search_enabled=False)
    runtime.garage = SimpleNamespace(build_system_prompt=lambda _: "system")
    return runtime


def test_initial_greeting_prompt_defaults_to_bernese_exact_greeting() -> None:
    runtime = _runtime()

    prompt = runtime.initial_greeting_prompt()

    assert prompt == INITIAL_GREETING_PROMPT_BERNESE
    assert "Berner Schweizerdeutsch" in prompt
    assert "Lisa von der Example Garage" in prompt


def test_closing_goodbye_prompt_defaults_to_bernese() -> None:
    runtime = _runtime()

    prompt = runtime.closing_goodbye_prompt()

    assert prompt == FINAL_GOODBYE_PROMPT_BERNESE
    assert "finale Verabschiedung" in prompt


def test_participant_call_status_reads_sip_attribute() -> None:
    participant = _Participant("sip_+41798535205", {"sip.callStatus": "active"})

    assert _participant_call_status(participant) == SIP_CALL_STATUS_ACTIVE


def test_use_native_realtime_input_for_initial_greeting_matches_gemini_31_live_preview() -> None:
    assert _use_native_realtime_input_for_initial_greeting("models/gemini-3.1-flash-live-preview") is True
    assert _use_native_realtime_input_for_initial_greeting("gemini-2.5-flash-native-audio-preview-12-2025") is False


async def test_wait_for_audio_output_subscription_returns_true_when_ready() -> None:
    fut = asyncio.get_running_loop().create_future()
    fut.set_result(None)

    ready = await _wait_for_audio_output_subscription(_SessionWithRoomIO(fut))

    assert ready is True


async def test_wait_for_audio_output_subscription_returns_false_without_roomio() -> None:
    class _SessionWithoutRoomIO:
        _room_io = None

    ready = await _wait_for_audio_output_subscription(_SessionWithoutRoomIO())

    assert ready is False


async def test_wait_for_sip_call_active_waits_for_attribute_change() -> None:
    participant = _Participant("sip_+41798535205", {"sip.callStatus": "ringing"})
    room = _RoomStub(participant)

    async def _activate() -> None:
        await asyncio.sleep(0)
        participant.attributes["sip.callStatus"] = "active"
        room.emit_attributes_changed(participant)

    activation_task = asyncio.create_task(_activate())
    ready = await _wait_for_sip_call_active(room, participant)
    await activation_task

    assert ready is True


async def test_request_initial_greeting_uses_native_realtime_input_for_gemini_31_live_preview() -> None:
    subscribed_fut = asyncio.get_running_loop().create_future()
    subscribed_fut.set_result(None)

    runtime = _runtime()
    runtime.state.attach_caller(
        identity="sip_+41798535205",
        phone_number="+41798535205",
        attributes={"sip.callStatus": "active"},
    )

    session = _RealtimeSessionStub()
    room = _RoomStub(_Participant("sip_+41798535205", {"sip.callStatus": "active"}))
    session._room_io = _RoomIOStub(subscribed_fut, room=room)
    session._activity = SimpleNamespace(realtime_llm_session=session)

    requested = await _request_initial_greeting(session, runtime)

    assert requested is True
    assert runtime.startup_prompt_sent is True
    assert session.generated == []
    assert len(session.events) == 1
    assert getattr(session.events[0], "text", "") == INITIAL_GREETING_PROMPT_BERNESE


async def test_request_programmatic_reply_retries_until_generation_slot_is_free() -> None:
    runtime = _runtime()
    session = _RealtimeSessionStub()
    session._activity = SimpleNamespace(realtime_llm_session=session)
    session._pending_generation_fut = asyncio.get_running_loop().create_future()

    async def _release_generation_slot() -> None:
        await asyncio.sleep(0.01)
        session._pending_generation_fut.set_result(None)

    release_task = asyncio.create_task(_release_generation_slot())
    requested = await _request_programmatic_reply(
        session,
        runtime,
        FINAL_GOODBYE_PROMPT_BERNESE,
        event_prefix="forced_closing_prompt",
        max_attempts=2,
        retry_delay_seconds=0.02,
    )
    await release_task

    assert requested is True
    assert len(session.events) == 1
    assert getattr(session.events[0], "text", "") == FINAL_GOODBYE_PROMPT_BERNESE


def test_bind_participant_infers_phone_number_from_sip_identity() -> None:
    runtime = _runtime()

    runtime.bind_participant(_Participant("sip_+41798535205"))

    assert runtime.state.caller_number == "+41798535205"
    assert runtime.state.caller_number_available is True
