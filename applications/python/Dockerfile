FROM python:3.12-slim AS tools
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv

FROM tools AS builder
WORKDIR /app
COPY applications/python/pyproject.toml applications/python/uv.lock ./
COPY applications/python/agent/pyproject.toml agent/pyproject.toml
COPY applications/python/packages/claims_core/pyproject.toml packages/claims_core/pyproject.toml
COPY applications/python/local_apps/pyproject.toml local_apps/pyproject.toml
COPY applications/python/observability/pyproject.toml observability/pyproject.toml
ARG AGENT_EXTRA=--extra=local-agent
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --package claims-local-apps $AGENT_EXTRA --no-dev --no-install-workspace
COPY applications/python/agent/ agent/
COPY applications/python/packages/claims_core/ packages/claims_core/
COPY applications/python/local_apps/ local_apps/
COPY applications/python/observability/src/ observability/src/
COPY shared/frontend/ local_apps/portal_auth/frontend/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --package claims-local-apps $AGENT_EXTRA --no-dev --no-editable

# Keep the Python ABI used by the builder, without shipping its OS, shell or pip.
FROM tools AS aws-python
ARG AGENT_EXTRA=--extra=local-agent
ARG TARGETARCH
RUN test "$TARGETARCH" = arm64 || { test "$TARGETARCH" = amd64 && test -z "$AGENT_EXTRA"; }
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv python install 3.12.16 --no-bin && \
    ln -s "$(uv python find --managed-python 3.12.16)" /opt/python/python && \
    /opt/python/python -m pip uninstall --break-system-packages -y pip

FROM cgr.dev/chainguard/glibc-dynamic@sha256:8d154854285799e1f29d173513103a977f92d5445dd67477cda6d81c63f6042d AS aws-base
WORKDIR /app
COPY --from=aws-python /opt/python /opt/python
COPY --from=builder /app/.venv/lib/python3.12/site-packages /app/site-packages
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True PATH="/opt/python:$PATH" PYTHONPATH=/app/site-packages
ENV CLAIMS_AWS_IMAGE=1 AGENT_BACKEND=agentcore CLAIMS_STORE=dynamodb
USER 65532:65532
EXPOSE 8080

FROM aws-base AS aws-portal
# Pillow's native extension needs the target platform's zlib in the minimal image.
COPY --from=tools /usr/lib/*-linux-gnu/libz.so.1.* /usr/lib/libz.so.1
RUN ["python", "-c", "from PIL import Image"]
HEALTHCHECK --timeout=5s --start-period=60s CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8080') + '/healthz', timeout=3)"]
CMD ["python", "-c", "import os, uvicorn; app = {'client_portal':'client_portal.app:app', 'adjuster_portal':'adjuster_portal.app:app'}[os.environ['PORTAL']]; uvicorn.run(app, host='0.0.0.0', port=int(os.getenv('PORT', '8080')), access_log=False)"]

FROM aws-base AS agentcore
HEALTHCHECK --timeout=5s --start-period=60s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ping', timeout=3)"]
CMD ["python", "-m", "uvicorn", "client_portal.agentcore_startup:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]

FROM python:3.12-slim AS application
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PYTHONUNBUFFERED=1 LITELLM_LOCAL_MODEL_COST_MAP=True PATH="/app/.venv/bin:$PATH"
USER 65532:65532

FROM application AS default
HEALTHCHECK --timeout=5s --start-period=60s CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8080') + '/healthz', timeout=3)"]
ENV AGENT_BACKEND=local CLAIMS_STORE=firestore PORTAL=client_portal
CMD ["sh", "-c", "exec /app/.venv/bin/python -m uvicorn ${PORTAL}.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
