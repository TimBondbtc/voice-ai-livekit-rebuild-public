# Deployment Blueprint

## Goal

This document explains how to deploy the system safely without inheriting any of the private deployment details from the original environment.

Everything in this file is expressed as a pattern, not as a live environment.

## Recommended Topology

Use an isolated stack per environment or per phone number group:

- one application root
- one worker service
- one TwiML gateway service
- one nginx route
- one LiveKit inbound trunk
- one LiveKit dispatch rule
- one worker agent name

Do not test a new runtime by partially editing the active production stack in place.

## Deployment Components

### Worker service

The worker process:

- connects to LiveKit
- hosts the realtime Gemini agent
- executes tools
- writes call artifacts

It should not be exposed directly to the public internet. Keep it behind private networking or localhost-only health checks.

### TwiML gateway

The TwiML gateway:

- receives Twilio webhooks
- validates signature
- returns a SIP dial instruction to LiveKit

It should be a separate service so that Twilio ingress stays small and auditable.

### Reverse proxy

The reverse proxy:

- terminates TLS
- forwards the public TwiML route
- preserves forwarded headers used in signature validation

Avoid mixing multiple unrelated agents behind the same route without explicit prefixes.

## Environment Variables

Required secret-bearing values:

- `LIVEKIT_URL`
- `LIVEKIT_API_KEY`
- `LIVEKIT_API_SECRET`
- `GOOGLE_API_KEY`
- `TWILIO_AUTH_TOKEN`
- `DEEPGRAM_API_KEY`

Required non-secret configuration values:

- `LIVEKIT_AGENT_NAME`
- `LIVEKIT_SIP_HOST`
- `LIVEKIT_WORKER_PORT`
- `TWIML_HTTP_PORT`
- `TWILIO_NUMBER`
- `DEFAULT_GARAGE_ID`
- artifact paths

Best practice:

- keep secrets in a secret manager or encrypted deployment environment
- keep non-secrets in a versioned env example
- never commit real env files

## Twilio Setup Pattern

1. Buy or port a Twilio number.
2. Point the number Voice URL to your public TwiML route.
3. Use `POST`.
4. Enable signature validation in the application.
5. Test the route with both valid and invalid signatures.

The public repo includes `scripts/configure_twilio_number.py` as an example for updating the Twilio Voice URL programmatically. It still requires user-supplied credentials at execution time.

## LiveKit Setup Pattern

1. Create an inbound SIP trunk for the Twilio number.
2. Create a dispatch rule for that trunk.
3. Assign a room prefix for observability.
4. Attach the worker agent name to the dispatch rule.
5. Keep each isolated test stack on its own agent name.

The public repo includes `scripts/configure_livekit_cutover.py` as an example automation entrypoint.

## Artifact Layout

A simple and safe layout looks like this:

```text
/srv/voice-ai-livekit-public/
  current/
  releases/
  shared/
    config/
    logs/
    recordings/
    analysis/
    run/
```

Why this layout helps:

- `current` lets you roll releases forward or back without editing service units
- `shared/config` keeps environment files outside the release bundle
- `shared/logs` and other artifacts survive deploys

## Service Isolation

The repo includes example systemd units for:

- the worker
- the TwiML gateway

Keep them separate because they fail differently:

- worker failures affect model execution
- gateway failures affect ingress and call setup

Separate services make restarts, logs, and alerting much cleaner.

## Security Checklist

Before making any deployment public-facing:

1. Confirm no real secret values exist in the repository.
2. Confirm `.env` and `.env.local` are ignored.
3. Confirm Twilio signature validation is enabled.
4. Confirm health endpoints are not confused with public control endpoints.
5. Confirm LiveKit dispatch points only to the intended agent name.
6. Confirm artifact directories do not expose public indexes.
7. Confirm logs do not print auth tokens or API keys.

## Verification Checklist

After deployment:

1. Check worker service health.
2. Check TwiML gateway health.
3. Send an invalid unsigned webhook and confirm rejection.
4. Place a supervised test call.
5. Confirm the room is created under the expected prefix.
6. Confirm tool lifecycle events appear in the report bundle.
7. Confirm the final call bundle is reconstructable end to end.

## What Not To Publish

Do not publish:

- real phone numbers you still operate
- real account SIDs or dispatch IDs
- public webhook domains tied to production
- VPS IP addresses
- screenshots of cloud dashboards with identifiers
- copied `.env` files

The safest way to publish a system like this is exactly what this repository does:

- fresh repository history
- placeholder identifiers
- explicit example config
- detailed architecture docs
