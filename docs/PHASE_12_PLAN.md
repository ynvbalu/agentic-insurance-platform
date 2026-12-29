# Phase 12 — Regression gates, reproducibility and publication

[Roadmap and safeguards](PHASE_8_PLAN.md) · [Previous phase](PHASE_11_PLAN.md)

**Planned.** A fresh checkout should support a guided synthetic replay and a
reproducible report without prior conversation history. Remote actions remain separate decisions.

| Step | Work and completion check |
| --- | --- |
| 12.1 | Add offline Java and Python CI jobs with fixed fixtures, schema validation and comparison tests. Run without model, Langfuse or AWS credentials. |
| 12.2 | Provide a separately approved manual workflow for live evaluations. Use protected secrets, explicit budgets, bounded sampling and timeouts. Keep live calls out of pull request jobs. |
| 12.3 | Version the reviewed baseline and thresholds. Fail critical safety, privacy, arithmetic, authorization and missing-evidence checks. Review noisy judge scores separately. Verify failure with a seeded regression. |
| 12.4 | Update the README and diagrams to show local processes, AWS boundaries, Mistral requests, optional Langfuse exports and data filtering. |
| 12.5 | Document prerequisites, disabled mode, private configuration, dataset selection, local replay, scoring, report interpretation and troubleshooting. |
| 12.6 | Document AWS preflight, forecast, approval, deployment, checkpoints, four-hour fallback, two cleanup passes, deferred key deletion and verification. |
| 12.7 | Align AGENTS.md and CLAUDE.md with implemented commands, synthetic inputs, privacy rules and human decision boundaries. |
| 12.8 | Validate from a clean clone with no local caches or private run state assumed. Record which assistants, languages and modes actually ran. |
| 12.9 | Run full offline regression, browser, container, template and security checks including Trivy and Gitleaks. Record findings and unresolved gaps. |
| 12.10 | Review staged files, branch history and rendered reports including metadata. Exclude credentials, identifiers, private checkpoints, raw traces and customer data. |
| 12.11 | After approval, push the feature branch and open a pull request with evidence and limitations. |
| 12.12 | Verify hosted CI on the exact commit, obtain merge approval and confirm main after merging. |
| 12.13 | If authorized, select a new version, verify its source and assets, and publish release notes. Preserve v2.0.0. |
| 12.14 | Draft a LinkedIn follow-up with observed counts, a sanitized example, uncertainty and limitations. Obtain explicit approval before posting. |

**Completion evidence.** A reviewer can reproduce the offline report, trace a score
to its scenario and explain any missing live evidence. Keep deployment acceptance,
cleanup verification, publication and external communication as independent statuses.
