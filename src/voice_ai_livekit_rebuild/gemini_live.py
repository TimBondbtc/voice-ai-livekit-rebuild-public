from __future__ import annotations

from typing import Any

from google.genai import types


def enqueue_initial_user_turn(session: Any, text: str) -> bool:
    normalized = text.strip()
    if not normalized:
        return False

    sender = getattr(session, "_send_client_event", None)
    if not callable(sender):
        return False

    pending_generation = getattr(session, "_pending_generation_fut", None)
    if pending_generation is not None and not pending_generation.done():
        return False

    current_generation = getattr(session, "_current_generation", None)
    if current_generation is not None and not getattr(current_generation, "_done", True):
        return False

    sender(types.LiveClientRealtimeInput(text=normalized))
    return True
