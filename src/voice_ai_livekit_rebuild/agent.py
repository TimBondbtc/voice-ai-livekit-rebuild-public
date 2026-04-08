from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    RunContext,
    StopResponse,
    cli,
    function_tool,
    room_io,
)
from livekit.plugins import noise_cancellation

from .config import AppSettings, load_env_files
from .garage import load_garage
from .gemini_live import enqueue_initial_user_turn
from .policy import (
    build_missing_field_guidance,
    is_clear_negative_reply,
    looks_like_farewell,
    next_missing_field,
)
from .runtime import CallRuntime

FAREWELL_AUTO_END_GRACE_SECONDS = 0.8
FAREWELL_AUTO_END_FALLBACK_SECONDS = 2.0
FORCED_CLOSING_PROMPT_DELAY_SECONDS = 0.7
PROGRAMMATIC_REPLY_RETRY_DELAY_SECONDS = 0.35
PROGRAMMATIC_REPLY_MAX_ATTEMPTS = 3
INITIAL_GREETING_SUBSCRIBE_TIMEOUT_SECONDS = 4.0
INITIAL_GREETING_SIP_ACTIVE_TIMEOUT_SECONDS = 6.0
SIP_CALL_STATUS_KEYS = (
    "sip.callStatus",
    "sip.call_status",
    "twilio.callStatus",
    "twilio.call_status",
)
SIP_CALL_STATUS_ACTIVE = "active"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_env_files(PROJECT_ROOT)
logger = logging.getLogger("voice-ai-livekit-rebuild")
AGENT_NAME = os.getenv("LIVEKIT_AGENT_NAME", "voice-ai-livekit-rebuild").strip() or "voice-ai-livekit-rebuild"


def _worker_http_port() -> int:
    value = os.getenv("LIVEKIT_WORKER_PORT", "18081").strip()
    try:
        return int(value)
    except ValueError:
        return 18081


server = AgentServer(
    host=os.getenv("LIVEKIT_WORKER_HOST", ""),
    port=_worker_http_port(),
)


class GarageVoiceAgent(Agent):
    def __init__(self, runtime: CallRuntime) -> None:
        self.runtime = runtime
        super().__init__(
            instructions=runtime.render_instructions(),
            tools=runtime.build_provider_tools(),
        )

    async def on_enter(self) -> None:
        return None

    async def on_user_turn_completed(self, turn_ctx: Any, new_message: Any) -> None:
        if new_message.text_content:
            self.runtime.note_user_message(
                new_message.text_content,
                created_at=getattr(new_message, "created_at", None),
            )

    @function_tool
    async def check_availability(
        self,
        ctx: RunContext[CallRuntime],
        date: str | None = None,
        service_type: str | None = None,
        client_name: str | None = None,
        phone_number: str | None = None,
        vehicle_info: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Check appointment availability or the current booking mode for the garage."""
        tool_call_id = self.runtime.register_tool_call(
            function_name="check_availability",
            function_call=ctx.function_call,
        )
        args = {
            "date": date or "",
            "service_type": service_type or "",
            "client_name": client_name or "",
            "phone_number": phone_number or "",
            "vehicle_info": vehicle_info or "",
            "notes": notes or "",
        }
        missing_field = next_missing_field(
            args,
            caller_number_available=self.runtime.state.caller_number_available,
            require_date_only=True,
        )
        if missing_field:
            return self.runtime.complete_tool_call(
                function_name="check_availability",
                tool_call_id=tool_call_id,
                payload={
                    "success": False,
                    "status": "missing_required_fields",
                    "error": "missing_required_booking_fields",
                    "missing_fields": [missing_field],
                    "spoken_guidance": build_missing_field_guidance(
                        missing_field,
                        caller_number_available=self.runtime.state.caller_number_available,
                    ),
                },
            )

        return await self.runtime.call_backend(
            "check_availability",
            args,
            tool_call_id=tool_call_id,
        )

    @function_tool
    async def book_appointment(
        self,
        ctx: RunContext[CallRuntime],
        client_name: str | None = None,
        phone_number: str | None = None,
        datetime: str | None = None,
        service_type: str | None = None,
        vehicle_info: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Store a workshop request or callback request."""
        tool_call_id = self.runtime.register_tool_call(
            function_name="book_appointment",
            function_call=ctx.function_call,
        )
        args = {
            "client_name": client_name or "",
            "phone_number": phone_number or "",
            "datetime": datetime or "",
            "service_type": service_type or "",
            "vehicle_info": vehicle_info or "",
            "notes": notes or "",
        }
        missing_field = next_missing_field(
            args,
            caller_number_available=self.runtime.state.caller_number_available,
        )
        if missing_field:
            return self.runtime.complete_tool_call(
                function_name="book_appointment",
                tool_call_id=tool_call_id,
                payload={
                    "success": False,
                    "booking_mode": "manual_requested_only",
                    "status": "missing_required_fields",
                    "error": "missing_required_booking_fields",
                    "missing_fields": [missing_field],
                    "spoken_guidance": build_missing_field_guidance(
                        missing_field,
                        caller_number_available=self.runtime.state.caller_number_available,
                    ),
                },
            )

        try:
            ctx.disallow_interruptions()
        except RuntimeError:
            self.runtime.cancel_pending_tool(
                reason="booking_interrupted_before_execution",
                created_at=time.time(),
            )
            return {
                "success": False,
                "status": "canceled",
                "error": "booking_interrupted_before_execution",
                "missing_fields": [],
                "spoken_guidance": "Die Buchung wurde vor dem Start unterbrochen. Frage nach dem aktuellen Anliegen weiter.",
            }
        await ctx.wait_for_playout()
        return await self.runtime.call_backend(
            "book_appointment",
            args,
            tool_call_id=tool_call_id,
        )

    @function_tool
    async def transfer_to_human(
        self,
        ctx: RunContext[CallRuntime],
        reason: str,
        department: str = "werkstatt",
    ) -> dict[str, Any]:
        """Transfer the caller to a human garage employee."""
        tool_call_id = self.runtime.register_tool_call(
            function_name="transfer_to_human",
            function_call=ctx.function_call,
        )
        try:
            ctx.disallow_interruptions()
        except RuntimeError:
            self.runtime.cancel_pending_tool(
                reason="transfer_interrupted_before_execution",
                created_at=time.time(),
            )
            return {
                "success": False,
                "status": "canceled",
                "error": "transfer_interrupted_before_execution",
                "missing_fields": [],
                "spoken_guidance": "Die Weiterleitung wurde unterbrochen. Frage nach dem aktuellen Anliegen weiter.",
            }
        await ctx.wait_for_playout()
        response = await self.runtime.call_backend(
            "transfer_to_human",
            {"reason": reason, "department": department},
            tool_call_id=tool_call_id,
            complete_now=False,
        )
        if response.get("success") and response.get("target_number"):
            try:
                await self.runtime.transfer_to_number(target_number=str(response["target_number"]))
            except Exception as exc:
                return self.runtime.complete_tool_call(
                    function_name="transfer_to_human",
                    tool_call_id=tool_call_id,
                    payload={
                        "success": False,
                        "status": "failed",
                        "error": "sip_transfer_failed",
                        "details": str(exc),
                        "spoken_guidance": "Sage kurz, dass die Verbindung gerade nicht geklappt hat, und frage was der Anrufer jetzt braucht.",
                    },
                )
            self.runtime.complete_tool_call(
                function_name="transfer_to_human",
                tool_call_id=tool_call_id,
                payload=response,
            )
            raise StopResponse()
        return self.runtime.complete_tool_call(
            function_name="transfer_to_human",
            tool_call_id=tool_call_id,
            payload=response,
        )

    @function_tool
    async def end_call(
        self,
        ctx: RunContext[CallRuntime],
        outcome: str,
        summary: str,
    ) -> None:
        """End the current call after a real final goodbye."""
        tool_call_id = self.runtime.register_tool_call(
            function_name="end_call",
            function_call=ctx.function_call,
        )
        allowed, guidance = self.runtime.state.can_end_call(outcome)
        if not allowed:
            return self.runtime.complete_tool_call(
                function_name="end_call",
                tool_call_id=tool_call_id,
                payload={
                    "success": False,
                    "status": "blocked",
                    "error": "end_call_not_allowed",
                    "missing_fields": [],
                    "spoken_guidance": guidance,
                },
            )

        try:
            ctx.disallow_interruptions()
        except RuntimeError:
            self.runtime.cancel_pending_tool(
                reason="end_call_interrupted_before_execution",
                created_at=time.time(),
            )
            return {
                "success": False,
                "status": "canceled",
                "error": "end_call_interrupted_before_execution",
                "missing_fields": [],
                "spoken_guidance": "Die Beendigung wurde unterbrochen. Pruefe das aktuelle Anliegen des Anrufers.",
            }
        await ctx.wait_for_playout()
        await self.runtime.call_backend(
            "end_call",
            {
                "outcome": outcome,
                "summary": summary,
            },
            tool_call_id=tool_call_id,
        )
        self.runtime.request_end_call(created_at=time.time(), reason="end_call_tool_completed")
        self.runtime.request_room_delete(created_at=time.time(), reason="end_call_tool_completed")
        ctx.session.shutdown(drain=False)
        raise StopResponse()


async def _wait_for_audio_output_subscription(session: AgentSession[CallRuntime]) -> bool:
    room_io_instance = getattr(session, "_room_io", None)
    subscribed_fut = getattr(room_io_instance, "subscribed_fut", None)
    if subscribed_fut is None:
        return False

    try:
        await asyncio.wait_for(
            asyncio.shield(subscribed_fut),
            timeout=INITIAL_GREETING_SUBSCRIBE_TIMEOUT_SECONDS,
        )
        return True
    except TimeoutError:
        return False


async def _request_initial_greeting(session: AgentSession[CallRuntime], runtime: CallRuntime) -> bool:
    if runtime.startup_prompt_sent:
        return True

    room = _session_room(session)
    participant = None
    if room is not None and runtime.state.caller_identity:
        participant = room.remote_participants.get(runtime.state.caller_identity)

    audio_output_ready = await _wait_for_audio_output_subscription(session)
    sip_call_active = await _wait_for_sip_call_active(room, participant)
    prompt = runtime.initial_greeting_prompt()

    if runtime.reporter is not None:
        runtime.reporter.note_event(
            "initial_greeting_ready",
            audio_output_ready=audio_output_ready,
            sip_call_active=sip_call_active,
            participant_identity=runtime.state.caller_identity or "",
            sip_call_status=_participant_call_status(participant) or "",
            prompt=prompt,
        )

    startup_requested = await _request_programmatic_reply(
        session,
        runtime,
        prompt,
        event_prefix="initial_greeting",
        max_attempts=1,
        participant_identity=runtime.state.caller_identity or "",
        sip_call_active=sip_call_active,
    )
    if startup_requested:
        runtime.startup_prompt_sent = True
    return startup_requested


async def _request_programmatic_reply(
    session: AgentSession[CallRuntime],
    runtime: CallRuntime,
    prompt: str,
    *,
    event_prefix: str,
    max_attempts: int = PROGRAMMATIC_REPLY_MAX_ATTEMPTS,
    retry_delay_seconds: float = PROGRAMMATIC_REPLY_RETRY_DELAY_SECONDS,
    **event_payload: Any,
) -> bool:
    for attempt in range(1, max_attempts + 1):
        if _use_native_realtime_input_for_initial_greeting(runtime.active_model):
            realtime_session = _session_realtime_llm_session(session)
            if enqueue_initial_user_turn(realtime_session, prompt):
                if runtime.reporter is not None:
                    runtime.reporter.note_event(
                        f"{event_prefix}_enqueued",
                        prompt=prompt,
                        attempt=attempt,
                        model=runtime.active_model,
                        **event_payload,
                    )
                return True
        else:
            try:
                await session.generate_reply(instructions=prompt, input_modality="text")
            except Exception as exc:
                logger.exception("%s generation failed", event_prefix)
                if runtime.reporter is not None:
                    runtime.reporter.note_event(
                        f"{event_prefix}_generation_failed",
                        error=str(exc),
                        attempt=attempt,
                        model=runtime.active_model,
                        **event_payload,
                    )
                return False
            if runtime.reporter is not None:
                runtime.reporter.note_event(
                    f"{event_prefix}_generation_requested",
                    attempt=attempt,
                    model=runtime.active_model,
                    **event_payload,
                )
            return True

        if attempt < max_attempts:
            await asyncio.sleep(retry_delay_seconds)

    logger.warning("%s enqueue skipped after %s attempts", event_prefix, max_attempts)
    if runtime.reporter is not None:
        runtime.reporter.note_event(
            f"{event_prefix}_enqueue_failed",
            prompt=prompt,
            attempts=max_attempts,
            model=runtime.active_model,
            **event_payload,
        )
    return False


def _session_room(session: AgentSession[CallRuntime]) -> rtc.Room | None:
    room_io_instance = getattr(session, "_room_io", None)
    return getattr(room_io_instance, "room", None)


def _session_realtime_llm_session(session: AgentSession[CallRuntime]) -> Any | None:
    activity = getattr(session, "_activity", None)
    if activity is None:
        return None
    realtime_session = getattr(activity, "realtime_llm_session", None)
    if realtime_session is not None:
        return realtime_session
    return getattr(activity, "_rt_session", None)


def _use_native_realtime_input_for_initial_greeting(model_name: str) -> bool:
    normalized = model_name.strip().lower()
    return "gemini-3.1-flash-live-preview" in normalized


def _participant_call_status(participant: rtc.Participant | None) -> str | None:
    if participant is None:
        return None

    attributes = getattr(participant, "attributes", None) or {}
    for key in SIP_CALL_STATUS_KEYS:
        value = str(attributes.get(key) or "").strip().lower()
        if value:
            return value
    return None


async def _wait_for_sip_call_active(
    room: rtc.Room | None,
    participant: rtc.Participant | None,
) -> bool:
    if room is None or participant is None:
        return False

    if _participant_call_status(participant) == SIP_CALL_STATUS_ACTIVE:
        return True

    loop = asyncio.get_running_loop()
    active_fut = loop.create_future()

    def _on_attributes_changed(_: list[str], changed_participant: rtc.Participant) -> None:
        if changed_participant.identity != participant.identity:
            return
        if _participant_call_status(changed_participant) == SIP_CALL_STATUS_ACTIVE and not active_fut.done():
            active_fut.set_result(True)

    room.on("participant_attributes_changed", _on_attributes_changed)
    try:
        await asyncio.wait_for(
            asyncio.shield(active_fut),
            timeout=INITIAL_GREETING_SIP_ACTIVE_TIMEOUT_SECONDS,
        )
        return True
    except TimeoutError:
        return False
    finally:
        room.off("participant_attributes_changed", _on_attributes_changed)


def _configure_logging(settings: AppSettings) -> None:
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _bind_reporter(
    ctx: JobContext,
    session: AgentSession[CallRuntime],
    runtime: CallRuntime,
) -> None:
    reporter = runtime.build_reporter()
    _hangup_task: list[asyncio.Task[None]] = []
    _room_delete_task: list[asyncio.Task[Any]] = []
    _closing_followup_task: list[asyncio.Task[None]] = []

    async def _auto_hangup_after_farewell(delay_seconds: float, farewell_text: str) -> None:
        await asyncio.sleep(delay_seconds)
        if runtime.state.end_call_requested:
            return
        outcome = runtime.fallback_end_call_outcome()
        summary = runtime.fallback_end_call_summary()
        logger.info(
            "forced end_call fallback after farewell delay=%.2fs outcome=%s",
            delay_seconds,
            outcome,
        )
        if reporter is not None:
            reporter.note_event(
                "forced_end_call_after_farewell",
                delay_seconds=delay_seconds,
                outcome=outcome,
                summary=summary,
                farewell_text=farewell_text,
            )
        try:
            await asyncio.wait_for(
                runtime.call_backend(
                    "end_call",
                    {
                        "outcome": outcome,
                        "summary": summary,
                    },
                ),
                timeout=1.0,
            )
        except Exception as exc:
            logger.warning("forced end_call fallback failed: %s", exc)
            if reporter is not None:
                reporter.note_event(
                    "forced_end_call_after_farewell_failed",
                    error=str(exc),
                )
        runtime.request_end_call(created_at=time.time(), reason="farewell_auto_end")
        runtime.request_room_delete(created_at=time.time(), reason="farewell_auto_end")
        session.shutdown(drain=False)

    def _cancel_hangup() -> None:
        for task in _hangup_task:
            task.cancel()
        _hangup_task.clear()

    def _cancel_closing_followup() -> None:
        for task in _closing_followup_task:
            task.cancel()
        _closing_followup_task.clear()

    async def _force_closing_followup(delay_seconds: float, user_text: str) -> None:
        await asyncio.sleep(delay_seconds)
        if runtime.state.end_call_requested:
            return
        if runtime.state.new_intent_after_closing or not runtime.state.clear_negative_after_closing:
            return
        if runtime.state.has_recent_farewell(within_seconds=5):
            return

        prompt = runtime.closing_goodbye_prompt()
        logger.info(
            "forcing structured closing prompt after clear negative user_text=%s",
            user_text,
        )
        reporter.note_event(
            "forced_closing_prompt_started",
            delay_seconds=delay_seconds,
            user_text=user_text,
            prompt=prompt,
        )
        requested = await _request_programmatic_reply(
            session,
            runtime,
            prompt,
            event_prefix="forced_closing_prompt",
            user_text=user_text,
        )
        if requested:
            return

        outcome = runtime.fallback_end_call_outcome()
        summary = runtime.fallback_end_call_summary()
        reporter.note_event(
            "forced_closing_direct_shutdown",
            outcome=outcome,
            summary=summary,
        )
        try:
            await asyncio.wait_for(
                runtime.call_backend(
                    "end_call",
                    {
                        "outcome": outcome,
                        "summary": summary,
                    },
                ),
                timeout=1.0,
            )
        except Exception as exc:
            logger.warning("forced closing fallback end_call failed: %s", exc)
            reporter.note_event(
                "forced_closing_direct_shutdown_failed",
                error=str(exc),
            )
        runtime.request_end_call(created_at=time.time(), reason="forced_closing_direct_shutdown")
        runtime.request_room_delete(created_at=time.time(), reason="forced_closing_direct_shutdown")
        session.shutdown(drain=False)

    def _schedule_room_delete(reason: str) -> None:
        if (
            runtime.state.room_delete_started
            or not runtime.state.room_delete_requested
            or not runtime.settings.delete_room_on_end_call
        ):
            return

        runtime.mark_room_delete_started(created_at=time.time(), reason="session_close")

        async def _delete_room() -> None:
            reporter.note_event(
                "room_delete_started",
                room_name=ctx.room.name,
                shutdown_reason=reason,
            )
            try:
                await ctx.delete_room()
            except Exception as exc:
                logger.warning("failed to delete room on session close: %s", exc)
                reporter.note_event(
                    "room_delete_failed",
                    room_name=ctx.room.name,
                    shutdown_reason=reason,
                    error=str(exc),
                )
            else:
                reporter.note_event(
                    "room_delete_completed",
                    room_name=ctx.room.name,
                    shutdown_reason=reason,
                )

        _room_delete_task.append(asyncio.create_task(_delete_room()))

    def _farewell_delay_seconds(metrics: dict[str, Any]) -> float:
        stopped_at = metrics.get("stopped_speaking_at")
        if isinstance(stopped_at, (int, float)):
            return max(
                FAREWELL_AUTO_END_GRACE_SECONDS,
                float(stopped_at) - time.time() + FAREWELL_AUTO_END_GRACE_SECONDS,
            )
        return FAREWELL_AUTO_END_FALLBACK_SECONDS

    @session.on("user_input_transcribed")
    def _on_user_input_transcribed(ev: Any) -> None:
        reporter.note_user_transcript(
            ev.transcript,
            is_final=ev.is_final,
            created_at=ev.created_at,
        )
        if ev.is_final and ev.transcript:
            logger.info("user transcript final=%s text=%s", ev.is_final, ev.transcript)
            _cancel_hangup()
            runtime.cancel_pending_tool(
                reason="user_barge_in",
                created_at=ev.created_at,
            )
            if runtime.state.awaiting_closing_reply and is_clear_negative_reply(ev.transcript):
                _cancel_closing_followup()
                _closing_followup_task.append(
                    asyncio.create_task(
                        _force_closing_followup(
                            FORCED_CLOSING_PROMPT_DELAY_SECONDS,
                            ev.transcript,
                        )
                    )
                )

    @session.on("conversation_item_added")
    def _on_conversation_item(ev: Any) -> None:
        item = ev.item
        if getattr(item, "type", "") != "message":
            return
        metrics = dict(item.metrics or {})
        reporter.note_message(
            role=item.role,
            text=item.text_content or "",
            created_at=item.created_at,
            metrics=metrics,
        )
        if item.role == "assistant" and item.text_content:
            runtime.note_assistant_message(item.text_content, created_at=item.created_at)
        if item.text_content:
            logger.info("conversation role=%s text=%s", item.role, item.text_content)
        if item.role == "assistant" and item.text_content and looks_like_farewell(item.text_content):
            _cancel_hangup()
            _cancel_closing_followup()
            delay_seconds = _farewell_delay_seconds(metrics)
            _hangup_task.append(
                asyncio.create_task(
                    _auto_hangup_after_farewell(delay_seconds, item.text_content),
                )
            )

    @session.on("function_tools_executed")
    def _on_tools(ev: Any) -> None:
        for function_call, function_output in ev.zipped():
            payload: dict[str, Any]
            if function_output is None:
                payload = {"success": False, "output_missing": True}
            else:
                payload = {"is_error": function_output.is_error, "output": function_output.output}
            reporter.note_tool_event(
                name=function_call.name,
                payload=payload,
                created_at=ev.created_at,
                tool_call_id=str(getattr(function_call, "call_id", "") or ""),
                item_id=str(getattr(function_call, "id", "") or ""),
            )

    @session.on("session_usage_updated")
    def _on_usage(ev: Any) -> None:
        usage = ev.usage.model_dump() if hasattr(ev.usage, "model_dump") else dict(vars(ev.usage))
        reporter.note_usage({"created_at": ev.created_at, "usage": usage})

    @session.on("speech_created")
    def _on_speech_created(ev: Any) -> None:
        reporter.note_event(
            "speech_created",
            created_at=ev.created_at,
            source=ev.source,
            user_initiated=ev.user_initiated,
        )

    @session.on("agent_state_changed")
    def _on_agent_state_changed(ev: Any) -> None:
        reporter.note_event(
            "agent_state_changed",
            created_at=ev.created_at,
            old_state=ev.old_state,
            new_state=ev.new_state,
        )

    @session.on("user_state_changed")
    def _on_user_state_changed(ev: Any) -> None:
        reporter.note_event(
            "user_state_changed",
            created_at=ev.created_at,
            old_state=ev.old_state,
            new_state=ev.new_state,
        )

    @session.on("agent_false_interruption")
    def _on_agent_false_interruption(ev: Any) -> None:
        reporter.note_event(
            "agent_false_interruption",
            created_at=ev.created_at,
            resumed=ev.resumed,
        )

    @session.on("overlapping_speech")
    def _on_overlapping_speech(ev: Any) -> None:
        reporter.note_event(
            "overlapping_speech",
            created_at=ev.created_at,
            probability=getattr(ev, "probability", None),
            speaker=getattr(ev, "speaker", None),
        )

    @session.on("error")
    def _on_error(ev: Any) -> None:
        reporter.note_error(
            source=type(ev.source).__name__,
            error=str(ev.error),
            created_at=ev.created_at,
        )

    @session.on("close")
    def _on_close(ev: Any) -> None:
        reporter.note_close(reason=ev.reason.value, created_at=ev.created_at)
        _cancel_hangup()
        _cancel_closing_followup()
        _schedule_room_delete(ev.reason.value)


async def _attach_first_participant(ctx: JobContext, runtime: CallRuntime) -> rtc.RemoteParticipant | None:
    kinds = [
        rtc.ParticipantKind.PARTICIPANT_KIND_SIP,
        rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD,
    ]
    try:
        participant = await asyncio.wait_for(ctx.wait_for_participant(kind=kinds), timeout=5.0)
    except TimeoutError:
        return None
    runtime.bind_participant(participant)
    return participant


@server.rtc_session(agent_name=AGENT_NAME)
async def inbound_agent(ctx: JobContext) -> None:
    settings = AppSettings.from_env(PROJECT_ROOT)
    _configure_logging(settings)

    garage = load_garage(PROJECT_ROOT, settings.garage_config_path, settings.default_garage_id)
    runtime = CallRuntime.create(
        settings=settings,
        garage=garage,
        room_name=ctx.room.name,
        session_id=ctx.job.id,
        session_directory=ctx.session_directory,
    )
    runtime.build_reporter()

    await ctx.connect()
    if runtime.reporter is not None:
        runtime.reporter.note_event(
            "room_connected_before_session_start",
            room_name=ctx.room.name,
            job_id=ctx.job.id,
        )

    participant = await _attach_first_participant(ctx, runtime)
    if participant is not None and runtime.reporter is not None:
        runtime.reporter.note_event(
            "runtime_guidance_bound_before_session_start",
            caller_number=runtime.state.caller_number or "",
            caller_number_available=runtime.state.caller_number_available,
            caller_attributes=runtime.state.caller_attributes,
        )

    session = AgentSession[CallRuntime](
        llm=runtime.build_realtime_model(),
        userdata=runtime,
    )
    _bind_reporter(ctx, session, runtime)

    room_options = room_io.RoomOptions(
        audio_input=room_io.AudioInputOptions(
            noise_cancellation=lambda params: (
                noise_cancellation.BVCTelephony()
                if params.participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP
                else noise_cancellation.BVC()
            )
        ),
    )

    agent = GarageVoiceAgent(runtime)

    await session.start(
        agent=agent,
        room=ctx.room,
        room_options=room_options,
        record={"audio": True, "transcript": True, "logs": True, "traces": False},
    )

    initial_greeting_requested = await _request_initial_greeting(session, runtime)

    if runtime.reporter is not None:
        runtime.reporter.note_event(
            "session_started",
            room_name=ctx.room.name,
            job_id=ctx.job.id,
            turn_detector_enabled=False,
            live_stt_model="",
            vad_enabled=False,
            native_audio_model=runtime.active_model,
            initial_greeting_requested=initial_greeting_requested,
        )
    if participant is not None:
        logger.info(
            "participant bound identity=%s caller_number=%s caller_number_available=%s",
            runtime.state.caller_identity or "",
            runtime.state.caller_number or "",
            runtime.state.caller_number_available,
        )
        if runtime.reporter is not None:
            runtime.reporter.note_event(
                "runtime_guidance_active",
                caller_number=runtime.state.caller_number or "",
                caller_number_available=runtime.state.caller_number_available,
                caller_attributes=runtime.state.caller_attributes,
            )
    if runtime.reporter is not None and participant is None:
        runtime.reporter.note_event(
            "participant_attach_timeout",
            room_name=ctx.room.name,
            job_id=ctx.job.id,
        )

    if runtime.reporter is None:
        raise RuntimeError("Reporter was not configured.")
    await runtime.reporter.wait_until_closed()
    await runtime.reporter.finalize(runtime.tool_metadata())

    if (
        runtime.state.room_delete_requested
        and settings.delete_room_on_end_call
        and not runtime.state.room_delete_started
    ):
        try:
            if runtime.reporter is not None:
                runtime.reporter.note_event(
                    "room_delete_fallback_after_finalize",
                    room_name=ctx.room.name,
                )
            await ctx.delete_room()
        except Exception as exc:
            logger.warning("failed to delete room after end_call: %s", exc)

    await runtime.finalize()


def main() -> None:
    if len(sys.argv) == 1:
        sys.argv.append("start")
    cli.run_app(server)


if __name__ == "__main__":
    main()
