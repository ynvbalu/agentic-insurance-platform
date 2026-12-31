# Phase 9 — Python observability and evaluation parity

[Roadmap and safeguards](PHASE_8_PLAN.md) · [Next phase](PHASE_10_PLAN.md)

**In progress through Step 9.2.** The local Python portals have an opt-in
[OpenTelemetry exporter](LOCAL_SETUP.md#optional-python-portal-tracing) and
[offline tests](../applications/python/local_apps/tests/test_observability.py).
The tests use a loopback collector, scripted model replies and local storage.
Live Langfuse delivery, agent spans and session correlation remain unverified.

Keep the existing Python application usable with telemetry disabled. Use
`observability/` and `evaluations/` under `applications/python/`. Reuse the root
fixtures and scoring definitions so language-specific code cannot silently change the answer key.

| Step | Work | Acceptance evidence |
| --- | --- | --- |
| 9.1 | Map FastAPI entry points, ADK session events, Mistral calls, storage and existing logs. | Document which events are observed and which are unavailable. |
| 9.2 | Connect OpenTelemetry to Langfuse with the same opt-in settings and export allowlist. | Disabled and unreachable exporters leave claims functional. |
| 9.3 | Instrument intake, assessment, escalation and reply with request and session correlation. | A normal run and an early exit show their actual paths. |
| 9.4 | Trace tools, model usage, retries and sanitized handoff context. | Compare captured events to ADK records and detect double instrumentation. |
| 9.5 | Map native names to the shared versioned schema. Preserve original labels, order, parents and attempts. | Validate both languages against the same schema and reject malformed records. |
| 9.6 | Load all 20 shared scenarios with fixed time, matching policy data and the same photo assets. | Compare case IDs, input fingerprints and initial state with Java. |
| 9.7 | Implement deterministic policy, VIN, pricing, coverage, trajectory and safety checks. | Both scorers agree on known passing and deliberately failing examples. |
| 9.8 | Apply the same Mistral judge rubric and human calibration set. | Track judge errors and reviewer disagreements independently of model quality. |
| 9.9 | Add offline runs and optional sampled online evaluations. | Offline runs need no credentials. Online scoring stays bounded, asynchronous and deduplicated. |
| 9.10 | Run regression, negative, redaction, unavailable-exporter, packaging and security checks. | Preserve existing portal behavior and verify no sensitive exports. |
| 9.11 | Compare paired fixture results and inspect sanitized traces in both languages. | Document real behavioral differences and resolve schema or scoring mismatches before replay. |
| 9.12 | Prepare both deployment engines, secret injection and cleanup paths. | Pass offline previews for Python and recheck Java compatibility. Defer live provisioning. |

**Exit criteria.** Both implementations produce comparable evidence for every shared case.
Record disagreements even if the final outcome matches. Leave any unrun live checks explicitly pending.
