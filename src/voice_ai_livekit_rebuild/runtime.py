from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from google.genai import types
from livekit import api, rtc
from livekit.plugins import google
from livekit.protocol.sip import TransferSIPParticipantRequest

from .config import AppSettings
from .garage import GarageConfig
from .n8n import N8NClient, build_booking_idempotency_key
from .policy import CALLER_NUMBER_PROMPT, CallState, normalize_phone
from .reporting import CallReporter, DeepgramAnalyzer
from .speech_phrases import (
    DEFAULT_GOODBYE_BERNESE,
    DEFAULT_GOODBYE_HIGH_GERMAN,
    FINAL_GOODBYE_PROMPT_BERNESE,
    FINAL_GOODBYE_PROMPT_HIGH_GERMAN,
    INITIAL_GREETING_PROMPT_BERNESE,
    INITIAL_GREETING_PROMPT_HIGH_GERMAN,
)

STALE_TOOL_GUIDANCE = (
    "Der vorherige Tool-Lauf wurde durch einen neuen Nutzerschritt ueberholt. "
    "Beziehe dich nicht auf das alte Ergebnis und frage nach dem aktuellen Anliegen weiter."
)

PHONE_ATTRIBUTE_KEYS = (
    "sip.phoneNumber",
    "sip.phone_number",
    "phone_number",
    "twilio.phone_number",
)
CALL_ID_ATTRIBUTE_KEYS = (
    "sip.callID",
    "sip.call_id",
    "sip.callSid",
    "twilio.callSid",
)


def extract_first_attribute(attributes: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = str(attributes.get(key) or "").strip()
        if value:
            return value
    return None


def infer_phone_number(identity: str | None, attributes: dict[str, str]) -> str | None:
    from_attributes = extract_first_attribute(attributes, PHONE_ATTRIBUTE_KEYS)
    if from_attributes:
        return from_attributes
    candidate = str(identity or "").strip()
    if candidate.startswith("sip_"):
        normalized = normalize_phone(candidate.removeprefix("sip_"))
        if normalized and normalized != "current":
            return normalized
    return None


def _parse_start_sensitivity(value: str) -> types.StartSensitivity:
    normalized = value.strip().lower()
    if normalized == "low":
        return types.StartSensitivity.START_SENSITIVITY_LOW
    return types.StartSensitivity.START_SENSITIVITY_HIGH


def _parse_end_sensitivity(value: str) -> types.EndSensitivity:
    normalized = value.strip().lower()
    if normalized == "high":
        return types.EndSensitivity.END_SENSITIVITY_HIGH
    return types.EndSensitivity.END_SENSITIVITY_LOW


def _normalize_tool_response(function_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    if function_name == "end_call":
        if "success" not in normalized:
            normalized["success"] = bool(normalized.get("logged"))
        normalized.setdefault("status", "completed" if normalized["success"] else "failed")
        return normalized

    if "success" not in normalized:
        normalized["success"] = False

    if function_name == "book_appointment":
        normalized.setdefault("status", "confirmed" if normalized.get("success") else "failed")
    elif function_name == "check_availability":
        normalized.setdefault("status", "ok" if normalized.get("success") else "failed")
    elif function_name == "transfer_to_human":
        normalized.setdefault("status", "confirmed" if normalized.get("success") else "failed")
    else:
        normalized.setdefault("status", "ok" if normalized.get("success") else "failed")

    normalized.setdefault("missing_fields", [])
    return normalized


def _build_stale_tool_response(function_name: str, *, reason: str | None) -> dict[str, Any]:
    return _normalize_tool_response(
        function_name,
        {
            "success": False,
            "status": "ignored_stale_result",
            "error": "tool_result_ignored_after_interruption",
            "stale_reason": reason or "",
            "spoken_guidance": STALE_TOOL_GUIDANCE,
            "missing_fields": [],
        },
    )


@dataclass(slots=True)
class CallRuntime:
    settings: AppSettings
    garage: GarageConfig
    room_name: str
    session_id: str
    session_directory: Path
    n8n: N8NClient
    state: CallState = field(default_factory=CallState)
    started_at: float = field(default_factory=time.time)
    active_model: str = ""
    reporter: CallReporter | None = None
    startup_prompt_sent: bool = False

    @classmethod
    def create(
        cls,
        *,
        settings: AppSettings,
        garage: GarageConfig,
        room_name: str,
        session_id: str,
        session_directory: Path,
    ) -> CallRuntime:
        settings.ensure_artifact_dirs()
        n8n_client = N8NClient(
            base_url=settings.n8n_base_url,
            timeout_seconds=settings.n8n_timeout_seconds,
            timeout_by_function={
                "check_availability": settings.n8n_timeout_check_availability_seconds,
                "book_appointment": settings.n8n_timeout_book_appointment_seconds,
                "transfer_to_human": settings.n8n_timeout_transfer_to_human_seconds,
                "end_call": settings.n8n_timeout_end_call_seconds,
            },
            retry_attempts_default=settings.n8n_retry_attempts_default,
            retry_attempts_by_function={
                "check_availability": settings.n8n_retry_attempts_check_availability,
                "book_appointment": settings.n8n_retry_attempts_book_appointment,
                "transfer_to_human": settings.n8n_retry_attempts_transfer_to_human,
                "end_call": settings.n8n_retry_attempts_end_call,
            },
            retry_backoff_seconds=settings.n8n_retry_backoff_seconds,
            enabled=settings.n8n_enabled,
        )
        return cls(
            settings=settings,
            garage=garage,
            room_name=room_name,
            session_id=session_id,
            session_directory=session_directory,
            n8n=n8n_client,
        )

    def build_realtime_model(self) -> google.realtime.RealtimeModel:
        self.active_model = self.settings.gemini_model
        return google.realtime.RealtimeModel(
            model=self.settings.gemini_model,
            api_key=self.settings.google_api_key,
            api_version=self.settings.gemini_api_version,
            voice=self.settings.gemini_voice,
            temperature=self.settings.gemini_temperature,
            instructions=self.render_instructions(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    silence_duration_ms=self.settings.gemini_silence_duration_ms,
                    start_of_speech_sensitivity=_parse_start_sensitivity(
                        self.settings.gemini_start_sensitivity
                    ),
                    end_of_speech_sensitivity=_parse_end_sensitivity(
                        self.settings.gemini_end_sensitivity
                    ),
                )
            ),
            thinking_config=types.ThinkingConfig(
                thinking_level="minimal",
                include_thoughts=False,
            ),
        )

    def build_provider_tools(self) -> list[Any]:
        if not self.settings.google_search_enabled:
            return []
        return [google.tools.GoogleSearch()]

    def tool_call_id(self, function_call: Any | None, *, fallback_name: str) -> str:
        for attr in ("call_id", "id"):
            value = str(getattr(function_call, attr, "") or "").strip()
            if value:
                return value
        return f"{fallback_name}-{uuid.uuid4().hex[:12]}"

    def _emit_state_transitions(self, start_index: int) -> None:
        if self.reporter is None:
            return
        for transition in self.state.state_transitions[start_index:]:
            self.reporter.note_event("state_transition", **transition)

    def _note_tool_lifecycle_event(
        self,
        *,
        tool_call_id: str,
        function_name: str,
        lifecycle_status: str,
        created_at: float | None = None,
        **payload: Any,
    ) -> None:
        if self.reporter is None:
            return
        self.reporter.note_event(
            "tool_lifecycle",
            created_at=created_at or time.time(),
            tool_call_id=tool_call_id,
            function_name=function_name,
            lifecycle_status=lifecycle_status,
            **payload,
        )

    def register_tool_call(
        self,
        *,
        function_name: str,
        function_call: Any | None,
        created_at: float | None = None,
    ) -> str:
        tool_call_id = self.tool_call_id(function_call, fallback_name=function_name)
        transition_index = len(self.state.state_transitions)
        self.state.note_tool_proposed(tool_call_id, function_name, created_at=created_at)
        self._emit_state_transitions(transition_index)
        self._note_tool_lifecycle_event(
            tool_call_id=tool_call_id,
            function_name=function_name,
            lifecycle_status="proposed",
            created_at=created_at,
        )
        return tool_call_id

    def cancel_pending_tool(self, *, reason: str, created_at: float | None = None) -> None:
        transition_index = len(self.state.state_transitions)
        entry = self.state.cancel_expected_tool(reason=reason, created_at=created_at)
        if entry is None:
            return
        self._emit_state_transitions(transition_index)
        self._note_tool_lifecycle_event(
            tool_call_id=entry.tool_call_id,
            function_name=entry.name,
            lifecycle_status="canceled",
            created_at=created_at,
            cancel_reason=reason,
        )

    def note_user_message(self, text: str, *, created_at: float | None = None) -> None:
        if not text.strip():
            return
        self.cancel_pending_tool(reason="new_user_turn", created_at=created_at)
        transition_index = len(self.state.state_transitions)
        self.state.note_user_message(text, created_at=created_at)
        self._emit_state_transitions(transition_index)

    def note_assistant_message(self, text: str, *, created_at: float | None = None) -> None:
        if not text.strip():
            return
        transition_index = len(self.state.state_transitions)
        self.state.note_assistant_message(text, created_at=created_at)
        self._emit_state_transitions(transition_index)

    def note_tool_started(
        self,
        *,
        function_name: str,
        tool_call_id: str,
        created_at: float | None = None,
        backend_request_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        self.state.note_tool_started(
            tool_call_id,
            function_name,
            created_at=created_at,
            backend_request_id=backend_request_id,
            idempotency_key=idempotency_key,
        )
        self._note_tool_lifecycle_event(
            tool_call_id=tool_call_id,
            function_name=function_name,
            lifecycle_status="started",
            created_at=created_at,
            backend_request_id=backend_request_id or "",
            idempotency_key=idempotency_key or "",
        )

    def complete_tool_call(
        self,
        *,
        function_name: str,
        tool_call_id: str,
        payload: dict[str, Any],
        created_at: float | None = None,
        booking_key: str | None = None,
    ) -> dict[str, Any]:
        normalized = _normalize_tool_response(function_name, payload)
        transition_index = len(self.state.state_transitions)
        outcome = self.state.note_tool_result(
            function_name,
            normalized,
            tool_call_id=tool_call_id,
            booking_key=booking_key,
            created_at=created_at,
        )
        self._emit_state_transitions(transition_index)
        entry = outcome["entry"]
        self._note_tool_lifecycle_event(
            tool_call_id=tool_call_id,
            function_name=function_name,
            lifecycle_status=outcome["status"],
            created_at=created_at,
            stale_reason=outcome["stale_reason"] or "",
            applied=outcome["applied"],
            backend_request_id=entry.backend_request_id or "",
            idempotency_key=entry.idempotency_key or "",
        )
        if outcome["status"] == "completed_stale":
            return _build_stale_tool_response(function_name, reason=outcome["stale_reason"])
        return normalized

    def request_end_call(self, *, created_at: float | None = None, reason: str) -> None:
        transition_index = len(self.state.state_transitions)
        self.state.request_end_call(created_at=created_at, reason=reason)
        self._emit_state_transitions(transition_index)

    def request_room_delete(self, *, created_at: float | None = None, reason: str) -> None:
        self.state.room_delete_requested = True
        if self.reporter is not None:
            self.reporter.note_event(
                "room_delete_requested",
                created_at=created_at,
                reason=reason,
            )

    def mark_room_delete_started(self, *, created_at: float | None = None, reason: str) -> None:
        self.state.room_delete_started = True
        if self.reporter is not None:
            self.reporter.note_event(
                "room_delete_state_started",
                created_at=created_at,
                reason=reason,
            )

    def render_instructions(self) -> str:
        return self.garage.build_system_prompt(self.state.render_runtime_guidance())

    def initial_greeting_prompt(self) -> str:
        if self.state.reply_language == "high_german":
            return INITIAL_GREETING_PROMPT_HIGH_GERMAN
        return INITIAL_GREETING_PROMPT_BERNESE

    def closing_goodbye_prompt(self) -> str:
        if self.state.reply_language == "high_german":
            return FINAL_GOODBYE_PROMPT_HIGH_GERMAN
        return FINAL_GOODBYE_PROMPT_BERNESE

    def default_goodbye(self) -> str:
        if self.state.reply_language == "high_german":
            return DEFAULT_GOODBYE_HIGH_GERMAN
        return DEFAULT_GOODBYE_BERNESE

    def bind_participant(self, participant: rtc.RemoteParticipant | None) -> None:
        if participant is None:
            return
        attributes = dict(participant.attributes or {})
        phone_number = infer_phone_number(participant.identity, attributes)
        self.state.attach_caller(
            identity=participant.identity,
            phone_number=phone_number,
            attributes=attributes,
        )
        if self.reporter is not None:
            self.reporter.note_event(
                "participant_bound",
                participant_identity=participant.identity,
                caller_number=phone_number or "",
                attributes=attributes,
            )

    def report_path(self) -> Path:
        return self.settings.reports_dir / f"{self.session_id}.json"

    def analysis_path(self) -> Path:
        return self.settings.analysis_dir / f"{self.session_id}.deepgram.json"

    def recording_path(self) -> Path:
        return self.settings.recordings_dir / f"{self.session_id}.ogg"

    def build_reporter(self) -> CallReporter:
        if self.reporter is not None:
            return self.reporter

        deepgram = None
        if self.settings.deepgram_enabled and self.settings.deepgram_api_key:
            deepgram = DeepgramAnalyzer(
                api_key=self.settings.deepgram_api_key,
                model=self.settings.deepgram_model,
                language=self.settings.deepgram_language,
                timeout_seconds=self.settings.deepgram_timeout_seconds,
            )
        reporter = CallReporter(
            report_path=self.report_path(),
            analysis_path=self.analysis_path(),
            recording_path=self.recording_path(),
            session_directory=self.session_directory,
            state=self.state,
            deepgram=deepgram,
        )
        reporter.note_event(
            "reporter_initialized",
            room_name=self.room_name,
            session_id=self.session_id,
            session_directory=str(self.session_directory),
            report_path=str(self.report_path()),
            analysis_path=str(self.analysis_path()),
            recording_path=str(self.recording_path()),
        )
        self.reporter = reporter
        return reporter

    def tool_metadata(self) -> dict[str, Any]:
        call_duration_ms = int((time.time() - self.started_at) * 1000)
        call_sid = extract_first_attribute(self.state.caller_attributes, CALL_ID_ATTRIBUTE_KEYS) or ""
        return {
            "session_id": self.session_id,
            "room_name": self.room_name,
            "garage_id": self.garage.garage_id,
            "garage_name": self.garage.public_name,
            "call_sid": call_sid,
            "stream_sid": "",
            "participant_identity": self.state.caller_identity or "",
            "caller_number": self.state.caller_number or "",
            "active_model": self.active_model,
            "active_intent": self.state.active_intent,
            "conversation_state": self.state.conversation_state,
            "pending_tool_name": self.state.pending_tool_name or "",
            "expected_tool_call_id": self.state.expected_tool_call_id or "",
            "call_duration_ms": call_duration_ms,
            "call_report_path": str(self.report_path()),
            "transport_metrics": {
                "turn_detection_mode": "gemini_builtin",
                "stt_model": "",
                "silence_duration_ms": self.settings.gemini_silence_duration_ms,
                "start_of_speech_sensitivity": self.settings.gemini_start_sensitivity,
                "end_of_speech_sensitivity": self.settings.gemini_end_sensitivity,
            },
            "transfer_numbers": self.garage.transfer_numbers,
        }

    def fallback_end_call_outcome(self) -> str:
        if self.state.successful_booking_ids:
            return "termin_gebucht"
        if self.state.active_intent == "transfer":
            return "weitergeleitet"
        if self.state.active_intent == "booking":
            return "anfrage_aufgenommen"
        if self.state.active_intent == "info":
            return "info_gegeben"
        return "gespraech_beendet"

    def fallback_end_call_summary(self) -> str:
        summary_parts = ["Automatisches Gespraechsende nach Abschiedsformel."]
        if self.state.active_intent != "unknown":
            summary_parts.append(f"Intent: {self.state.active_intent}.")
        if self.state.successful_booking_ids:
            summary_parts.append("Terminwunsch wurde per Tool aufgenommen.")
        elif self.state.last_user_message:
            summary_parts.append(f"Letzte Kundenaussage: {self.state.last_user_message}")
        return " ".join(summary_parts)

    async def call_backend(
        self,
        function_name: str,
        args: dict[str, Any],
        *,
        tool_call_id: str | None = None,
        complete_now: bool = True,
    ) -> dict[str, Any]:
        metadata = self.tool_metadata()
        backend_request_id = f"breq-{uuid.uuid4().hex[:12]}"
        metadata["backend_request_id"] = backend_request_id
        booking_key: str | None = None
        if function_name == "book_appointment":
            booking_key = build_booking_idempotency_key(args, metadata)
            metadata["idempotency_key"] = booking_key
            cached = self.state.get_cached_booking_result(booking_key)
            if cached:
                if self.reporter is not None:
                    self.reporter.note_event(
                        "backend_cache_hit",
                        function_name=function_name,
                        booking_key=booking_key,
                        backend_request_id=backend_request_id,
                    )
                cached_payload = _normalize_tool_response(function_name, cached)
                if tool_call_id and complete_now:
                    return self.complete_tool_call(
                        function_name=function_name,
                        tool_call_id=tool_call_id,
                        payload=cached_payload,
                        created_at=time.time(),
                        booking_key=booking_key,
                    )
                return cached_payload

        if tool_call_id:
            self.note_tool_started(
                function_name=function_name,
                tool_call_id=tool_call_id,
                created_at=time.time(),
                backend_request_id=backend_request_id,
                idempotency_key=booking_key,
            )
        if self.reporter is not None:
            self.reporter.note_event(
                "backend_call_started",
                function_name=function_name,
                args=args,
                metadata=metadata,
                backend_request_id=backend_request_id,
            )

        response = await self.n8n.call(
            function_name,
            args=args,
            metadata=metadata,
        )
        debug = response.pop("_request_debug", None)
        normalized = _normalize_tool_response(function_name, response)
        if self.reporter is not None:
            self.reporter.note_event(
                "backend_call_completed",
                function_name=function_name,
                args=args,
                response=normalized,
                request_debug=debug or {},
                backend_request_id=backend_request_id,
            )

        if tool_call_id and complete_now:
            return self.complete_tool_call(
                function_name=function_name,
                tool_call_id=tool_call_id,
                payload=normalized,
                created_at=time.time(),
                booking_key=booking_key,
            )
        return normalized

    async def transfer_to_number(self, *, target_number: str) -> None:
        if not self.state.caller_identity:
            raise RuntimeError(
                f"No caller identity available for SIP transfer. Ask with exact wording: {CALLER_NUMBER_PROMPT}"
            )
        if self.reporter is not None:
            self.reporter.note_event(
                "sip_transfer_started",
                participant_identity=self.state.caller_identity,
                room_name=self.room_name,
                target_number=target_number,
            )
        async with api.LiveKitAPI(
            url=self.settings.livekit_url,
            api_key=self.settings.livekit_api_key,
            api_secret=self.settings.livekit_api_secret,
        ) as lkapi:
            await lkapi.sip.transfer_sip_participant(
                TransferSIPParticipantRequest(
                    participant_identity=self.state.caller_identity,
                    room_name=self.room_name,
                    transfer_to=target_number,
                    play_dialtone=True,
                    ringing_timeout=20,
                )
            )
        if self.reporter is not None:
            self.reporter.note_event(
                "sip_transfer_completed",
                participant_identity=self.state.caller_identity,
                room_name=self.room_name,
                target_number=target_number,
            )

    async def finalize(self) -> None:
        if self.reporter is not None:
            self.reporter.note_event(
                "runtime_finalize",
                call_duration_ms=int((time.time() - self.started_at) * 1000),
            )
        await self.n8n.close()
