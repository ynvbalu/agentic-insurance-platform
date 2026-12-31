# Local setup

Choose one implementation per session. Both use ports 8001 and 8002.
For scripted Java use the [Java guide](JAVA_LOCAL.md). For live Python use
the steps below. Add `--implementation python` after each local action to
select Python explicitly. Stop the current application before switching.
Both languages use the Python environment below for AWS previews and deployment.

Use Git, Bash, Python 3.12 and [uv](https://docs.astral.sh/uv/). Run the
`./demo` commands from the repository root. See [security](SECURITY.md)
before entering any credentials.

## Check prerequisites from the repository root

Run `./demo doctor` on macOS, Linux or inside WSL. It checks locally installed
tools and looks for configuration without printing values, signing in,
contacting cloud services or installing anything. Run it before setup.
Exit 0 means local setup tools are available, 1 indicates missing local
tools and 2 indicates invalid usage. Live inference still requires a working
Mistral key. The check recognizes literal single-line entries in the local
environment file or exported variables. It does not validate credentials.

Explain missing tools and offer to install them. Show the user the proposed
commands for their platform and wait for permission before installing.
Prefer adding an existing trusted tool to the current shell's PATH over
reinstalling it. Rerun the check afterward. Docker, Buildx, the AWS CLI and
temporary AWS authentication are optional for local work. Leave identity,
engine and platform validation to the authorized deployment checks.

## Start and stop the portals

From the repository root, run `./demo doctor` and resolve local tool issues.
Use Python 3.12 and uv. Dependency installation may need internet access.

1. Run `./demo local setup`. This syncs the locked environment and creates
   `applications/python/.env` from the example only if missing. If prompted, have
   the user enter `MISTRAL_API_KEY` privately in their editor, save and rerun
   setup. An exported key takes precedence. Keep any `CLAIMS_ENV_FILE` or
   `CLAIMS_DATA_DIR` overrides consistent across setup and start.
2. Setup checks the configured model against Mistral's models endpoint without
   submitting a claim. It seeds bundled records and photos only when the local
   database is absent. These commands force the local backend and store for
   child processes without editing existing settings.
3. Run `./demo local start` and `./demo local status`. Both managed portals
   must return healthy responses on loopback. Status exits 1 if either is
   stopped or unhealthy. Keep these unauthenticated portals private.
   If a port is occupied, identify its owner. Never stop an unrelated process.
   Local process logs are under `applications/python/.local/portals/`.
4. At the end, use `./demo local stop` and confirm both portals stopped.
   Stop and restart to pick up configuration changes. Stored claims persist.

Open the [customer chat](http://127.0.0.1:8002) and
[adjuster queue](http://127.0.0.1:8001) in Chrome. Follow the
[guided demonstration](DEMO_WALKTHROUGH.md). For startup problems see
[local recovery](TROUBLESHOOTING.md#local-recovery).

## Optional Python portal tracing

Step 9.2 adds one independent OpenTelemetry span per recognized local portal
request. Tracing defaults to off. Use the following offline test from the
repository root after syncing the workspace. It exercises scripted ADK turns
and a temporary SQLite store, checks the actual OTLP bytes on loopback, and
simulates unavailable collectors. It needs no keys or cloud access.

```sh
cd applications/python
LANGFUSE_ENABLED=false LITELLM_LOCAL_MODEL_COST_MAP=True \
  .venv/bin/python -m pytest -q local_apps/tests/test_observability.py
```

For a separately authorized live run, check the Langfuse project's allowance
first. Use synthetic data only. In `applications/python/.local/langfuse.env`,
use plain `NAME=value` lines in an owner-only regular file (mode 600).
Use a local project credential, never an AWS deployment key.

| Setting | Value |
| --- | --- |
| `LANGFUSE_BASE_URL` | Exact project origin, one of `https://us.cloud.langfuse.com`, `https://cloud.langfuse.com` or `https://jp.cloud.langfuse.com` |
| `LANGFUSE_TRACING_ENVIRONMENT` | `local` |
| `LANGFUSE_PROJECT_ID` | Project ID from Langfuse |
| `LANGFUSE_SECRET_KEY` | Project-scoped secret entered privately |

From the repository root, prefix `./demo local start --implementation python`
with `LANGFUSE_ENABLED=true` to opt in. Stop and restart with
`LANGFUSE_ENABLED=false` to disable both tracing and test capture. Keep
`CLAIMS_TRACE_LOOPBACK_PORT` unset outside tests. Setting it selects a
credential-free receiver on 127.0.0.1 and prevents cloud export.

The [exporter](../applications/python/observability/src/claims_observability/exporter.py)
sends fixed operation labels, service, implementation, status, timing and
random trace/span IDs. It excludes messages, photos, URLs, business IDs,
exception details and session identifiers. Health and sign-in routes are
excluded. Each portal queues up to 256 spans and sends batches of up to 32.
Missing settings disable export. Delivery failures or overflow can drop spans
while the claims workflow continues. Agent tracing and scores are future steps.

## Offline validation

To prepare dependencies without a key, run the following from the root.
The initial download needs internet or a populated uv cache.

```sh
(cd applications/python && uv sync --locked --python 3.12 --all-packages --extra local-agent)
```

Choose an [offline preview](../README.md#choose-an-application-and-deployment-engine).
With the prerequisites and caches prepared, exercise both local lifecycles
from the tracked Git index with `python3 -IB scripts/validate_local.py`.
It uses isolated ports, a mocked model catalog and scripted Java responses.
For Terraform also prepare the [provider mirror](../infrastructure/terraform/README.md#offline-rehearsal)
and run `./demo terraform rehearse`.
For the complete checks, follow [validation prerequisites](SECURITY.md#offline-checks)
and run `bash scripts/validate.sh`. No live setup, model requests or AWS
sign-in are part of validation.
