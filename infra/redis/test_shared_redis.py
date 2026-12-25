"""Checks the shared Redis image from the outside: who gets in, and what each app may do.

Needs Docker and an already built image. Run by CI ("Shared Redis access control"):

    docker build -f infra/docker/redis.Dockerfile -t pp-redis-ci .
    uv run --project services/optimiser --no-dev python infra/redis/test_shared_redis.py
"""

from __future__ import annotations

import base64
import multiprocessing
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from redis import Redis
from redis.exceptions import (
    AuthenticationError,
    NoPermissionError,
    RedisError,
)
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
)
from rq import Queue, Worker

HERE = Path(__file__).resolve().parent
IMAGE = "pp-redis-ci"
NAME = "pp-redis-ci-test"
PORT = 16379
failures: list[str] = []


def check(label: str, ok: bool, detail: object = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {label} {detail if not ok else ''}".rstrip())
    if not ok:
        failures.append(label)


def expect(label: str, error: type[Exception], call) -> None:
    """The call must fail with this very error; any other failure proves nothing."""
    try:
        result = call()
    except error:
        check(label, True)
    except (RedisError, OSError) as exc:
        check(label, False, f"failed with {type(exc).__name__}: {exc}")
    else:
        check(label, False, f"was allowed: {result!r}")


def make(directory: Path, *args: str) -> None:
    subprocess.run(
        ["bash", str(HERE / "make-credentials.sh"), str(directory), *args],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def read_env(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def client_url(env: dict[str, str], host: str = "localhost") -> str:
    """REDIS_URL exactly as the real client entrypoint hands it to the app."""
    env = env | {"REDIS_URL": env["REDIS_URL"].replace("<redis-host>:6379", f"{host}:{PORT}")}
    command = ["sh", str(HERE / "client-entrypoint.sh"), "printenv", "REDIS_URL"]
    out = subprocess.run(command, env=os.environ | env, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def start(env_file: Path) -> None:
    subprocess.run(["docker", "rm", "-f", NAME], capture_output=True, check=False)
    subprocess.run(
        ["docker", "run", "-d", "--name", NAME, "-p", f"127.0.0.1:{PORT}:6379"]
        + ["--env-file", str(env_file), IMAGE],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def wait_for(client: Redis) -> bool:
    for _ in range(50):
        try:
            return client.ping()
        except (RedisError, OSError):
            time.sleep(0.2)
    return False


def refuses_to_start(label: str, env: dict[str, str], directory: Path) -> None:
    env_file = directory / "broken.env"
    env_file.write_text("".join(f"{key}={value}\n" for key, value in env.items()))
    command = ["docker", "run", "--rm", "--env-file", str(env_file), IMAGE]
    try:
        code = subprocess.run(command, capture_output=True, timeout=15, check=False).returncode
    except subprocess.TimeoutExpired:
        code = 0
    check(label, code != 0, "it started")


def work(url: str) -> None:
    connection = Redis.from_url(url)
    Worker(["quotation-extraction"], connection=connection).work(burst=True, logging_level="ERROR")


def main() -> None:
    directory = Path(tempfile.mkdtemp())
    make(directory, "init")
    make(directory, "add-app", "procurepilot", "rq:")
    make(directory, "add-app", "otherapp", "other:")
    server_env = read_env(directory / "redis.env")
    app_env = read_env(directory / "procurepilot.env")

    for key in server_env:
        broken = {name: value for name, value in server_env.items() if name != key}
        refuses_to_start(f"does not start without {key}", broken, directory)
    good_acl = (directory / "users.acl").read_text()
    hashed = "#" + "0" * 64
    for label, acl in {
        "an open default user": "user default on nopass ~* &* +@all\n",
        "no line for the default user": good_acl.replace("user default off\n", ""),
        "a second line for the default user": good_acl + f"user default on {hashed} ~* &* +@all\n",
        "a user without a password": good_acl + "user demo on nopass ~demo:* +get\n",
        "NOPASS in capitals": good_acl + "user demo on NOPASS ~demo:* +get\n",
        "a password in plain text": good_acl + "user demo on >secret ~demo:* +get\n",
        "a user for every key": good_acl + f"user demo on {hashed} resetchannels ~* &* +@all\n",
        "nopass behind valid rules": good_acl
        + f"user demo on {hashed} resetchannels ~demo:* &demo:* +@all NoPass\n",
    }.items():
        encoded = base64.b64encode(acl.encode()).decode()
        refuses_to_start(
            f"does not start with {label}", server_env | {"REDIS_ACL_B64": encoded}, directory
        )

    start(directory / "redis.env")
    app = Redis.from_url(client_url(app_env))
    other = Redis.from_url(client_url(read_env(directory / "otherapp.env")))
    check("the app gets in with its certificate and password", wait_for(app))
    by_address = Redis.from_url(client_url(app_env, "127.0.0.1"))
    expect("a server certificate for another host", RedisConnectionError, by_address.ping)

    ca, cert, key = (str(directory / name) for name in ("ca.crt", "otherapp.crt", "otherapp.key"))
    secret = app_env["REDIS_URL"].split(":")[2].split("@")[0]
    tls = {"host": "localhost", "port": PORT, "ssl": True, "ssl_ca_certs": ca}
    known = tls | {"ssl_certfile": cert, "ssl_keyfile": key}
    expect("no TLS", RedisConnectionError, lambda: Redis(host="localhost", port=PORT).ping())
    expect(
        "password but no certificate",
        RedisConnectionError,
        lambda: Redis(**tls, username="procurepilot", password=secret).ping(),
    )
    expect("certificate but no password", AuthenticationError, lambda: Redis(**known).ping())
    expect(
        "certificate and a wrong password",
        AuthenticationError,
        lambda: Redis(**known, username="procurepilot", password="wrong").ping(),
    )
    make(directory / "stranger", "init")
    make(directory / "stranger", "add-app", "procurepilot", "rq:")
    forged = tls | {
        "ssl_certfile": str(directory / "stranger/procurepilot.crt"),
        "ssl_keyfile": str(directory / "stranger/procurepilot.key"),
    }
    expect(
        "a certificate from another CA",
        RedisConnectionError,
        lambda: Redis(**forged, username="procurepilot", password=secret).ping(),
    )

    queue = Queue("quotation-extraction", connection=app)
    job = queue.enqueue("operator.add", 2, 3, job_id="shared-redis-check")
    worker = multiprocessing.Process(target=work, args=(client_url(app_env),))
    worker.start()
    worker.join(30)
    job.refresh()
    check("an RQ job runs", job.return_value() == 5, job.get_status())
    waiting = queue.enqueue("operator.add", 1, 1, job_id="shared-redis-cancel")
    waiting.cancel()
    check("a queued job can be cancelled", waiting.is_canceled)
    check("worker liveness can be read", isinstance(Worker.all(connection=app), list))

    for command in (
        ("CONFIG", "GET", "maxmemory"),
        ("CONFIG", "SET", "maxmemory", "0"),
        ("SLAVEOF", "NO", "ONE"),
        ("REPLICAOF", "NO", "ONE"),
        ("MODULE", "LIST"),
        ("SCRIPT", "DEBUG", "YES"),
        ("EVAL", "return 1", "0"),
        ("FUNCTION", "LIST"),
        ("ACL", "LIST"),
        ("CLIENT", "LIST"),
        ("INFO",),
        ("INFO", "clients"),
        ("SAVE",),
        ("MONITOR",),
        ("KEYS", "*"),
        ("SCAN", "0"),
        ("FLUSHALL",),
        ("SHUTDOWN", "NOSAVE"),
        ("SET", "other:x", "1"),
    ):
        expect(
            f"app may not run {' '.join(command)}",
            NoPermissionError,
            lambda c=command: app.execute_command(*c),
        )
    check("another app can use its own keys", other.set("other:x", "1"))
    check("RQ takes jobs the crash-safe way", queue.get_redis_server_version() >= (6, 2, 0))
    expect("another app may not run INFO server", NoPermissionError, lambda: other.info("server"))
    expect(
        "another app may not queue a job for our workers",
        NoPermissionError,
        lambda: other.lpush("rq:queue:quotation-extraction", "x"),
    )
    expect("another app may not read our keys", NoPermissionError, lambda: other.hgetall(job.key))
    expect(
        "another app may not signal our workers",
        NoPermissionError,
        lambda: other.publish("rq:pubsub:x", "stop"),
    )

    for client in (app, other):
        check("the client still works after the refusals", client.ping())

    make(directory, "server-address", "127.0.0.1")
    start(directory / "redis.env")
    check("server-address makes that address valid", wait_for(by_address))
    check("localhost stays valid", wait_for(app))

    logs = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True, check=False)
    check("no password in the server log", secret not in logs.stdout + logs.stderr)


if __name__ == "__main__":
    try:
        main()
    finally:
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True, check=False)
    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    sys.exit(1 if failures else 0)
