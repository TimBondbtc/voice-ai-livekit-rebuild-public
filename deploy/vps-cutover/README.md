# Example Isolated Stack

This directory defines a public-safe example of an isolated deployment stack. It shows the shape of the deployment without exposing any live infrastructure identifiers.

## Target topology

- app root: `/srv/voice-ai-livekit-public`
- worker service: `voice-ai-livekit-public.service`
- TwiML service: `voice-ai-livekit-public-twiml.service`
- worker port: `18181`
- TwiML port: `18182`
- nginx route: `/voice-agent/`
- LiveKit agent name: `voice-ai-livekit-public`
- LiveKit room prefix: `call-public-`

## Files

- `voice-ai-livekit-rebuild-cutover.env.example`
- `systemd/voice-ai-livekit-rebuild-cutover.service`
- `systemd/voice-ai-livekit-rebuild-cutover-twiml.service`
- `nginx/voice-livekit-rebuild-cutover.conf`

## Routing automation

- `scripts/configure_livekit_cutover.py` updates or creates the LiveKit inbound trunk and dispatch rule for an isolated phone number.
- `scripts/configure_twilio_number.py` updates the Twilio phone number Voice URL to the public-facing TwiML route.

## Required external values

- Twilio number: `+41 00 000 00 00`
- Twilio Voice URL: `https://voice.example.com/voice-agent/twiml`
- LiveKit trunk name: `Public Voice Agent Inbound`
- LiveKit dispatch rule name: `Public Voice Agent Dispatch`
