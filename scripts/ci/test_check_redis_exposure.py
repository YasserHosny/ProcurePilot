"""Stdlib-only tests for the Redis exposure check (ADR-030)."""

import unittest

import check_redis_exposure as check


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
        for entry in ('- "6379:6379"', "- 6379:6379", '- "0.0.0.0:6379:6379/tcp"', "- '5432:5432'"):
            self.assertTrue(check.problems("docker-compose.yml", f"      {entry}"), entry)

    def test_loopback_and_web_ports_pass(self) -> None:
        for entry in ('- "127.0.0.1:6379:6379"', '- "8000:8000"', '- "4200:80"'):
            self.assertEqual(check.problems("docker-compose.yml", f"      {entry}"), [], entry)

    def test_a_public_address_fails(self) -> None:
        self.assertTrue(check.problems("docs/x.md", "the Anycast IP (e.g. `8.8.8.8`)"))
        self.assertTrue(check.problems("docs/x.md", "connect to 8.8.8.8:6379"))

    def test_versions_and_private_addresses_pass(self) -> None:
        for line in ("supabase/postgres:17.6.1.136 container", "Redis listens on 10.1.2.3:6379"):
            self.assertEqual(check.problems("docs/x.md", line), [], line)


if __name__ == "__main__":
    unittest.main()
