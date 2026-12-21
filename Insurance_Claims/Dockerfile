FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY agent/ agent/
COPY packages/claims_core/ packages/claims_core/
COPY local_apps/ local_apps/
RUN uv sync --locked --package claims-local-apps --extra local-agent --no-dev --no-editable

FROM python:3.12-slim
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PYTHONUNBUFFERED=1 LITELLM_LOCAL_MODEL_COST_MAP=True AGENT_BACKEND=local CLAIMS_STORE=firestore PORTAL=client_portal
USER 65532:65532
CMD ["sh", "-c", "exec /app/.venv/bin/python -m uvicorn ${PORTAL}.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
