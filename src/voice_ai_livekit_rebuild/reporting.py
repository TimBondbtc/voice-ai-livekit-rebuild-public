from __future__ import annotations

import asyncio
import json
import shutil
import statistics
import time
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path
from typing import Any

import aiohttp

from .policy import CallState, looks_like_farewell, normalize_text
from .speech_phrases import INTERNAL_CONTROL_PROMPTS

BOOKING_CLAIM_MARKERS = ("aufgenommen", "vorgemerkt", "eingetragen", "gespeichert")


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "model_dump"):
        return _json_safe(value.model_dump())
    if is_dataclass(value):
        return {key: _json_safe(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


def build_evaluation_summary(
    *,
    messages: list[dict[str, Any]],
    tool_events: list[dict[str, Any]],
    state: CallState,
) -> dict[str, Any]:
    first_booking_success_at: float | None = None
    for event in tool_events:
        if (
            event.get("name") == "book_appointment"
            and event.get("payload", {}).get("success")
            and event.get("payload", {}).get("status") in {"requested", "confirmed"}
        ):
            first_booking_success_at = event.get("created_at")
            break

    premature_booking_claim = False
    swiss_style_turns = 0
    question_overflow_turns = 0

    for message in messages:
        if message.get("role") != "assistant":
            continue
        text = str(message.get("text") or "")
        normalized = normalize_text(text)
        if any(marker in normalized for marker in ("grueessech", "söll", "momänt", "nid", "dr ")):
            swiss_style_turns += 1
        if text.count("?") > 1:
            question_overflow_turns += 1
        if (
            (first_booking_success_at is None or message.get("created_at", 0) < first_booking_success_at)
            and any(marker in normalized for marker in BOOKING_CLAIM_MARKERS)
        ):
            premature_booking_claim = True

    return {
        "assistant_turns": sum(1 for message in messages if message.get("role") == "assistant"),
        "swiss_style_turns": swiss_style_turns,
        "question_overflow_turns": question_overflow_turns,
        "premature_booking_claim": premature_booking_claim,
        "ended_after_clear_negative": state.clear_negative_after_closing,
        "farewell_spoken": any(
            looks_like_farewell(str(message.get("text") or ""))
            for message in messages
            if message.get("role") == "assistant"
        ),
    }


def _numeric_latency_summary(values_ms: list[int]) -> dict[str, Any] | None:
    if not values_ms:
        return None

    ordered = sorted(values_ms)
    return {
        "count": len(ordered),
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
        "avg_ms": round(statistics.fmean(ordered), 1),
        "median_ms": round(statistics.median(ordered), 1),
    }


def _assistant_messages_with_start(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (
            message
            for message in messages
            if message.get("role") == "assistant"
            and isinstance(
                (message.get("metrics") or {}).get("started_speaking_at") or message.get("created_at"),
                (int, float),
            )
        ),
        key=lambda message: float(
            (message.get("metrics") or {}).get("started_speaking_at") or message.get("created_at") or 0
        ),
    )


def _absolute_deepgram_utterances(
    deepgram_payload: dict[str, Any] | None,
    assistant_messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not deepgram_payload or not deepgram_payload.get("success") or not assistant_messages:
        return []

    utterances = (
        deepgram_payload.get("response", {})
        .get("results", {})
        .get("utterances", [])
    )
    if not utterances:
        return []

    first_assistant_start = float(
        (assistant_messages[0].get("metrics") or {}).get("started_speaking_at")
        or assistant_messages[0].get("created_at")
        or 0
    )
    first_utterance_start = utterances[0].get("start")
    if not isinstance(first_utterance_start, (int, float)):
        return []

    recording_started_at = first_assistant_start - float(first_utterance_start)
    absolute: list[dict[str, Any]] = []
    for utterance in utterances:
        start = utterance.get("start")
        end = utterance.get("end")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            continue
        absolute.append(
            {
                "text": utterance.get("transcript", ""),
                "confidence": utterance.get("confidence"),
                "speaker": utterance.get("speaker"),
                "start": float(start),
                "end": float(end),
                "created_at": recording_started_at + float(start),
                "ended_at": recording_started_at + float(end),
            }
        )
    return absolute


def build_latency_summary(
    *,
    messages: list[dict[str, Any]],
    user_transcripts: list[dict[str, Any]],
    events: list[dict[str, Any]],
    deepgram_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    assistant_messages = _assistant_messages_with_start(messages)
    final_user_transcripts = sorted(
        (
            transcript
            for transcript in user_transcripts
            if transcript.get("is_final")
            and str(transcript.get("transcript") or "").strip()
            and isinstance(transcript.get("created_at"), (int, float))
        ),
        key=lambda transcript: float(transcript["created_at"]),
    )
    backend_completed_events = sorted(
        (
            event
            for event in events
            if event.get("type") == "backend_call_completed"
            and isinstance(event.get("created_at"), (int, float))
        ),
        key=lambda event: float(event["created_at"]),
    )
    deepgram_utterances = _absolute_deepgram_utterances(deepgram_payload, assistant_messages)

    user_to_agent_ms: list[int] = []
    tool_to_agent_ms: list[int] = []
    slow_turns: list[dict[str, Any]] = []

    previous_assistant_stop_at: float | None = None
    for assistant_message in assistant_messages:
        metrics = assistant_message.get("metrics") or {}
        speech_started_at = float(metrics.get("started_speaking_at") or assistant_message.get("created_at") or 0)
        preceding_user_from_deepgram = next(
            (
                utterance
                for utterance in reversed(deepgram_utterances)
                if float(utterance["ended_at"]) <= speech_started_at
                and (
                    previous_assistant_stop_at is None
                    or float(utterance["ended_at"]) >= previous_assistant_stop_at
                )
            ),
            None,
        )
        preceding_user = next(
            (
                transcript
                for transcript in reversed(final_user_transcripts)
                if float(transcript["created_at"]) <= speech_started_at
            ),
            None,
        )
        preceding_user_label = ""
        preceding_user_text = ""
        latest_tool = next(
            (
                event
                for event in reversed(backend_completed_events)
                if float(event["created_at"]) <= speech_started_at
                and (
                    (
                        preceding_user_from_deepgram is not None
                        and float(event["created_at"]) >= float(preceding_user_from_deepgram["ended_at"])
                    )
                    or (
                        preceding_user_from_deepgram is None
                        and (
                            preceding_user is None
                            or float(event["created_at"]) >= float(preceding_user["created_at"])
                        )
                    )
                )
            ),
            None,
        )

        user_gap_ms: int | None = None
        if preceding_user_from_deepgram is not None:
            user_gap_ms = max(
                0,
                round((speech_started_at - float(preceding_user_from_deepgram["ended_at"])) * 1000),
            )
            preceding_user_label = "deepgram"
            preceding_user_text = str(preceding_user_from_deepgram.get("text") or "")[:240]
        elif preceding_user is not None and previous_assistant_stop_at is not None:
            user_gap_ms = max(0, round((speech_started_at - float(preceding_user["created_at"])) * 1000))
            preceding_user_label = "gemini_final_transcript"
            preceding_user_text = str(preceding_user.get("transcript") or "")[:240]

        if user_gap_ms is not None:
            user_to_agent_ms.append(user_gap_ms)

        tool_gap_ms: int | None = None
        if latest_tool is not None:
            tool_gap_ms = max(0, round((speech_started_at - float(latest_tool["created_at"])) * 1000))
            tool_to_agent_ms.append(tool_gap_ms)

        if (user_gap_ms is not None and user_gap_ms >= 1500) or (
            tool_gap_ms is not None and tool_gap_ms >= 1500
        ):
            slow_turns.append(
                {
                    "assistant_text": str(assistant_message.get("text") or "")[:240],
                    "assistant_started_at": speech_started_at,
                    "user_gap_ms": user_gap_ms,
                    "tool_gap_ms": tool_gap_ms,
                    "preceding_user_source": preceding_user_label,
                    "preceding_user_text": preceding_user_text,
                    "tool_name": (latest_tool or {}).get("function_name"),
                }
            )

        stopped_at = metrics.get("stopped_speaking_at")
        if isinstance(stopped_at, (int, float)):
            previous_assistant_stop_at = float(stopped_at)

    return {
        "assistant_turn_count": len(assistant_messages),
        "user_to_agent_start_ms": _numeric_latency_summary(user_to_agent_ms),
        "tool_to_agent_start_ms": _numeric_latency_summary(tool_to_agent_ms),
        "slow_turns": slow_turns[:12],
    }


@dataclass(slots=True)
class DeepgramAnalyzer:
    api_key: str
    model: str
    language: str
    timeout_seconds: float

    async def transcribe_file(self, audio_path: Path) -> dict[str, Any] | None:
        if not self.api_key or not audio_path.exists():
            return None

        params = {
            "model": self.model,
            "language": self.language,
            "smart_format": "true",
            "punctuate": "true",
            "utterances": "true",
            "diarize": "true",
            "paragraphs": "true",
        }
        headers = {"Authorization": f"Token {self.api_key}", "Content-Type": "audio/ogg"}
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        async with aiohttp.ClientSession(timeout=timeout) as session, session.post(
            "https://api.deepgram.com/v1/listen",
            params=params,
            headers=headers,
            data=audio_path.read_bytes(),
        ) as response:
            if response.status >= 400:
                return {
                    "success": False,
                    "error": "deepgram_http_error",
                    "status_code": response.status,
                    "body": await response.text(),
                }
            return {"success": True, "response": await response.json()}


@dataclass(slots=True)
class CallReporter:
    report_path: Path
    analysis_path: Path
    recording_path: Path
    session_directory: Path
    state: CallState
    deepgram: DeepgramAnalyzer | None = None

    conversation_messages: list[dict[str, Any]] = field(default_factory=list)
    user_transcripts: list[dict[str, Any]] = field(default_factory=list)
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    usage_events: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    close_event: dict[str, Any] | None = None
    _closed: asyncio.Event = field(default_factory=asyncio.Event)

    def note_user_transcript(self, transcript: str, *, is_final: bool, created_at: float) -> None:
        self.user_transcripts.append(
            {"transcript": transcript, "is_final": is_final, "created_at": created_at}
        )

    def note_message(self, *, role: str, text: str, created_at: float, metrics: dict[str, Any]) -> None:
        if role == "user" and text.strip() in INTERNAL_CONTROL_PROMPTS:
            self.note_event(
                "internal_control_prompt_filtered",
                created_at=created_at,
                text=text,
            )
            return
        payload = {
            "role": role,
            "text": text,
            "created_at": created_at,
            "metrics": _json_safe(metrics),
        }
        self.conversation_messages.append(payload)

    def note_tool_event(
        self,
        *,
        name: str,
        payload: dict[str, Any],
        created_at: float,
        tool_call_id: str = "",
        item_id: str = "",
    ) -> None:
        self.tool_events.append(
            {
                "name": name,
                "payload": _json_safe(payload),
                "created_at": created_at,
                "tool_call_id": tool_call_id,
                "item_id": item_id,
            }
        )

    def note_usage(self, payload: dict[str, Any]) -> None:
        safe = _json_safe(payload)
        if self.usage_events and self.usage_events[-1] == safe:
            return
        self.usage_events.append(safe)

    def note_error(self, *, source: str, error: str, created_at: float) -> None:
        self.errors.append({"source": source, "error": error, "created_at": created_at})

    def note_event(self, event_type: str, created_at: float | None = None, **payload: Any) -> None:
        self.events.append(
            {
                "type": event_type,
                "created_at": created_at or time.time(),
                **_json_safe(payload),
            }
        )

    def note_close(self, *, reason: str, created_at: float) -> None:
        self.close_event = {"reason": reason, "created_at": created_at}
        self._closed.set()

    async def wait_until_closed(self) -> None:
        await self._closed.wait()

    async def finalize(self, metadata: dict[str, Any]) -> dict[str, Any]:
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.analysis_path.parent.mkdir(parents=True, exist_ok=True)
        self.recording_path.parent.mkdir(parents=True, exist_ok=True)

        recorded_audio = self.session_directory / "audio.ogg"
        deepgram_payload = await self.deepgram.transcribe_file(recorded_audio) if self.deepgram else None

        timeline = self._build_timeline(deepgram_payload)
        evaluation = build_evaluation_summary(
            messages=self.conversation_messages,
            tool_events=self.tool_events,
            state=self.state,
        )
        latency = build_latency_summary(
            messages=self.conversation_messages,
            user_transcripts=self.user_transcripts,
            events=self.events,
            deepgram_payload=deepgram_payload,
        )

        report = {
            "session_id": metadata.get("session_id"),
            "room_name": metadata.get("room_name"),
            "metadata": metadata,
            "close_event": self.close_event,
            "state": {
                "reply_language": self.state.reply_language,
                "active_intent": self.state.active_intent,
                "conversation_state": self.state.conversation_state,
                "caller_number": self.state.caller_number,
                "caller_identity": self.state.caller_identity,
                "caller_attributes": self.state.caller_attributes,
                "caller_number_available": self.state.caller_number_available,
                "awaiting_closing_reply": self.state.awaiting_closing_reply,
                "successful_booking_ids": self.state.successful_booking_ids,
                "clear_negative_after_closing": self.state.clear_negative_after_closing,
                "new_intent_after_closing": self.state.new_intent_after_closing,
                "end_call_requested": self.state.end_call_requested,
                "room_delete_requested": self.state.room_delete_requested,
                "room_delete_started": self.state.room_delete_started,
                "pending_tool_name": self.state.pending_tool_name,
                "expected_tool_call_id": self.state.expected_tool_call_id,
                "handoff_reason": self.state.handoff_reason,
                "last_user_message": self.state.last_user_message,
                "last_assistant_message": self.state.last_assistant_message,
                "last_farewell_at": self.state.last_farewell_at,
                "state_transitions": self.state.state_transitions,
                "tool_lifecycle": self.state.tool_lifecycle,
            },
            "deepgram": self._build_deepgram_summary(deepgram_payload),
            "messages": self.conversation_messages,
            "user_transcripts": self.user_transcripts,
            "tool_events": self.tool_events,
            "usage_events": self.usage_events,
            "errors": self.errors,
            "events": self.events,
            "evaluation": evaluation,
            "latency": latency,
            "timeline": timeline,
        }

        report = _json_safe(report)
        self.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        if recorded_audio.exists():
            shutil.copy2(recorded_audio, self.recording_path)

        if deepgram_payload is not None:
            self.analysis_path.write_text(
                json.dumps(deepgram_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        return report

    def _build_deepgram_summary(self, deepgram_payload: dict[str, Any] | None) -> dict[str, Any] | None:
        if not deepgram_payload:
            return None

        summary: dict[str, Any] = {
            "success": bool(deepgram_payload.get("success")),
        }
        if not deepgram_payload.get("success"):
            summary["error"] = deepgram_payload.get("error")
            summary["status_code"] = deepgram_payload.get("status_code")
            return summary

        response = deepgram_payload.get("response", {})
        results = response.get("results", {}) if isinstance(response, dict) else {}
        utterances = results.get("utterances", []) if isinstance(results, dict) else []
        summary["utterance_count"] = len(utterances)
        summary["utterances_preview"] = [
            {
                "speaker": utterance.get("speaker"),
                "start": utterance.get("start"),
                "end": utterance.get("end"),
                "text": utterance.get("transcript", ""),
                "confidence": utterance.get("confidence"),
            }
            for utterance in utterances[:12]
        ]
        return summary

    def _build_timeline(self, deepgram_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
        timeline: list[dict[str, Any]] = []
        for message in self.conversation_messages:
            timeline.append(
                {
                    "type": f"{message['role']}_message",
                    "created_at": message["created_at"],
                    "text": message["text"],
                }
            )
        for tool_event in self.tool_events:
            timeline.append(
                {
                    "type": "tool_event",
                    "created_at": tool_event["created_at"],
                    "name": tool_event["name"],
                    "tool_call_id": tool_event.get("tool_call_id", ""),
                    "item_id": tool_event.get("item_id", ""),
                    "payload": tool_event["payload"],
                }
                )
        for event in self.events:
            timeline.append(dict(event))
        if deepgram_payload and deepgram_payload.get("success"):
            utterances = (
                deepgram_payload.get("response", {})
                .get("results", {})
                .get("utterances", [])
            )
            for utterance in utterances:
                timeline.append(
                    {
                        "type": "deepgram_utterance",
                        "created_at": utterance.get("start", 0),
                        "speaker": utterance.get("speaker"),
                        "text": utterance.get("transcript", ""),
                        "start": utterance.get("start"),
                        "end": utterance.get("end"),
                        "confidence": utterance.get("confidence"),
                    }
                )
        return sorted(timeline, key=lambda item: item.get("created_at", 0))
