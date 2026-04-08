from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_GEMINI_MODEL = "models/gemini-3.1-flash-live-preview"
DEFAULT_GEMINI_VOICE = "Aoede"
DEFAULT_GEMINI_API_VERSION = "v1beta"
DEFAULT_GEMINI_SILENCE_DURATION_MS = 420
DEFAULT_GEMINI_START_SENSITIVITY = "low"
DEFAULT_GEMINI_END_SENSITIVITY = "high"


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _parse_float(value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        return float(value.strip())
    except ValueError:
        return default


def load_env_files(project_root: Path) -> None:
    for candidate in (project_root / ".env.local", project_root / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)


@dataclass(slots=True)
class AppSettings:
    app_env: str = "local"
    log_level: str = "INFO"

    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_worker_host: str = ""
    livekit_worker_port: int = 18081
    livekit_sip_host: str = ""
    livekit_sip_auth_username: str = ""
    livekit_sip_auth_password: str = ""

    google_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_voice: str = DEFAULT_GEMINI_VOICE
    gemini_api_version: str = DEFAULT_GEMINI_API_VERSION
    gemini_temperature: float = 0.35
    gemini_silence_duration_ms: int = DEFAULT_GEMINI_SILENCE_DURATION_MS
    gemini_start_sensitivity: str = DEFAULT_GEMINI_START_SENSITIVITY
    gemini_end_sensitivity: str = DEFAULT_GEMINI_END_SENSITIVITY
    google_search_enabled: bool = True

    twilio_auth_token: str = ""
    twilio_number: str = ""
    twilio_validate_signature: bool = True
    twiml_http_host: str = "127.0.0.1"
    twiml_http_port: int = 18082

    n8n_enabled: bool = True
    n8n_base_url: str = "http://127.0.0.1:5678/webhook"
    n8n_timeout_seconds: float = 8.0
    n8n_timeout_check_availability_seconds: float = 8.0
    n8n_timeout_book_appointment_seconds: float = 12.0
    n8n_timeout_transfer_to_human_seconds: float = 5.0
    n8n_timeout_end_call_seconds: float = 5.0
    n8n_retry_attempts_default: int = 0
    n8n_retry_attempts_check_availability: int = 1
    n8n_retry_attempts_book_appointment: int = 2
    n8n_retry_attempts_transfer_to_human: int = 1
    n8n_retry_attempts_end_call: int = 0
    n8n_retry_backoff_seconds: float = 1.0

    deepgram_api_key: str = ""
    deepgram_model: str = "nova-3"
    deepgram_language: str = "de-CH"
    deepgram_timeout_seconds: float = 45.0
    deepgram_enabled: bool = True

    garage_config_path: str = ""
    default_garage_id: str = "example-garage"

    artifacts_root: str = "./artifacts"
    call_reports_path: str = "./artifacts/reports"
    recordings_path: str = "./artifacts/recordings"
    analysis_path: str = "./artifacts/analysis"
    delete_room_on_end_call: bool = True

    @classmethod
    def from_env(cls, project_root: Path) -> AppSettings:
        load_env_files(project_root)

        google_api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY", "")
        if google_api_key and not os.getenv("GOOGLE_API_KEY"):
            os.environ["GOOGLE_API_KEY"] = google_api_key

        livekit_url = os.getenv("LIVEKIT_URL", "")
        livekit_api_key = os.getenv("LIVEKIT_API_KEY", "")
        livekit_api_secret = os.getenv("LIVEKIT_API_SECRET", "")
        if livekit_url:
            os.environ["LIVEKIT_URL"] = livekit_url
        if livekit_api_key:
            os.environ["LIVEKIT_API_KEY"] = livekit_api_key
        if livekit_api_secret:
            os.environ["LIVEKIT_API_SECRET"] = livekit_api_secret

        return cls(
            app_env=os.getenv("APP_ENV", "local"),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            livekit_url=livekit_url,
            livekit_api_key=livekit_api_key,
            livekit_api_secret=livekit_api_secret,
            livekit_worker_host=os.getenv("LIVEKIT_WORKER_HOST", ""),
            livekit_worker_port=_parse_int(os.getenv("LIVEKIT_WORKER_PORT"), 18081),
            livekit_sip_host=os.getenv("LIVEKIT_SIP_HOST", ""),
            livekit_sip_auth_username=os.getenv("LIVEKIT_SIP_AUTH_USERNAME", ""),
            livekit_sip_auth_password=os.getenv("LIVEKIT_SIP_AUTH_PASSWORD", ""),
            google_api_key=google_api_key,
            gemini_model=os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
            gemini_voice=os.getenv("GEMINI_VOICE", DEFAULT_GEMINI_VOICE),
            gemini_api_version=os.getenv("GEMINI_API_VERSION", DEFAULT_GEMINI_API_VERSION),
            gemini_temperature=float(os.getenv("GEMINI_TEMPERATURE", "0.35")),
            gemini_silence_duration_ms=int(
                os.getenv("GEMINI_SILENCE_DURATION_MS", str(DEFAULT_GEMINI_SILENCE_DURATION_MS))
            ),
            gemini_start_sensitivity=os.getenv(
                "GEMINI_START_SENSITIVITY",
                DEFAULT_GEMINI_START_SENSITIVITY,
            ),
            gemini_end_sensitivity=os.getenv(
                "GEMINI_END_SENSITIVITY",
                DEFAULT_GEMINI_END_SENSITIVITY,
            ),
            google_search_enabled=_parse_bool(os.getenv("GOOGLE_SEARCH_ENABLED"), True),
            twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
            twilio_number=os.getenv("TWILIO_NUMBER", ""),
            twilio_validate_signature=_parse_bool(
                os.getenv("TWILIO_VALIDATE_SIGNATURE"),
                True,
            ),
            twiml_http_host=os.getenv("TWIML_HTTP_HOST", "127.0.0.1"),
            twiml_http_port=_parse_int(os.getenv("TWIML_HTTP_PORT"), 18082),
            n8n_enabled=_parse_bool(os.getenv("N8N_ENABLED"), True),
            n8n_base_url=os.getenv("N8N_BASE_URL", "http://127.0.0.1:5678/webhook").rstrip("/"),
            n8n_timeout_seconds=_parse_float(os.getenv("N8N_TIMEOUT_SECONDS"), 8.0),
            n8n_timeout_check_availability_seconds=_parse_float(
                os.getenv("N8N_TIMEOUT_CHECK_AVAILABILITY_SECONDS"),
                _parse_float(os.getenv("N8N_TIMEOUT_SECONDS"), 8.0),
            ),
            n8n_timeout_book_appointment_seconds=_parse_float(
                os.getenv("N8N_TIMEOUT_BOOK_APPOINTMENT_SECONDS"),
                12.0,
            ),
            n8n_timeout_transfer_to_human_seconds=_parse_float(
                os.getenv("N8N_TIMEOUT_TRANSFER_TO_HUMAN_SECONDS"),
                5.0,
            ),
            n8n_timeout_end_call_seconds=_parse_float(
                os.getenv("N8N_TIMEOUT_END_CALL_SECONDS"),
                5.0,
            ),
            n8n_retry_attempts_default=_parse_int(os.getenv("N8N_RETRY_ATTEMPTS_DEFAULT"), 0),
            n8n_retry_attempts_check_availability=_parse_int(
                os.getenv("N8N_RETRY_ATTEMPTS_CHECK_AVAILABILITY"),
                1,
            ),
            n8n_retry_attempts_book_appointment=_parse_int(
                os.getenv("N8N_RETRY_ATTEMPTS_BOOK_APPOINTMENT"),
                2,
            ),
            n8n_retry_attempts_transfer_to_human=_parse_int(
                os.getenv("N8N_RETRY_ATTEMPTS_TRANSFER_TO_HUMAN"),
                1,
            ),
            n8n_retry_attempts_end_call=_parse_int(
                os.getenv("N8N_RETRY_ATTEMPTS_END_CALL"),
                0,
            ),
            n8n_retry_backoff_seconds=_parse_float(
                os.getenv("N8N_RETRY_BACKOFF_SECONDS"),
                1.0,
            ),
            deepgram_api_key=os.getenv("DEEPGRAM_API_KEY", ""),
            deepgram_model=os.getenv("DEEPGRAM_MODEL", "nova-3"),
            deepgram_language=os.getenv("DEEPGRAM_LANGUAGE", "de-CH"),
            deepgram_timeout_seconds=float(os.getenv("DEEPGRAM_TIMEOUT_SECONDS", "45")),
            deepgram_enabled=_parse_bool(os.getenv("DEEPGRAM_ENABLED"), True),
            garage_config_path=os.getenv("GARAGE_CONFIG_PATH", ""),
            default_garage_id=os.getenv("DEFAULT_GARAGE_ID", "example-garage"),
            artifacts_root=os.getenv("ARTIFACTS_ROOT", "./artifacts"),
            call_reports_path=os.getenv("CALL_REPORTS_PATH", "./artifacts/reports"),
            recordings_path=os.getenv("RECORDINGS_PATH", "./artifacts/recordings"),
            analysis_path=os.getenv("ANALYSIS_PATH", "./artifacts/analysis"),
            delete_room_on_end_call=_parse_bool(os.getenv("DELETE_ROOM_ON_END_CALL"), True),
        )

    def resolve_path(self, path_value: str) -> Path:
        path = Path(path_value)
        if path.is_absolute():
            return path
        return (Path.cwd() / path).resolve()

    @property
    def reports_dir(self) -> Path:
        return self.resolve_path(self.call_reports_path)

    @property
    def recordings_dir(self) -> Path:
        return self.resolve_path(self.recordings_path)

    @property
    def analysis_dir(self) -> Path:
        return self.resolve_path(self.analysis_path)

    def ensure_artifact_dirs(self) -> None:
        for path in (self.reports_dir, self.recordings_dir, self.analysis_dir):
            path.mkdir(parents=True, exist_ok=True)
