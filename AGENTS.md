# Agentic Insurance Platform

Read [the shared assistant guide](docs/AI_GUIDE.md) before working in this
repository. Use [troubleshooting and recovery](docs/TROUBLESHOOTING.md)
for failures, interrupted runs and teardown. Both Codex and Claude Code
follow these same commands and approval boundaries.

- Follow the user's requested scope and stopping point. For a plan or
  documentation task, leave applications and cloud resources untouched.
- Check the working tree and existing run state before starting or resuming.
  Keep local work independent of AWS. Require explicit approval before
  provisioning and verify the target before destructive operations.
- Use synthetic data and Mistral only. Keep credentials, private inventories
  and AWS account details out of chat, reports and commits.
- Treat the Phase 6 plan as a roadmap. Use only commands implemented in this
  checkout. Report what actually ran, what remains and any verification gaps.

For Java requests, follow the [Java local guide](docs/JAVA_LOCAL.md).
Use scripted responses by default. A synthetic adjuster decision still
requires specific permission. Stop before live AWS access unless approved.
