# Voice AI LiveKit Rebuild Public

Sanitized public blueprint of a LiveKit-based inbound voice agent. This repo keeps the runtime architecture, tool orchestration, and deployment shape, but removes production secrets, live identifiers, real phone numbers, private endpoints, and rollout-specific infrastructure state.

## Goals

- answer in natural Bernese Swiss German by default
- understand both High German and Swiss German
- keep the tool contract stable with `check_availability`, `book_appointment`, `transfer_to_human`, `end_call`
- move critical call logic into server-side policy instead of trusting prompting alone
- generate call artifacts and optional Deepgram post-call analysis

## Public repo scope

- No production API keys, tokens, auth secrets, or webhook secrets are included.
- No live Twilio SIDs, LiveKit IDs, public webhook URLs, VPS IPs, or real routing identifiers are included.
- Business data and deployment examples are redacted to placeholders so another engineer can understand the design without gaining operational access.

## Documentation

- [Architecture Deep Dive](docs/ARCHITECTURE_DEEP_DIVE.md)
- [Deployment Blueprint](docs/DEPLOYMENT_BLUEPRINT.md)

## Local setup

```powershell
uv sync --extra dev
Copy-Item .env.example .env.local
uv run pytest
uv run python -m voice_ai_livekit_rebuild dev
```

The worker health endpoint defaults to `LIVEKIT_WORKER_PORT=18081` so it does not collide with older agents on `8081`.
The agent dispatch name defaults to `voice-ai-livekit-rebuild`; set `LIVEKIT_AGENT_NAME` for isolated stacks so LiveKit does not dispatch calls into the wrong worker pool.
For supervised phone testing, keep the worker on an isolated port and route the Twilio number through a dedicated SIP trunk instead of any legacy bridge.

For quick terminal validation:

```powershell
uv run python -m voice_ai_livekit_rebuild console
```

## Key files

- `src/voice_ai_livekit_rebuild/agent.py` - LiveKit agent entrypoint and tools
- `src/voice_ai_livekit_rebuild/policy.py` - booking and closing guardrails
- `src/voice_ai_livekit_rebuild/n8n.py` - webhook bridge to the existing n8n layer
- `src/voice_ai_livekit_rebuild/reporting.py` - call artifacts and Deepgram analysis
- `src/voice_ai_livekit_rebuild/runtime.py` - per-tool timeouts, backend tracing, and SIP transfer runtime
- `src/voice_ai_livekit_rebuild/twiml_web.py` - Twilio-facing TwiML webhook that routes the public number into LiveKit SIP
- `src/voice_ai_livekit_rebuild/prompts/garage_system_prompt.md` - sample voice prompt

## Tests

```powershell
uv run pytest
uv run ruff check .
```
