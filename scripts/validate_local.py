"""Exercise local launchers from the Git index with cached tools and synthetic data.

Run from the repository root after staging. Only the temporary copy gets isolated
ports and a fake model catalog. No personal .env, local data or credentials.
"""

import os
import socket
import subprocess
import tempfile
from contextlib import ExitStack
from pathlib import Path


def ports(count):
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]


def patch(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise SystemExit(f"Update the isolated fixture for {path.name}")
    path.write_text(text.replace(old, new))


def run(cwd, env, *args, expected=0):
    result = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != expected:
        raise SystemExit(
            f"Isolated validation failed at {Path(args[0]).name} {args[1]}"
        )
    return result.stdout


def python_demo(root, env):
    app = root / "applications/python"
    script = app / "scripts/local_demo.py"
    customer, adjuster = ports(2)
    patch(script, '"client_portal", 8002', f'"client_portal", {customer}')
    patch(script, '"adjuster_portal", 8001', f'"adjuster_portal", {adjuster}')
    patch(
        script,
        "    check_mistral(config)",
        """    from unittest.mock import patch
    catalog = httpx.Response(200, json={"data": [{"id": config["MISTRAL_MODEL"]}]})
    with patch.object(httpx, "get", return_value=catalog) as request:
        check_mistral(config)
        request.assert_called_once()
""",
    )
    fixture = {**env, "MISTRAL_API_KEY": "offline"}
    cli = ("./demo", "local")
    run(root, fixture, *cli, "setup", "--implementation", "python")
    try:
        run(root, fixture, *cli, "start", "--implementation", "python")
        run(root, fixture, *cli, "status", "--implementation", "python")
        # The guide consumes mocked observations only. No adjuster decision is sent.
        run(
            app,
            env,
            ".venv/bin/python",
            "-m",
            "pytest",
            "-q",
            "tests/test_walkthrough.py",
        )
    finally:
        run(root, fixture, *cli, "stop", "--implementation", "python")
    if (
        run(
            root, fixture, *cli, "status", "--implementation", "python", expected=1
        ).count("stopped")
        != 2
    ):
        raise SystemExit("Python workers did not stop")
    print(
        "Python setup, start, health, mocked walkthrough and shutdown passed",
        flush=True,
    )


def java_demo(root, env):
    app = root / "applications/java"
    launcher = app / "demo-java"
    suite = app / "scripts/negative.py"
    runtime, customer, adjuster = ports(3)
    for old, new in [(8080, runtime), (8002, customer), (8001, adjuster)]:
        patch(launcher, f", {old},", f", {new},")
    patch(
        launcher,
        '"--server.address=',
        f'"--claims.runtime-port={runtime}", "--server.address=',
    )
    patch(launcher, '["mvn", "-B"', '["mvn", "-o", "-B"')
    patch(
        suite,
        "client(8001), client(8002), client(8002)",
        f"client({adjuster}), client({customer}), client({customer})",
    )
    patch(suite, '    launch("start")', '    launch("start")\n    launch("status")')
    run(root, env, "./demo", "local", "setup", "--implementation", "java")
    # The HTTP suite builds a synthetic claim, restarts the runtime, tests
    # rejected requests and asserts pending review with zero saved decisions.
    try:
        run(
            app,
            env,
            str(root / "applications/python/.venv/bin/python"),
            "-IB",
            str(suite),
        )
    finally:
        for state in (app / ".local").glob("browser-*/processes.json"):
            isolated = {**env, "CLAIMS_TEST_RUN": state.parent.name}
            run(app, isolated, "./demo-java", "stop")
            run(app, isolated, "./demo-java", "status", expected=1)
    print(
        "Java setup, start, health, restart, review, negative cases and shutdown passed"
    )


def main():
    os.umask(0o077)
    repo = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], text=True
        ).strip()
    )
    env = {
        k: os.environ[k]
        for k in ("PATH", "JAVA_HOME", "HOME", "LANG", "TMPDIR")
        if k in os.environ
    }
    env.update(
        AWS_CONFIG_FILE=os.devnull,
        AWS_SHARED_CREDENTIALS_FILE=os.devnull,
        AWS_EC2_METADATA_DISABLED="true",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        UV_OFFLINE="1",
        UV_PYTHON_DOWNLOADS="never",
        PYTHONDONTWRITEBYTECODE="1",
    )
    with tempfile.TemporaryDirectory(prefix="claims-offline-") as folder:
        root = Path(folder).resolve()
        subprocess.run(
            ["git", "checkout-index", "--all", f"--prefix={root}/"],
            cwd=repo,
            check=True,
        )
        python_demo(root, env)
        java_demo(root, env)


if __name__ == "__main__":
    main()
