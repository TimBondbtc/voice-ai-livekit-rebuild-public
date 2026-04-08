from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import aiohttp

logger = logging.getLogger("voice-ai-livekit-rebuild.n8n")


def _normalize_booking_value(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def build_booking_idempotency_key(args: dict[str, Any], metadata: dict[str, Any]) -> str:
    canonical = {
        "garage_id": _normalize_booking_value(metadata.get("garage_id")),
        "client_name": _normalize_booking_value(args.get("client_name")),
        "phone_number": _normalize_booking_value(args.get("phone_number")),
        "datetime": _normalize_booking_value(args.get("datetime")),
        "service_type": _normalize_booking_value(args.get("service_type")),
        "vehicle_info": _normalize_booking_value(args.get("vehicle_info")),
    }
    encoded = json.dumps(canonical, ensure_ascii=True, sort_keys=True).encode("utf-8")
    return f"book-{hashlib.sha256(encoded).hexdigest()[:16]}"


@dataclass(slots=True)
class N8NClient:
    base_url: str
    timeout_seconds: float
    enabled: bool = True
    timeout_by_function: dict[str, float] = field(default_factory=dict)
    retry_attempts_default: int = 0
    retry_attempts_by_function: dict[str, int] = field(default_factory=dict)
    retry_backoff_seconds: float = 1.0
    session: aiohttp.ClientSession | None = None

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
            self.session = None

    async def call(
        self,
        function_name: str,
        *,
        args: dict[str, Any],
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        if not self.enabled:
            return self._fallback(function_name=function_name, args=args, metadata=metadata)

        if self.session is None:
            self.session = aiohttp.ClientSession()

        url = f"{self.base_url.rstrip('/')}/{function_name}"
        payload = {"args": args, "metadata": metadata}
        timeout_seconds = self.timeout_by_function.get(function_name, self.timeout_seconds)
        retry_attempts = self.retry_attempts_by_function.get(
            function_name,
            self.retry_attempts_default,
        )
        last_failure: dict[str, Any] | None = None
        request_debug: dict[str, Any] = {
            "url": url,
            "function_name": function_name,
            "backend_request_id": metadata.get("backend_request_id", ""),
            "timeout_seconds": timeout_seconds,
            "retry_attempts": retry_attempts,
            "idempotency_key": metadata.get("idempotency_key", ""),
            "attempts": [],
        }

        for attempt in range(1, retry_attempts + 2):
            timeout = aiohttp.ClientTimeout(total=timeout_seconds)
            try:
                logger.info(
                    "calling n8n tool",
                    extra={
                        "function_name": function_name,
                        "attempt": attempt,
                        "timeout_seconds": timeout_seconds,
                        "call_sid": metadata.get("call_sid", ""),
                        "session_id": metadata.get("session_id", ""),
                        "backend_request_id": metadata.get("backend_request_id", ""),
                        "idempotency_key": metadata.get("idempotency_key", ""),
                    },
                )
                async with self.session.post(url, json=payload, timeout=timeout) as response:
                    body = await response.json(content_type=None)
                    request_debug["attempts"].append(
                        {
                            "attempt": attempt,
                            "status_code": response.status,
                            "backend_request_id": metadata.get("backend_request_id", ""),
                        }
                    )
                    if response.status >= 500:
                        last_failure = {
                            "success": False,
                            "error": "n8n_http_error",
                            "status_code": response.status,
                            "details": body,
                            "_request_debug": request_debug,
                        }
                        if attempt <= retry_attempts:
                            await asyncio.sleep(self.retry_backoff_seconds * attempt)
                            continue
                    if response.status >= 400:
                        return {
                            "success": False,
                            "error": "n8n_http_error",
                            "status_code": response.status,
                            "details": body,
                            "spoken_guidance": "Sage kurz, dass das System gerade nicht sauber antwortet, und fuehre das Gespraech normal weiter.",
                            "_request_debug": request_debug,
                        }
                    logger.info(
                        "n8n tool succeeded",
                        extra={
                            "function_name": function_name,
                            "attempt": attempt,
                            "status_code": response.status,
                            "call_sid": metadata.get("call_sid", ""),
                            "session_id": metadata.get("session_id", ""),
                            "backend_request_id": metadata.get("backend_request_id", ""),
                            "idempotency_key": metadata.get("idempotency_key", ""),
                        },
                    )
                    result = dict(body)
                    result["_request_debug"] = request_debug
                    return result
            except TimeoutError:
                last_failure = {
                    "success": False,
                    "error": "n8n_timeout",
                    "spoken_guidance": "Sage kurz, dass das System gerade langsam ist, und frage nur nach dem naechsten sinnvollen Punkt weiter.",
                    "_request_debug": request_debug,
                }
                request_debug["attempts"].append({"attempt": attempt, "error": "timeout"})
                logger.warning(
                    "n8n tool timed out",
                    extra={
                        "function_name": function_name,
                        "attempt": attempt,
                        "timeout_seconds": timeout_seconds,
                        "call_sid": metadata.get("call_sid", ""),
                        "session_id": metadata.get("session_id", ""),
                        "backend_request_id": metadata.get("backend_request_id", ""),
                        "idempotency_key": metadata.get("idempotency_key", ""),
                    },
                )
            except aiohttp.ClientError as exc:
                last_failure = {
                    "success": False,
                    "error": "n8n_unreachable",
                    "details": str(exc),
                    "spoken_guidance": "Sage kurz, dass das System gerade nicht erreichbar ist, ohne etwas zu erfinden.",
                    "_request_debug": request_debug,
                }
                request_debug["attempts"].append(
                    {"attempt": attempt, "error": "client_error", "details": str(exc)}
                )
                logger.warning(
                    "n8n tool unreachable",
                    extra={
                        "function_name": function_name,
                        "attempt": attempt,
                        "call_sid": metadata.get("call_sid", ""),
                        "session_id": metadata.get("session_id", ""),
                        "backend_request_id": metadata.get("backend_request_id", ""),
                        "idempotency_key": metadata.get("idempotency_key", ""),
                        "error": str(exc),
                    },
                )

            if attempt <= retry_attempts:
                await asyncio.sleep(self.retry_backoff_seconds * attempt)

        return last_failure or {
            "success": False,
            "error": "n8n_unknown_error",
            "spoken_guidance": "Sage kurz, dass das System gerade nicht sauber antwortet, und fuehre das Gespraech normal weiter.",
            "_request_debug": request_debug,
        }

    def _fallback(
        self,
        *,
        function_name: str,
        args: dict[str, Any],
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        if function_name == "check_availability":
            return {
                "success": True,
                "availability_mode": "manual_requested_only",
                "live_slot_check": False,
                "garage_id": metadata.get("garage_id", ""),
                "requested_date": args.get("date", ""),
                "requested_service_type": args.get("service_type", ""),
                "slots": [],
                "next_action": "collect_request",
                "message": "Exact workshop availability is not connected yet. Collect preferred day and time as a request.",
                "spoken_guidance": "Sage, dass du den Wunschtermin als Anfrage aufnehmen kannst, aber aktuell keinen live geprueften Fixtermin bestaetigen kannst.",
            }

        if function_name == "book_appointment":
            booking_id = f"PB-{int(datetime.now(tz=UTC).timestamp())}"
            return {
                "success": True,
                "booking_mode": "manual_requested_only",
                "booking_id": booking_id,
                "idempotency_key": metadata.get("idempotency_key", ""),
                "status": "requested",
                "confirmation": "Der Terminwunsch wurde aufgenommen und als Anfrage gespeichert.",
                "spoken_guidance": "Sage, dass der Terminwunsch aufgenommen und vorgemerkt wurde, aber nicht fix bestaetigt ist.",
                "request": {"booking_id": booking_id, **args},
            }

        if function_name == "transfer_to_human":
            transfer_numbers = metadata.get("transfer_numbers") or {}
            department = str(args.get("department") or "werkstatt")
            target_number = transfer_numbers.get(department) or transfer_numbers.get("werkstatt") or ""
            return {
                "success": bool(target_number),
                "department": department,
                "target_number": target_number,
                "reason": args.get("reason", ""),
            }

        if function_name == "end_call":
            return {
                "logged": True,
                "call_sid": metadata.get("call_sid", ""),
                "outcome": args.get("outcome", "unknown"),
                "call_duration_ms": metadata.get("call_duration_ms"),
            }

        return {
            "success": False,
            "error": "unknown_function_name",
            "function_name": function_name,
        }
