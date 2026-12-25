"""Tests for the Redis exposure check (ADR-030). Needs PyYAML, like the check itself."""

import subprocess
import unittest
from unittest import mock

import check_redis_exposure as check


def compose(ports: str) -> str:
    return f"services:\n  redis:\n    image: redis\n    ports:\n{ports}"


class CheckRedisExposureTests(unittest.TestCase):
    def test_plain_redis_to_another_host_fails(self) -> None:
        for url in ("redis://203.0.113.9:6379/0", "redis://:pw@redis.example.com:6379/0"):
            self.assertTrue(check.problems("docs/x.md", f"REDIS_URL={url}"), url)

    def test_local_and_encrypted_urls_pass(self) -> None:
        for url in (
            "redis://localhost:6379/0",
            "redis://redis:6379/0",
            "rediss://app:pw@redis.example.com:6379/0",
        ):
            self.assertEqual(check.problems("docs/x.md", f"REDIS_URL={url}"), [], url)

    def test_a_data_port_published_on_every_interface_fails(self) -> None:
        for ports in (
            '      - "6379:6379"',
            "      - 6379:6379",
            '      - "6379"',
            "      - 6379",
            '      - "0.0.0.0:6379:6379/tcp"',
            '      - "${REDIS_PORT:-6379}:6379"',
            '      - "6370-6380:6370-6380"',
            "      - '5432:5432'",
            '      - target: 6379\n        published: "6379"',
            "      - target: 6379\n        host_ip: 0.0.0.0",
        ):
            for name in ("docker-compose.yml", "infra/compose.prod.yaml"):
                self.assertTrue(check.problems(name, compose(ports)), ports)

    def test_loopback_and_web_ports_pass(self) -> None:
        for ports in (
            '      - "127.0.0.1:6379:6379"',
            '      - "127.0.0.1:${REDIS_PORT:-6379}:6379"',
            '      - "[::1]:6379:6379"',
            '      - target: 6379\n        published: "6379"\n        host_ip: 127.0.0.1',
            '      - "8000:8000"',
            '      - "4200:80"',
            '      - "6379:8000"',
        ):
            self.assertEqual(check.problems("docker-compose.yml", compose(ports)), [], ports)

    def test_file_names_are_read_as_utf8_on_every_system(self) -> None:
        listed = "docs/عرض.md\0docs/x.md\0".encode()
        done = subprocess.CompletedProcess([], 0, stdout=listed)
        with mock.patch.object(check.subprocess, "run", return_value=done) as run:
            self.assertEqual(check.tracked_files()[:2], ["docs/عرض.md", "docs/x.md"])
        self.assertNotIn("text", run.call_args.kwargs)

    def test_a_public_address_fails(self) -> None:
        self.assertTrue(check.problems("docs/x.md", "the Anycast IP (e.g. `8.8.8.8`)"))
        self.assertTrue(check.problems("docs/x.md", "connect to 8.8.8.8:6379"))

    def test_versions_and_private_addresses_pass(self) -> None:
        for line in ("supabase/postgres:17.6.1.136 container", "Redis listens on 10.1.2.3:6379"):
            self.assertEqual(check.problems("docs/x.md", line), [], line)


if __name__ == "__main__":
    unittest.main()
