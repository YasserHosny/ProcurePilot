"""Fail when the repository would expose Redis, or tells people how to reach it (ADR-030).

It reads tracked files only. An endpoint added by hand in the bunny.net dashboard is out of its
sight: runbook §9.1 covers that.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import sys
from pathlib import Path

import yaml

DATA_PORTS = {5432, 6379}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "redis"}
LOOPBACK = {"127.0.0.1", "::1", "[::1]"}

PLAIN_URL = re.compile(r"redis:/{2}(?:[^@\s\"'`/]*@)?([^:/\s\"'`]+)")
IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(:\d+)?(?![\w.])")


def is_test(path: str) -> bool:
    return "/tests/" in path or Path(path).name.startswith("test_")


def container_ports(value: object) -> range:
    """`6379`, `"6379/tcp"` or `"6370-6380"` as numbers; empty when it is a variable."""
    match = re.fullmatch(r"(\d+)(?:-(\d+))?(?:/\w+)?", str(value))
    return range(int(match[1]), int(match[2] or match[1]) + 1) if match else range(0)


def exposed_ports(text: str) -> list[str]:
    """Compose services that publish a data port anywhere but on this machine."""
    document = yaml.safe_load(text)
    services = document.get("services") if isinstance(document, dict) else None
    found: list[str] = []
    for name, service in (services or {}).items():
        for entry in (service or {}).get("ports") or []:
            if isinstance(entry, dict):
                host, target = entry.get("host_ip"), entry.get("target")
            else:
                # Colons inside ${VARIABLE:-default} do not separate the parts.
                parts = re.sub(r"\$\{[^}]*\}", "variable", str(entry))
                host, _, target = parts.rpartition(":")
                host = host.rpartition(":")[0]
            ports = DATA_PORTS.intersection(container_ports(target))
            if ports and host not in LOOPBACK:
                found.append(f"service {name} publishes port {min(ports)}; bind it to 127.0.0.1")
    return found


def problems(path: str, text: str) -> list[str]:
    found: list[str] = []
    if re.fullmatch(r"(docker-)?compose([.-].*)?\.ya?ml", Path(path).name):
        found += [f"{path}: {problem}" for problem in exposed_ports(text)]
    for number, line in enumerate(text.splitlines(), 1):
        where = f"{path}:{number}"
        for host in PLAIN_URL.findall(line):
            if host not in LOCAL_HOSTS:
                found.append(f"{where}: redis:// to {host} is unencrypted; use rediss://")
        for address, port in IPV4.findall(line):
            try:
                public = ipaddress.ip_address(address).is_global
            except ValueError:
                continue
            if public and (port or re.search(r"redis|anycast", line, re.IGNORECASE)):
                found.append(f"{where}: a public server address does not belong in the repository")
    return found


def tracked_files() -> list[str]:
    # git prints file names as UTF-8 on every system; Windows would decode them as something else.
    listed = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True).stdout
    return listed.decode("utf-8").split("\0")


def main() -> int:
    found: list[str] = []
    for path in tracked_files():
        if not path or is_test(path) or path.startswith("docs/gtm/") or not Path(path).is_file():
            continue
        try:
            found += problems(path, Path(path).read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            continue
    print("\n".join(found) or "Redis exposure check: ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
