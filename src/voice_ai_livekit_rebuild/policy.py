from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

CLOSING_PROMPT = "Benoetigen Sie sonst noch etwas?"
CALLER_NUMBER_PROMPT = "Söll i d'Nummer verwände, vo der Sie grad aalüte, oder e anderi?"
PLACEHOLDER_NAMES = {"kunde", "kundin", "anrufer", "caller", "unknown", "unbekannt", "name"}
NEGATIVE_REPLIES = {
    "nei",
    "nein",
    "nein danke",
    "mehr nicht",
    "mehr nid",
    "sonscht nüt",
    "sonst nichts",
    "nichts mehr",
    "das waers",
    "das wars",
}
SWISS_GERMAN_MARKERS = (
    "grueessech",
    "grüessech",
    "söll",
    "dr",
    "nid",
    "sonscht",
    "momänt",
    "aalüte",
    "chani",
)
HIGH_GERMAN_MARKERS = (
    "hochdeutsch",
    "bitte deutsch",
    "auf deutsch",
    "ich verstehe sie nicht",
)
BOOKING_INTENT_MARKERS = (
    "termin",
    "wartung",
    "service",
    "reparatur",
    "reifen",
    "mfk",
    "rueckruf",
    "rückruf",
    "callback",
    "probefahrt",
    "besichtigung",
)
TRANSFER_INTENT_MARKERS = ("mitarbeiter", "mensch", "verbinde", "chef", "werkstatt")
INFO_INTENT_MARKERS = ("oeffnungszeiten", "öffnungszeiten", "adresse", "preis", "kosten")


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def normalize_phone(phone_number: str | None) -> str:
    if not phone_number:
        return ""
    cleaned = phone_number.strip()
    if cleaned.lower() == "current":
        return "current"
    digits = "".join(char for char in cleaned if char.isdigit() or char == "+")
    return digits


def is_valid_name(name: str | None) -> bool:
    if not name:
        return False
    normalized = normalize_text(name)
    if normalized in PLACEHOLDER_NAMES:
        return False
    return len(normalized.replace(" ", "")) >= 3


def is_valid_phone(phone_number: str | None, *, caller_number_available: bool) -> bool:
    normalized = normalize_phone(phone_number)
    if not normalized:
        return False
    if normalized == "current":
        return caller_number_available
    digits = "".join(char for char in normalized if char.isdigit())
    return len(digits) >= 6


def is_clear_negative_reply(text: str) -> bool:
    normalized = normalize_text(text)
    if normalized in NEGATIVE_REPLIES:
        return True
    return normalized.startswith("nein") or normalized.startswith("nei")


def looks_like_new_intent(text: str) -> bool:
    normalized = normalize_text(text)
    if not normalized:
        return False
    if is_clear_negative_reply(normalized):
        return False
    intent_markers = (
        "termin",
        "reifen",
        "service",
        "reparatur",
        "mfk",
        "probefahrt",
        "verkauf",
        "hilfe",
        "auto",
        "preis",
        "wann",
        "was",
        "kann",
        "koennen",
        "möchte",
        "möcht",
        "will",
    )
    return any(marker in normalized for marker in intent_markers) or len(normalized.split()) > 3


def looks_like_farewell(text: str) -> bool:
    normalized = normalize_text(text)
    return any(
        phrase in normalized
        for phrase in (
            "auf wiederhoeren",
            "auf wiederhören",
            "auf wiederschauen",
            "auf wiedersehen",
            "uf wiederlose",
            "uf widerluege",
            "uf wiederluege",
            "adieu",
            "danke fuer ihren anruf",
            "danke für ihren anruf",
            "merci für ihre",
            "merci fuer ihre",
            "tschuess",
            "tschüss",
        )
    )


def looks_like_closing_prompt(text: str) -> bool:
    normalized = normalize_text(text)
    if "sonst noch" not in normalized:
        return False
    return any(
        phrase in normalized
        for phrase in (
            "benoetigen sie sonst noch etwas",
            "benoetige sie sonst noch etwas",
            "benötigen sie sonst noch etwas",
            "benötige sie sonst noch etwas",
            "brauchen sie sonst noch etwas",
        )
    )


def detect_reply_language(text: str) -> str | None:
    normalized = normalize_text(text)
    if any(marker in normalized for marker in HIGH_GERMAN_MARKERS):
        return "high_german"
    if any(marker in normalized for marker in SWISS_GERMAN_MARKERS):
        return "bernese_swiss_german"
    return None


def detect_intent(text: str) -> str | None:
    normalized = normalize_text(text)
    if not normalized:
        return None
    if any(marker in normalized for marker in BOOKING_INTENT_MARKERS):
        return "booking"
    if any(marker in normalized for marker in TRANSFER_INTENT_MARKERS):
        return "transfer"
    if any(marker in normalized for marker in INFO_INTENT_MARKERS):
        return "info"
    return None


def build_missing_field_guidance(field_name: str, *, caller_number_available: bool) -> str:
    if field_name == "client_name":
        return "Sage, dass du fuer die Terminaufnahme noch den Namen brauchst, und frage nur nach dem Namen."
    if field_name == "phone_number":
        if caller_number_available:
            return f'Sage genau: "{CALLER_NUMBER_PROMPT}"'
        return "Sage, dass du fuer die Terminaufnahme noch die Rueckrufnummer brauchst, und frage nur nach der Rueckrufnummer."
    if field_name == "vehicle_info":
        return "Sage, dass du fuer die Aufnahme noch das Fahrzeug oder Modell brauchst, und frage nur danach."
    if field_name == "service_type":
        return "Sage, dass du fuer die Aufnahme noch den Servicewunsch oder das Problem brauchst, und frage nur danach."
    if field_name in {"datetime", "date"}:
        return "Sage, dass du fuer die Aufnahme noch den gewuenschten Tag oder die gewuenschte Zeit brauchst, und frage nur danach."
    return "Frage nur nach dem einen noch fehlenden Punkt."


def sanitize_booking_args(args: Mapping[str, Any]) -> dict[str, str]:
    return {
        "client_name": str(args.get("client_name") or "").strip(),
        "phone_number": str(args.get("phone_number") or "").strip(),
        "datetime": str(args.get("datetime") or "").strip(),
        "date": str(args.get("date") or "").strip(),
        "service_type": str(args.get("service_type") or "").strip(),
        "vehicle_info": str(args.get("vehicle_info") or "").strip(),
        "notes": str(args.get("notes") or "").strip(),
    }


def next_missing_field(
    args: Mapping[str, Any],
    *,
    caller_number_available: bool,
    require_date_only: bool = False,
) -> str | None:
    cleaned = sanitize_booking_args(args)
    if not is_valid_name(cleaned["client_name"]):
        return "client_name"
    if not is_valid_phone(cleaned["phone_number"], caller_number_available=caller_number_available):
        return "phone_number"
    if not cleaned["vehicle_info"]:
        return "vehicle_info"
    if not cleaned["service_type"]:
        return "service_type"
    if require_date_only:
        return None if cleaned["date"] else "date"
    return None if cleaned["datetime"] else "datetime"


@dataclass(slots=True)
class ToolLifecycleEntry:
    tool_call_id: str
    name: str
    status: str = "proposed"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    turn_index: int = 0
    stale_reason: str | None = None
    backend_request_id: str | None = None
    idempotency_key: str | None = None


@dataclass(slots=True)
class CallState:
    reply_language: str = "bernese_swiss_german"
    active_intent: str = "unknown"
    conversation_state: str = "active"
    caller_number: str | None = None
    caller_identity: str | None = None
    caller_attributes: dict[str, str] = field(default_factory=dict)
    turn_index: int = 0

    awaiting_closing_reply: bool = False
    clear_negative_after_closing: bool = False
    new_intent_after_closing: bool = False
    end_call_requested: bool = False
    room_delete_requested: bool = False
    room_delete_started: bool = False
    pending_tool_name: str | None = None
    expected_tool_call_id: str | None = None
    handoff_reason: str | None = None

    last_user_message: str = ""
    last_assistant_message: str = ""
    last_farewell_at: float | None = None
    successful_booking_ids: list[str] = field(default_factory=list)
    cached_booking_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    tool_lifecycle: dict[str, ToolLifecycleEntry] = field(default_factory=dict)
    state_transitions: list[dict[str, Any]] = field(default_factory=list)

    def _transition(
        self,
        target_state: str,
        *,
        reason: str,
        created_at: float | None = None,
        **details: Any,
    ) -> dict[str, Any] | None:
        if self.conversation_state == target_state:
            return None
        transition = {
            "from_state": self.conversation_state,
            "to_state": target_state,
            "reason": reason,
            "created_at": created_at or time.time(),
            **details,
        }
        self.conversation_state = target_state
        self.state_transitions.append(transition)
        return transition

    def attach_caller(self, *, identity: str | None, phone_number: str | None, attributes: Mapping[str, str]) -> None:
        self.caller_identity = identity
        self.caller_number = phone_number
        self.caller_attributes = dict(attributes)

    @property
    def caller_number_available(self) -> bool:
        return bool(normalize_phone(self.caller_number))

    def note_user_message(self, text: str, created_at: float | None = None) -> None:
        self.turn_index += 1
        self.last_user_message = text.strip()
        detected_language = detect_reply_language(text)
        if detected_language:
            self.reply_language = detected_language
        detected_intent = detect_intent(text)
        if detected_intent:
            self.active_intent = detected_intent

        if self.awaiting_closing_reply:
            if is_clear_negative_reply(text):
                self.clear_negative_after_closing = True
                self.new_intent_after_closing = False
                self._transition(
                    "ready_to_end",
                    reason="closing_reply_negative",
                    created_at=created_at,
                )
            elif looks_like_new_intent(text):
                self.new_intent_after_closing = True
                self.clear_negative_after_closing = False
                self._transition(
                    "active",
                    reason="new_intent_after_closing",
                    created_at=created_at,
                )
            self.awaiting_closing_reply = False

    def note_assistant_message(self, text: str, created_at: float | None = None) -> None:
        self.last_assistant_message = text.strip()
        if looks_like_closing_prompt(text):
            self.awaiting_closing_reply = True
            self.clear_negative_after_closing = False
            self.new_intent_after_closing = False
            self._transition(
                "closing_pending",
                reason="closing_prompt_spoken",
                created_at=created_at,
            )
        if looks_like_farewell(text):
            self.last_farewell_at = created_at or time.time()

    def note_tool_proposed(
        self,
        tool_call_id: str,
        name: str,
        *,
        created_at: float | None = None,
    ) -> ToolLifecycleEntry:
        created = created_at or time.time()
        current_expected = self.expected_tool_call_id
        if current_expected and current_expected != tool_call_id:
            self.cancel_expected_tool(reason="superseded_by_new_tool", created_at=created)

        entry = self.tool_lifecycle.get(tool_call_id)
        if entry is None:
            entry = ToolLifecycleEntry(
                tool_call_id=tool_call_id,
                name=name,
                created_at=created,
                updated_at=created,
                turn_index=self.turn_index,
            )
            self.tool_lifecycle[tool_call_id] = entry
        else:
            entry.name = name
            entry.status = "proposed"
            entry.updated_at = created
            entry.turn_index = self.turn_index
            entry.stale_reason = None

        self.expected_tool_call_id = tool_call_id
        self.pending_tool_name = name
        self._transition(
            "tool_pending",
            reason="tool_proposed",
            created_at=created,
            tool_call_id=tool_call_id,
            tool_name=name,
        )
        return entry

    def note_tool_started(
        self,
        tool_call_id: str,
        name: str,
        *,
        created_at: float | None = None,
        backend_request_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> ToolLifecycleEntry:
        created = created_at or time.time()
        entry = self.tool_lifecycle.get(tool_call_id)
        if entry is None:
            entry = self.note_tool_proposed(tool_call_id, name, created_at=created)
        entry.status = "started"
        entry.updated_at = created
        entry.backend_request_id = backend_request_id
        entry.idempotency_key = idempotency_key
        self.expected_tool_call_id = tool_call_id
        self.pending_tool_name = name
        return entry

    def cache_booking_result(self, booking_key: str, payload: Mapping[str, Any]) -> None:
        if booking_key:
            self.cached_booking_results[booking_key] = dict(payload)

    def get_cached_booking_result(self, booking_key: str) -> dict[str, Any] | None:
        if not booking_key:
            return None
        cached = self.cached_booking_results.get(booking_key)
        return dict(cached) if cached else None

    def cancel_expected_tool(
        self,
        *,
        reason: str,
        created_at: float | None = None,
    ) -> ToolLifecycleEntry | None:
        tool_call_id = self.expected_tool_call_id
        if not tool_call_id:
            return None

        entry = self.tool_lifecycle.get(tool_call_id)
        if entry is None:
            return None
        if entry.status in {"completed_valid", "completed_stale", "canceled"}:
            self.expected_tool_call_id = None
            self.pending_tool_name = None
            return entry

        entry.status = "canceled"
        entry.updated_at = created_at or time.time()
        entry.stale_reason = reason
        self.expected_tool_call_id = None
        self.pending_tool_name = None
        self._transition(
            "active",
            reason="tool_canceled",
            created_at=created_at,
            tool_call_id=entry.tool_call_id,
            tool_name=entry.name,
            cancel_reason=reason,
        )
        return entry

    def note_tool_result(
        self,
        name: str,
        payload: Mapping[str, Any],
        *,
        tool_call_id: str,
        booking_key: str | None = None,
        created_at: float | None = None,
    ) -> dict[str, Any]:
        created = created_at or time.time()
        entry = self.tool_lifecycle.get(tool_call_id)
        if entry is None:
            entry = ToolLifecycleEntry(
                tool_call_id=tool_call_id,
                name=name,
                created_at=created,
                updated_at=created,
                turn_index=self.turn_index,
            )
            self.tool_lifecycle[tool_call_id] = entry

        payload_dict = dict(payload)
        is_expected = self.expected_tool_call_id == tool_call_id
        lifecycle_status = "completed_valid"
        stale_reason: str | None = None
        applied = False

        if entry.status == "canceled":
            lifecycle_status = "completed_stale"
            stale_reason = entry.stale_reason or "tool_canceled"
        elif not is_expected:
            lifecycle_status = "completed_stale"
            stale_reason = "unexpected_tool_completion"
        else:
            self.expected_tool_call_id = None
            self.pending_tool_name = None
            applied = True

        entry.status = lifecycle_status
        entry.updated_at = created
        if booking_key:
            entry.idempotency_key = booking_key
        entry.stale_reason = stale_reason

        snapshot = {
            "tool_call_id": tool_call_id,
            "name": name,
            "payload": payload_dict,
            "lifecycle_status": lifecycle_status,
            "applied": applied,
            "stale_reason": stale_reason,
        }
        self.tool_results.append(snapshot)

        if lifecycle_status == "completed_stale":
            return {
                "status": lifecycle_status,
                "applied": False,
                "stale_reason": stale_reason,
                "entry": entry,
            }

        if (
            name == "book_appointment"
            and payload_dict.get("success")
            and str(payload_dict.get("status") or "").lower() in {"requested", "confirmed"}
        ):
            self.active_intent = "booking"
            self._transition(
                "booking_saved",
                reason="booking_saved",
                created_at=created,
                tool_call_id=tool_call_id,
                tool_name=name,
            )
            if booking_key:
                self.cache_booking_result(booking_key, payload_dict)
            booking_id = str(payload_dict.get("booking_id") or "").strip()
            if booking_id:
                self.successful_booking_ids.append(booking_id)
        elif name == "transfer_to_human" and payload_dict.get("success"):
            self.active_intent = "transfer"
            self._transition(
                "handoff_requested",
                reason="transfer_completed",
                created_at=created,
                tool_call_id=tool_call_id,
                tool_name=name,
            )
        elif self.conversation_state == "tool_pending":
            self._transition(
                "active",
                reason="tool_completed_without_state_change",
                created_at=created,
                tool_call_id=tool_call_id,
                tool_name=name,
            )

        return {
            "status": lifecycle_status,
            "applied": applied,
            "stale_reason": None,
            "entry": entry,
        }

    def request_end_call(self, *, created_at: float | None = None, reason: str) -> None:
        self.end_call_requested = True
        self._transition(
            "call_end_requested",
            reason=reason,
            created_at=created_at,
        )

    def has_recent_farewell(self, *, within_seconds: int = 15) -> bool:
        if self.last_farewell_at is None:
            return False
        return (time.time() - self.last_farewell_at) <= within_seconds

    def render_runtime_guidance(self) -> str:
        language_line = (
            "Antworte standardmaessig in natuerlichem Berner Schweizerdeutsch."
            if self.reply_language == "bernese_swiss_german"
            else "Der Anrufer bevorzugt Hochdeutsch. Antworte ab jetzt in klarem Hochdeutsch."
        )
        lines = [language_line]
        if self.active_intent == "booking":
            lines.append(
                "Halte die Reihenfolge fuer Termin- und Rueckrufaufnahme strikt ein: Name, Rueckrufnummer, Fahrzeug oder Modell, Service oder Problem, Tag oder Zeit. Frage nie zwei Pflichtpunkte gleichzeitig."
            )
        if self.caller_number_available:
            lines.append(
                f"Es ist eine aktuelle Anrufernummer verfuegbar. Wenn die Rueckrufnummer fehlt, verwende exakt diese Frage: {CALLER_NUMBER_PROMPT}"
            )
        if self.clear_negative_after_closing:
            lines.append(
                "Der Anrufer hat die Abschlussfrage klar verneint. Verabschiede dich jetzt kurz und rufe danach end_call auf."
            )
        if self.new_intent_after_closing:
            lines.append(
                "Nach der Abschlussfrage kam ein neues Anliegen. Verabschiede dich nicht. Bearbeite das neue Anliegen vollstaendig."
            )
        if self.successful_booking_ids:
            lines.append(
                "Mindestens ein Terminwunsch wurde bereits erfolgreich per Tool aufgenommen. Beende den Anruf aber trotzdem nur nach echter Verneinung auf die Abschlussfrage."
            )
        return "\n".join(f"- {line}" for line in lines)

    def can_end_call(self, outcome: str) -> tuple[bool, str | None]:
        if outcome == "termin_gebucht" and not self.successful_booking_ids:
            return (
                False,
                "Du darfst outcome=termin_gebucht nur verwenden, wenn book_appointment bereits erfolgreich war.",
            )
        if not self.clear_negative_after_closing:
            return (
                False,
                f'Sage zuerst genau "{CLOSING_PROMPT}", warte auf eine klare Verneinung, und beende erst danach den Anruf.',
            )
        if not self.has_recent_farewell(within_seconds=20):
            return (
                False,
                "Verabschiede dich jetzt kurz und rufe direkt danach end_call auf.",
            )
        return True, None
