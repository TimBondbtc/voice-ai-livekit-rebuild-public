from voice_ai_livekit_rebuild.config import AppSettings


def test_worker_port_defaults_to_isolated_health_port(monkeypatch, tmp_path) -> None:
    for key in (
        "LIVEKIT_WORKER_PORT",
        "GEMINI_MODEL",
        "GEMINI_VOICE",
        "GEMINI_API_VERSION",
        "GEMINI_SILENCE_DURATION_MS",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = AppSettings.from_env(tmp_path)
    assert settings.livekit_worker_port == 18081
    assert settings.gemini_model == "models/gemini-3.1-flash-live-preview"
    assert settings.gemini_voice == "Aoede"
    assert settings.gemini_api_version == "v1beta"
    assert settings.gemini_silence_duration_ms == 420
    assert settings.gemini_start_sensitivity == "low"
    assert settings.gemini_end_sensitivity == "high"


def test_worker_port_reads_env_override(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LIVEKIT_WORKER_PORT", "19090")
    monkeypatch.setenv("GEMINI_SILENCE_DURATION_MS", "420")
    monkeypatch.setenv("GEMINI_START_SENSITIVITY", "low")
    monkeypatch.setenv("GEMINI_END_SENSITIVITY", "high")
    settings = AppSettings.from_env(tmp_path)
    assert settings.livekit_worker_port == 19090
    assert settings.gemini_silence_duration_ms == 420
    assert settings.gemini_start_sensitivity == "low"
    assert settings.gemini_end_sensitivity == "high"
