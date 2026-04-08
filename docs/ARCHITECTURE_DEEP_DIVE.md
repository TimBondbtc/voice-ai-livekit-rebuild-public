# Architecture Deep Dive

## Purpose

This repository is a public-safe reference implementation for a realtime inbound voice agent built on top of LiveKit, Gemini Live, Twilio SIP ingress, and a backend tool layer.

It is intentionally published without live credentials, real phone numbers, or operational identifiers. The goal is to let another engineer understand how the system works end to end without giving them access to the real deployment.

## System At A Glance

The runtime is split into five layers:

1. Telephony ingress
2. Session orchestration
3. Dialogue policy
4. Tool execution runtime
5. Reporting and post-call analysis

The high-level call path is:

1. A caller hits a Twilio number.
2. Twilio requests a TwiML webhook from `twiml_web.py`.
3. The TwiML response bridges the call into LiveKit SIP.
4. LiveKit dispatches the SIP participant into an agent room.
5. `agent.py` starts the realtime Gemini session.
6. `runtime.py` owns mutable state, tool execution, and event tracing.
7. Tools call the backend adapter in `n8n.py`.
8. `reporting.py` writes structured artifacts for replay and postmortems.

## Core Files

- `src/voice_ai_livekit_rebuild/agent.py`
  The LiveKit agent entrypoint. It registers the realtime tools, starts the model session, binds the SIP participant, and mediates model-to-runtime interaction.
- `src/voice_ai_livekit_rebuild/runtime.py`
  The main runtime boundary. This is where state ownership lives. The runtime decides whether a tool result is valid, stale, or canceled, and it is the only layer allowed to mutate call state.
- `src/voice_ai_livekit_rebuild/policy.py`
  Business guardrails and small state machine helpers. This module answers questions such as which booking field is missing next, whether the assistant is allowed to end the call, and how tool lifecycle should be recorded.
- `src/voice_ai_livekit_rebuild/n8n.py`
  Backend adapter. In the private deployment this talks to an existing automation layer. In public form it still shows the contract shape, retries, timeouts, and idempotency logic.
- `src/voice_ai_livekit_rebuild/twiml_web.py`
  Twilio-facing HTTP service. It validates the request signature, extracts the called number, and returns a SIP dial instruction into LiveKit.
- `src/voice_ai_livekit_rebuild/reporting.py`
  Writes replayable artifacts, tool events, transcripts, and optional Deepgram analysis metadata.

## Runtime Boundaries

### 1. Twilio boundary

Twilio should be treated as an untrusted ingress:

- validate `X-Twilio-Signature`
- trust request form data only after validation
- never embed secrets in the TwiML response
- keep the TwiML service small and deterministic

This is why `twiml_web.py` does very little. It does not run dialogue logic. It only validates the request and returns the SIP target.

### 2. LiveKit session boundary

LiveKit is responsible for rooming, SIP participant handling, transport, and interruption semantics. The application should not build a second ad hoc transport state machine on top of that.

The worker identifies itself with an agent name. That agent name is important operationally because dispatch rules target worker pools by name. In public form the repository uses placeholders, but the mechanism is the same:

- one Twilio number
- one LiveKit inbound trunk
- one dispatch rule
- one worker pool identified by agent name

### 3. Runtime state boundary

Only `CallRuntime` mutates session state.

That rule is important. It prevents the classic failure mode where:

- the model believes one thing
- tool payloads imply another thing
- transport state implies a third thing
- a controller layer tries to reconcile them after the fact

In this implementation:

- tools return data
- runtime validates and applies data
- policy helpers answer deterministic business questions
- the model is not allowed to become the source of truth for irreversible state

## Tool Model

The public repo keeps four tools:

- `check_availability`
- `book_appointment`
- `transfer_to_human`
- `end_call`

These are intentionally thin. The design principle is:

- validate args
- call backend
- normalize result
- mutate state only in runtime
- log every step

## Tool Lifecycle Guarding

The biggest source of realtime bugs in voice systems is stale tool completion after interruption.

Example bad path:

1. The assistant calls `book_appointment`.
2. The caller interrupts.
3. The conversation moves to a different intent.
4. The old backend request finishes late.
5. The late result mutates state anyway.

This repository avoids that class of bug by tracking tool lifecycle explicitly:

- `proposed`
- `started`
- `canceled`
- `completed_valid`
- `completed_stale`

The runtime stores `expected_tool_call_id`. A tool result is only allowed to mutate state if it matches the currently expected tool and the runtime still considers that result relevant.

That means deduplication alone is not enough. The runtime must also reject stale completions.

## Booking Safety

Booking is an irreversible business action. Two protections exist:

1. Backend idempotency
2. Runtime result validation

Backend idempotency prevents duplicate external side effects when the same booking request is retried.

Runtime result validation prevents a late or canceled booking result from silently rewriting the current call state after the conversation has moved on.

## Interruptions

Realtime voice systems must assume the user can interrupt at any moment.

This repository treats interruptions differently depending on tool type:

- `transfer_to_human` and `end_call` run with interruptions disallowed during the actual side effect path
- `book_appointment` is guarded by lifecycle and idempotency so it cannot silently apply stale results

The core idea is simple:

- reversible conversational turns can be interrupted
- irreversible side effects need stricter execution boundaries

## Closing Logic

Call closing is not delegated entirely to prompt wording.

The runtime and policy layers check:

- whether the booking state is already safe
- whether the assistant actually asked the closing question
- whether the caller clearly declined further help
- whether playout has completed before hangup

That last point matters. If you hang up before playout finishes, you get clipped goodbyes and racey endings. The agent therefore waits for playout before invoking the final hangup path.

## Prompt Philosophy

The system prompt is important, but not trusted as the only control layer.

This repository deliberately avoids:

- post-generation transcript policing
- regex-based speech censorship
- hidden workflow DSLs in tool responses
- mirrored controller state

The model should decide wording. The runtime should decide state transitions.

## Reporting And Replay

Every production voice system needs forensic visibility.

The reporting layer captures:

- session identifiers
- room name
- tool lifecycle events
- backend request identifiers
- state transitions
- transcript fragments
- outcome metadata

That makes it possible to rebuild a session timeline and answer concrete questions after a bad call:

- Did the model propose the wrong tool?
- Did the backend time out?
- Was a tool result stale?
- Did the assistant end the call before playout?
- Was a booking actually saved or only promised?

## Secrets Model

This public repository does not carry secrets.

Secrets must be injected only through environment variables or an external secret store at deploy time. That includes:

- LiveKit URL, API key, and API secret
- Google or Gemini API key
- Twilio auth token
- Deepgram API key
- any backend webhook auth material

Never commit `.env`, `.env.local`, cloud console exports, or platform screenshots into the repository.

## What Was Redacted For Public Release

The public mirror deliberately removes or replaces:

- real account SIDs and dispatch IDs
- real SIP domains
- real Twilio numbers
- real webhook URLs
- VPS hostnames and IPs
- rollout state snapshots
- customer-specific deployment identifiers

## How To Read The Code

If you are new to the repo, read in this order:

1. `README.md`
2. `src/voice_ai_livekit_rebuild/twiml_web.py`
3. `src/voice_ai_livekit_rebuild/agent.py`
4. `src/voice_ai_livekit_rebuild/runtime.py`
5. `src/voice_ai_livekit_rebuild/policy.py`
6. `src/voice_ai_livekit_rebuild/n8n.py`
7. `src/voice_ai_livekit_rebuild/reporting.py`

That order mirrors the real flow from ingress to state to side effects to observability.
