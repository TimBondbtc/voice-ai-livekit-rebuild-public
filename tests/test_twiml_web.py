from voice_ai_livekit_rebuild.twiml_web import build_twiml


def test_build_twiml_contains_sip_destination_and_auth() -> None:
    payload = build_twiml(
        phone_number="+41000000000",
        sip_host="your-project.sip.livekit.cloud",
        auth_username="user123",
        auth_password="pass456",
        action_url="https://example.com/dial-action",
    )
    assert '<Dial action="https://example.com/dial-action" method="POST">' in payload
    assert 'username="user123"' in payload
    assert 'password="pass456"' in payload
    assert "sip:+41000000000@your-project.sip.livekit.cloud;transport=tcp" in payload


def test_build_twiml_omits_auth_when_credentials_missing() -> None:
    payload = build_twiml(
        phone_number="+41000000000",
        sip_host="your-project.sip.livekit.cloud",
        auth_username="",
        auth_password="",
    )
    assert 'username="' not in payload
    assert 'password="' not in payload
    assert "sip:+41000000000@your-project.sip.livekit.cloud;transport=tcp" in payload
