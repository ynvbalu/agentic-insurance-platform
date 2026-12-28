# Local setup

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

## Offline validation

To prepare dependencies without a key, run the following from the root.
The initial download needs internet or a populated uv cache.

```sh
(cd applications/python && uv sync --locked --python 3.12 --all-packages --extra local-agent)
```

Run `./demo aws plan` to preview the infrastructure without signing in.
For the complete checks, follow [validation prerequisites](SECURITY.md#offline-checks)
and run `bash scripts/validate.sh`. No live setup, model requests or AWS
sign-in are part of validation.
