from dataclasses import dataclass

import pytest

from voice_ai_livekit_rebuild.policy import CallState
from voice_ai_livekit_rebuild.reporting import (
    CallReporter,
    build_evaluation_summary,
    build_latency_summary,
)
from voice_ai_livekit_rebuild.speech_phrases import (
    FINAL_GOODBYE_PROMPT_BERNESE,
    INITIAL_GREETING_PROMPT_BERNESE,
)


class _DeepgramStub:
    async def transcribe_file(self, audio_path):
        return {
            "success": True,
            "response": {
                "results": {
                    "utterances": [
                        {
                            "speaker": 1,
                            "start": 1.2,
                            "end": 2.4,
                            "transcript": "Grüessech",
                            "confidence": 0.98,
                        }
                    ]
                }
            },
        }


def test_reporting_flags_premature_booking_claim() -> None:
    state = CallState()
    summary = build_evaluation_summary(
        messages=[
            {
                "role": "assistant",
                "text": "Alles klar, i ha das vorgemerkt.",
                "created_at": 1.0,
            },
            {
                "role": "assistant",
                "text": "Benoetigen Sie sonst noch etwas?",
                "created_at": 2.0,
            },
        ],
        tool_events=[
            {
                "name": "book_appointment",
                "payload": {"success": True, "status": "requested"},
                "created_at": 3.0,
            }
        ],
        state=state,
    )
    assert summary["premature_booking_claim"] is True


def test_reporting_detects_farewell() -> None:
    state = CallState(clear_negative_after_closing=True)
    summary = build_evaluation_summary(
        messages=[
            {
                "role": "assistant",
                "text": "Alles klar, danke fuer Ihren Anruf. Auf Wiederhoeren.",
                "created_at": 1.0,
            }
        ],
        tool_events=[],
        state=state,
    )
    assert summary["farewell_spoken"] is True
    assert summary["ended_after_clear_negative"] is True


def test_reporter_event_is_added_to_timeline(tmp_path) -> None:
    state = CallState()
    reporter = CallReporter(
        report_path=tmp_path / "report.json",
        analysis_path=tmp_path / "analysis.json",
        recording_path=tmp_path / "audio.ogg",
        session_directory=tmp_path,
        state=state,
    )
    reporter.note_message(role="assistant", text="Grueessech", created_at=2.0, metrics={})
    reporter.note_event("backend_call_started", created_at=1.0, function_name="book_appointment")
    timeline = reporter._build_timeline(None)
    assert timeline[0]["type"] == "backend_call_started"
    assert timeline[1]["type"] == "assistant_message"


def test_latency_summary_uses_assistant_start_and_backend_completion() -> None:
    summary = build_latency_summary(
        messages=[
            {
                "role": "assistant",
                "text": "Grueessech",
                "created_at": 13.0,
                "metrics": {"started_speaking_at": 12.2, "stopped_speaking_at": 13.0},
            },
            {
                "role": "assistant",
                "text": "Alles klar.",
                "created_at": 17.2,
                "metrics": {"started_speaking_at": 17.2, "stopped_speaking_at": 18.0},
            }
        ],
        user_transcripts=[
            {"transcript": "Mazda 6", "is_final": True, "created_at": 10.0},
        ],
        events=[
            {"type": "backend_call_completed", "function_name": "check_availability", "created_at": 16.8},
        ],
        deepgram_payload={
            "success": True,
            "response": {
                "results": {
                    "utterances": [
                        {"start": 1.0, "end": 2.8, "transcript": "Grueessech", "confidence": 0.9},
                        {"start": 4.0, "end": 5.5, "transcript": "Mazda 6", "confidence": 0.98},
                    ]
                }
            },
        },
    )

    assert summary["assistant_turn_count"] == 2
    assert summary["user_to_agent_start_ms"]["avg_ms"] == 500.0
    assert summary["tool_to_agent_start_ms"]["avg_ms"] == 400.0
    assert summary["slow_turns"] == []


def test_reporter_filters_internal_startup_prompt(tmp_path) -> None:
    reporter = CallReporter(
        report_path=tmp_path / "report.json",
        analysis_path=tmp_path / "analysis.json",
        recording_path=tmp_path / "audio.ogg",
        session_directory=tmp_path,
        state=CallState(),
    )

    reporter.note_message(
        role="user",
        text=INITIAL_GREETING_PROMPT_BERNESE,
        created_at=1.0,
        metrics={},
    )

    assert reporter.conversation_messages == []
    assert reporter.events[0]["type"] == "internal_control_prompt_filtered"


def test_reporter_filters_internal_closing_prompt(tmp_path) -> None:
    reporter = CallReporter(
        report_path=tmp_path / "report.json",
        analysis_path=tmp_path / "analysis.json",
        recording_path=tmp_path / "audio.ogg",
        session_directory=tmp_path,
        state=CallState(),
    )

    reporter.note_message(
        role="user",
        text=FINAL_GOODBYE_PROMPT_BERNESE,
        created_at=2.0,
        metrics={},
    )

    assert reporter.conversation_messages == []
    assert reporter.events[0]["type"] == "internal_control_prompt_filtered"


@dataclass
class _UsageItem:
    input_tokens: int


@pytest.mark.asyncio
async def test_reporter_finalize_serializes_usage_models(tmp_path) -> None:
    state = CallState(
        caller_number="+41790000000",
        caller_identity="sip_+41790000000",
        active_intent="booking",
    )
    reporter = CallReporter(
        report_path=tmp_path / "report.json",
        analysis_path=tmp_path / "analysis.json",
        recording_path=tmp_path / "recording-copy.ogg",
        session_directory=tmp_path,
        state=state,
        deepgram=_DeepgramStub(),
    )
    (tmp_path / "audio.ogg").write_bytes(b"audio")
    reporter.note_usage(
        {
            "created_at": 1.0,
            "usage": {"model_usage": [_UsageItem(input_tokens=12)]},
        }
    )
    state.state_transitions.append(
        {
            "from_state": "active",
            "to_state": "booking_saved",
            "reason": "booking_saved",
            "created_at": 1.5,
        }
    )
    reporter.note_close(reason="user_initiated", created_at=2.0)

    report = await reporter.finalize(
        {"call_sid": "CA_test", "session_id": "AJ_test", "room_name": "call-test"}
    )

    assert report["usage_events"][0]["usage"]["model_usage"][0]["input_tokens"] == 12
    assert report["session_id"] == "AJ_test"
    assert report["room_name"] == "call-test"
    assert report["state"]["caller_number"] == "+41790000000"
    assert report["state"]["active_intent"] == "booking"
    assert report["state"]["state_transitions"][0]["to_state"] == "booking_saved"
    assert report["state"]["room_delete_started"] is False
    assert report["deepgram"]["utterance_count"] == 1
    assert report["latency"]["assistant_turn_count"] == 0
    assert report["timeline"][0]["type"] == "deepgram_utterance"
    assert report["timeline"][0]["confidence"] == 0.98
    assert reporter.report_path.exists()
