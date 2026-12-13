# R13 — FRIDAY Live Voice

Status: proposed implementation contract; not deployed or operational.

## Constraints
Preserve R12, Cognito owner isolation, existing approval gates and INR 500 monthly total infrastructure target. No paid model calls by default, no new subscription, no public action from voice alone. Build and test before a consolidated deployment. Do not change live AWS or Pages during development.

## Delivery sequence
1. Mobile-first full-screen voice UI with accessible controls, captions, mute, end session and text fallback. Explicit user gesture starts microphone; no background listening promise.
2. Browser baseline: explicit state machine idle/listening/thinking/speaking/stopped, bounded recognition restarts, cancellation and stale response suppression, manual interrupt, test echo and permission denial. Browser recognition may use remote processing; require disclosure and opt-in. Never claim full duplex from half-duplex fallback.
3. Evaluate native streaming speech-to-speech providers (Nova Sonic and OpenAI Realtime) for region, pricing, transport, latency and tool support. No paid activation before explicit budget approval. Server-side credentials only; short-lived scoped session authorization, bounded duration and usage, fail closed on budget exhaustion. Browser baseline remains available.
4. Read-only owner-scoped business tools through existing FRIDAY authorization; untrusted transcripts and tool data never grant authority. Draft proposals only; existing explicit approval required for sending, publishing or mutations.
5. Session context bounded and cleared on logout/end; no raw audio retention by default. Transcript persistence opt-in, with deletion and retention policy.
6. Test mobile Chrome and desktop, microphone denial, cancellation, network failure, logout, cross-owner access, prompt injection, stale responses, cost exhaustion and regression of R12. Measure actual first-audio latency and interruption latency; proposed targets p95 <= 2 seconds and <= 300 ms for streaming mode, not claims.
7. THOR independent engineering and real-device voice acceptance; verify actual provider spend and rollback plan before one consolidated release. Keep production and business gates distinct.

## Ownership
Nick Fury: delivery; Iron Man: transport/security; FRIDAY: interface/context; Vision: cost/latency evidence; THOR: independent acceptance. R12 sales and marketing continue separately.
