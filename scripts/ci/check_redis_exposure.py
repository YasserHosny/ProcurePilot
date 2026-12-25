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

DATA_PORTS = {"5432", "6379"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "redis"}

PLAIN_URL = re.compile(r"redis:/{2}(?:[^@\s\"'`/]*@)?([^:/\s\"'`]+)")
PUBLISHED = re.compile(
    r"^\s*-\s*[\"']?((?:[\w.\[\]:$\{\}-]+:)?[\w$\{\}-]+):(\d+)(?:/\w+)?[\"']?\s*(?:#.*)?$"
)
IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(:\d+)?(?![\w.])")


def is_test(path: str) -> bool:
    return "/tests/" in path or Path(path).name.startswith("test_")


def problems(path: str, text: str) -> list[str]:
    found: list[str] = []
    compose = Path(path).name.startswith(("docker-compose", "compose."))
    for number, line in enumerate(text.splitlines(), 1):
        where = f"{path}:{number}"
        for host in PLAIN_URL.findall(line):
            if host not in LOCAL_HOSTS:
                found.append(f"{where}: redis:// to {host} is unencrypted; use rediss://")
        if compose and (published := PUBLISHED.match(line)):
            host_part, port = published.groups()
            if port in DATA_PORTS and not host_part.startswith("127.0.0.1:"):
                found.append(
                    f"{where}: port {port} is published on every interface; bind 127.0.0.1"
                )
        for address, port in IPV4.findall(line):
            try:
                public = ipaddress.ip_address(address).is_global
            except ValueError:
                continue
            if public and (port or re.search(r"redis|anycast", line, re.IGNORECASE)):
                found.append(f"{where}: a public server address does not belong in the repository")
    return found


def main() -> int:
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], check=True, capture_output=True, text=True
    ).stdout.split("\0")
    found: list[str] = []
    for path in tracked:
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
