"""Manage loopback-only demo portals on macOS, Linux and WSL."""

import fcntl
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import httpx
from claims_core.config import MISTRAL_MODEL
from dotenv import dotenv_values

APP = Path(__file__).resolve().parents[1]
STATE = APP / ".local" / "portals"
PORTALS = {"customer": ("client_portal", 8002), "adjuster": ("adjuster_portal", 8001)}
HOST = "127.0.0.1"


class DemoError(Exception):
    pass


def settings(create=False):
    env = APP / ".env"
    if create and not env.exists():
        template = (APP / ".env.example").read_bytes()
        with env.open("xb") as target:
            target.write(template)
        print("Created applications/python/.env. Keep it private.")
    source = Path(os.environ.get("CLAIMS_ENV_FILE") or env).expanduser()
    if not source.is_file():
        raise DemoError("Check CLAIMS_ENV_FILE or run ./demo local setup.")
    values = dotenv_values(source, interpolate=False)

    def value(name, default=""):
        return (os.environ.get(name, values.get(name)) or default).strip()

    key = value("MISTRAL_API_KEY")
    if not key:
        raise DemoError(
            "Enter MISTRAL_API_KEY privately in the selected .env file, save it, "
            "then rerun ./demo local setup. Never paste the key in chat."
        )
    if value("MISTRAL_MODEL", MISTRAL_MODEL) != MISTRAL_MODEL:
        raise DemoError(f"MISTRAL_MODEL must be {MISTRAL_MODEL}. Remove any stale override.")
    # Read only the settings needed locally. Do not reload the user's cloud settings
    # in seed or portal subprocesses, even if the parent shell targets a deployment.
    return {
        "MISTRAL_API_KEY": key,
        "MISTRAL_MODEL": MISTRAL_MODEL,
        "CLAIMS_DATA_DIR": str((APP / value("CLAIMS_DATA_DIR", ".local/data")).resolve()),
        "AGENT_BACKEND": "local",
        "CLAIMS_STORE": "local",
        "CLAIMS_EVIDENCE_BUCKET": "",
        "CLAIMS_GCS_BUCKET": "",
        "CLAIMS_AWS_TABLE": "",
        "CLAIMS_AWS_IMAGE": "",
        "AGENTCORE_RUNTIME_ARN": "",
        "AWS_EXECUTION_ENV": "",
        "AWS_EC2_METADATA_DISABLED": "true",
        "PYTHON_DOTENV_DISABLED": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    }


def check_mistral(config):
    try:
        response = httpx.get(
            "https://api.mistral.ai/v1/models",
            headers={"Authorization": "Bearer " + config["MISTRAL_API_KEY"]},
            timeout=15,
            follow_redirects=False,
        )
        if response.status_code != 200:
            raise DemoError(
                f"Mistral model check returned HTTP {response.status_code}. "
                "Check your key, access and quota, then retry setup."
            )
        models = response.json()["data"]
        if not any(config["MISTRAL_MODEL"] in [m["id"], *(m.get("aliases") or [])] for m in models):
            raise DemoError("Configured MISTRAL_MODEL is unavailable. Check model access.")
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise DemoError("Cannot verify Mistral. Check network and key, then retry setup.") from exc
    print("Mistral model access verified without sending a claim.")


def setup():
    print("Live inference sends synthetic text and photos to Mistral and uses your quota.")
    config = settings(create=True)
    check_mistral(config)
    database = Path(config["CLAIMS_DATA_DIR"]) / "claims.sqlite3"
    if database.is_file():
        print("Preserved existing local database and evidence.")
    else:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "claims_core.seed",
                "seed",
                "--apply",
                "--with-evidence",
            ],
            cwd=APP,
            env={**os.environ, **config, "MISTRAL_API_KEY": ""},
            capture_output=True,
            check=False,
        )
        if result.returncode or not database.is_file():
            raise DemoError(
                "Local seed failed. Check ../../shared/data/seed and data directory permissions."
            )
        print("Initialized synthetic claims and bundled photos.")
    print("Local setup complete. Run ./demo local start.")


def running(name):
    # Each portal owns its lock for its entire lifetime. A crash releases it.
    with (STATE / f"{name}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def healthy(name):
    conn = HTTPConnection(HOST, PORTALS[name][1], timeout=1)
    try:
        conn.request("GET", "/healthz")
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(256)) == {"status": "ok"}
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        conn.close()


def status():
    ready = True
    for name, (_, port) in PORTALS.items():
        if running(name):
            state = "healthy" if healthy(name) else "unhealthy"
        else:
            state = "stopped"
        print(f"{name.capitalize()} — {state}  http://{HOST}:{port}")
        ready &= state == "healthy"
    return ready


def serve(name, fd):
    import uvicorn

    if name == "customer":
        from walkthrough import register_progress

        register_progress()
    module, port = PORTALS[name]
    with (STATE / f"{name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        server = uvicorn.Server(
            uvicorn.Config(
                f"{module}.app:app",
                host=HOST,
                port=port,
                access_log=False,
                timeout_graceful_shutdown=5,
            )
        )

        def watch_stop():
            while (STATE / f"{name}.run").exists():
                time.sleep(0.2)
            server.should_exit = True

        threading.Thread(target=watch_stop, daemon=True).start()
        server.run(sockets=[socket.socket(fileno=fd)])


def stop(names):
    # Never kill by port or PID. Only workers launched here watch these files.
    for name in names:
        (STATE / f"{name}.run").unlink(missing_ok=True)
    deadline = time.monotonic() + 15
    while any(running(name) for name in names):
        if time.monotonic() >= deadline:
            raise DemoError("Shutdown still pending. Check ./demo local status.")
        time.sleep(0.2)


def start():
    config = settings()
    if not (Path(config["CLAIMS_DATA_DIR"]) / "claims.sqlite3").is_file():
        raise DemoError("Missing local database. Run ./demo local setup.")
    started = {}
    try:
        for name, (_, port) in PORTALS.items():
            if running(name):
                if not healthy(name):
                    raise DemoError(f"{name} is unhealthy. Stop it before restarting.")
                continue
            fd = os.open(
                STATE / f"{name}.log", os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600
            )
            with os.fdopen(fd, "ab") as log, socket.socket() as sock:
                os.fchmod(log.fileno(), 0o600)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind((HOST, port))
                    sock.listen()
                except OSError as exc:
                    raise DemoError(
                        f"Cannot bind {HOST}:{port}. Check for another listener."
                    ) from exc
                (STATE / f"{name}.run").touch()
                started[name] = subprocess.Popen(
                    [sys.executable, "-B", __file__, "serve", name, str(sock.fileno())],
                    pass_fds=(sock.fileno(),),
                    start_new_session=True,
                    env={
                        **os.environ,
                        **config,
                        "MISTRAL_API_KEY": config["MISTRAL_API_KEY"] if name == "customer" else "",
                    },
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                )
        deadline = time.monotonic() + 45
        for name, process in started.items():
            while not (running(name) and healthy(name)):
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise DemoError(f"Check .local/portals/{name}.log for startup errors.")
                time.sleep(0.2)
        if not status():
            raise DemoError("Both portals must pass their health checks.")
    except BaseException:
        stop(started)
        for process in started.values():
            if process.poll() is None:
                process.terminate()
        raise


def main():
    os.umask(0o077)
    command = sys.argv[1]
    if command == "serve":
        serve(sys.argv[2], int(sys.argv[3]))
        return
    if command == "walkthrough":
        from demo_evidence import save
        from walkthrough import guide

        if not STATE.is_dir() or not status():
            raise DemoError("Start both managed portals with ./demo local start first.")
        # Do not hold the lifecycle lock while the user works in the browser.
        try:
            guide(APP, *(f"http://{HOST}:{port}" for _, port in PORTALS.values()), record=save)
        except (EOFError, KeyboardInterrupt):
            sys.exit("Walkthrough interrupted. Existing records and portals were left intact.")
        except httpx.HTTPError as exc:
            raise DemoError(
                "Portal request failed. Check ./demo local status and the queue before retrying."
            ) from exc
        return
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "command.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if command == "setup":
            setup()
        elif command == "start":
            start()
        elif command == "stop":
            stop(PORTALS)
            status()
        elif command == "status":
            if not status():
                sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except DemoError as error:
        sys.exit(str(error))
    except OSError:
        sys.exit("Local operation failed. Check files, permissions and available ports.")
