FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY agent/pyproject.toml agent/pyproject.toml
COPY packages/claims_core/pyproject.toml packages/claims_core/pyproject.toml
COPY local_apps/pyproject.toml local_apps/pyproject.toml
ARG AGENT_EXTRA=--extra=local-agent
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --package claims-local-apps $AGENT_EXTRA --no-dev --no-install-workspace
COPY agent/ agent/
COPY packages/claims_core/ packages/claims_core/
COPY local_apps/ local_apps/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --package claims-local-apps $AGENT_EXTRA --no-dev --no-editable

FROM python:3.12-slim AS application
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PYTHONUNBUFFERED=1 LITELLM_LOCAL_MODEL_COST_MAP=True PATH="/app/.venv/bin:$PATH"
USER 65532:65532

FROM application AS aws-portal
ENV CLAIMS_AWS_IMAGE=1 AGENT_BACKEND=agentcore CLAIMS_STORE=dynamodb
CMD ["sh", "-c", "case \"$PORTAL\" in client_portal|adjuster_portal) exec python -m uvicorn ${PORTAL}.app:app --host 0.0.0.0 --port ${PORT:-8080} --no-access-log ;; *) echo 'Set PORTAL to client_portal or adjuster_portal' >&2; exit 1 ;; esac"]

FROM application AS agentcore
ARG TARGETARCH
RUN test "$TARGETARCH" = arm64
ENV CLAIMS_AWS_IMAGE=1 AGENT_BACKEND=agentcore CLAIMS_STORE=dynamodb
EXPOSE 8080
CMD ["python", "-m", "uvicorn", "client_portal.agentcore_runtime:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]

FROM application AS default
ENV AGENT_BACKEND=local CLAIMS_STORE=firestore PORTAL=client_portal
CMD ["sh", "-c", "exec /app/.venv/bin/python -m uvicorn ${PORTAL}.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
