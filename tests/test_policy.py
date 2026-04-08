from voice_ai_livekit_rebuild.policy import (
    CALLER_NUMBER_PROMPT,
    CallState,
    build_missing_field_guidance,
    is_valid_name,
    looks_like_closing_prompt,
    looks_like_farewell,
    next_missing_field,
)


def test_placeholder_name_is_rejected() -> None:
    assert not is_valid_name("Kunde")
    assert not is_valid_name("Anrufer")
    assert is_valid_name("Max Muster")


def test_exact_current_number_prompt_is_used() -> None:
    guidance = build_missing_field_guidance("phone_number", caller_number_available=True)
    assert CALLER_NUMBER_PROMPT in guidance


def test_booking_next_missing_field_respects_intake_order() -> None:
    args = {
        "client_name": "Max Muster",
        "phone_number": "current",
        "vehicle_info": "",
        "service_type": "wartung",
        "datetime": "morgen am Vormittag",
    }
    assert next_missing_field(args, caller_number_available=True) == "vehicle_info"


def test_closing_logic_reopens_on_new_intent() -> None:
    state = CallState()
    state.note_assistant_message("Benoetigen Sie sonst noch etwas?")
    state.note_user_message("Ja, ich brauche noch einen Reifenwechsel.")
    assert state.new_intent_after_closing is True
    assert state.clear_negative_after_closing is False


def test_closing_prompt_detection_accepts_small_variant() -> None:
    state = CallState()
    state.note_assistant_message("Benoetige Sie sonst noch etwas?")
    assert state.awaiting_closing_reply is True
    assert looks_like_closing_prompt("Benoetige Sie sonst noch etwas?") is True


def test_booking_intent_detects_callback_variant() -> None:
    state = CallState()
    state.note_user_message("Ich brauche einen Rueckruf.")
    assert state.active_intent == "booking"


def test_end_call_requires_successful_booking_for_booking_outcome() -> None:
    state = CallState(clear_negative_after_closing=True)
    allowed, guidance = state.can_end_call("termin_gebucht")
    assert allowed is False
    assert guidance is not None


def test_end_call_requires_recent_farewell() -> None:
    state = CallState(clear_negative_after_closing=True)
    allowed, guidance = state.can_end_call("info_gegeben")
    assert allowed is False
    assert guidance is not None

    state.note_assistant_message("Uf Widerluege und merci für Ihre Aalüt.")
    allowed, guidance = state.can_end_call("info_gegeben")
    assert allowed is True
    assert guidance is None


def test_farewell_detects_swiss_german_variants() -> None:
    assert looks_like_farewell("Uf Widerluege und merci für Ihre Aalüt.")
    assert looks_like_farewell("Uf Wiederlose.")
    assert looks_like_farewell("Auf Wiederhören und danke.")
    assert looks_like_farewell("Tschüss!")
    assert not looks_like_farewell("Grüessech, wie kann i hälfe?")
