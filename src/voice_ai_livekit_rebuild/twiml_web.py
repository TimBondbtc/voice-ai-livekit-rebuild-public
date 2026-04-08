from __future__ import annotations

import json
import logging
from pathlib import Path
from xml.sax.saxutils import escape

from aiohttp import web
from twilio.request_validator import RequestValidator

from .config import AppSettings, load_env_files

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_env_files(PROJECT_ROOT)
logger = logging.getLogger("voice-ai-livekit-rebuild.twiml")


def build_twiml(
    *,
    phone_number: str,
    sip_host: str,
    auth_username: str,
    auth_password: str,
    action_url: str = "",
) -> str:
    auth_attrs = ""
    if auth_username and auth_password:
        auth_attrs = (
            f' username="{escape(auth_username)}"'
            f' password="{escape(auth_password)}"'
        )

    dial_attrs = ""
    if action_url:
        dial_attrs = f' action="{escape(action_url)}" method="POST"'

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Dial{dial_attrs}><Sip{auth_attrs}>"
        f"sip:{escape(phone_number)}@{escape(sip_host)};transport=tcp"
        "</Sip></Dial></Response>"
    )


def _public_request_url(request: web.Request) -> str:
    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("Host", request.host)
    prefix = request.headers.get("X-Forwarded-Prefix", "").rstrip("/")
    path_qs = request.rel_url.path_qs
    if prefix:
        path_qs = f"{prefix}{path_qs}"
    return f"{proto}://{host}{path_qs}"


def _public_route_url(request: web.Request, route_path: str) -> str:
    base_url = _public_request_url(request).split("?", 1)[0]
    current_path = request.rel_url.path
    if current_path.endswith(route_path):
        return base_url
    if current_path.endswith("/twiml"):
        return f"{base_url[:-len('/twiml')]}{route_path}"
    return f"{base_url.rstrip('/')}{route_path}"


async def _validate_twilio_request(request: web.Request, settings: AppSettings) -> bool:
    if not settings.twilio_validate_signature:
        return True
    if not settings.twilio_auth_token:
        logger.error("twilio signature validation enabled but TWILIO_AUTH_TOKEN missing")
        return False

    signature = request.headers.get("X-Twilio-Signature", "")
    if not signature:
        return False

    data = await request.post()
    validator = RequestValidator(settings.twilio_auth_token)
    is_valid = validator.validate(_public_request_url(request), dict(data), signature)
    request["twilio_form_data"] = data
    return bool(is_valid)


async def twiml_handler(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    if not settings.livekit_sip_host:
        logger.error("twiml request rejected because sip settings are incomplete")
        return web.Response(status=503, text="SIP settings are not configured")

    is_valid = await _validate_twilio_request(request, settings)
    form_data = request.get("twilio_form_data") or await request.post()
    call_sid = str(form_data.get("CallSid") or "")
    from_number = str(form_data.get("From") or "")
    to_number = str(form_data.get("To") or settings.twilio_number)
    action_url = _public_route_url(request, "/dial-action")

    logger.info(
        "twilio inbound request call_sid=%s from=%s to=%s validated=%s action_url=%s",
        call_sid,
        from_number,
        to_number,
        is_valid,
        action_url,
    )
    if not is_valid:
        return web.Response(status=403, text="Invalid Twilio signature")

    body = build_twiml(
        phone_number=to_number,
        sip_host=settings.livekit_sip_host,
        auth_username=settings.livekit_sip_auth_username,
        auth_password=settings.livekit_sip_auth_password,
        action_url=action_url,
    )
    return web.Response(text=body, content_type="application/xml")


async def dial_action_handler(request: web.Request) -> web.Response:
    form_data = await request.post()
    payload = {key: str(value) for key, value in form_data.items()}
    logger.warning(
        "twilio dial action payload=%s",
        json.dumps(payload, ensure_ascii=True, sort_keys=True),
    )
    return web.Response(text='<?xml version="1.0" encoding="UTF-8"?><Response></Response>', content_type="application/xml")


async def health_handler(_: web.Request) -> web.Response:
    return web.json_response({"ok": True})


def create_app(settings: AppSettings) -> web.Application:
    app = web.Application()
    app["settings"] = settings
    app.router.add_get("/health", health_handler)
    app.router.add_post("/twiml", twiml_handler)
    app.router.add_get("/twiml", twiml_handler)
    app.router.add_post("/dial-action", dial_action_handler)
    app.router.add_get("/dial-action", dial_action_handler)
    return app


def main() -> None:
    settings = AppSettings.from_env(PROJECT_ROOT)
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    app = create_app(settings)
    web.run_app(app, host=settings.twiml_http_host, port=settings.twiml_http_port)


if __name__ == "__main__":
    main()
