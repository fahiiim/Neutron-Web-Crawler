"""Checks that the standalone renderer rejects local and private destinations."""

import socket
import unittest
from unittest.mock import patch

from spaces.renderer.url_safety import normalize_public_http_url


class TestRendererUrlSafety(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_local_addresses_and_non_web_ports(self):
        for url in (
            "http://127.0.0.1/admin",
            "http://[::1]/admin",
            "http://example.com:8080/",
            "https://user:password@example.com/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                await normalize_public_http_url(url)

    async def test_rejects_hostname_with_private_dns_answer(self):
        private_answer = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("10.0.0.8", 443),
        )
        with patch("spaces.renderer.url_safety.socket.getaddrinfo", return_value=[private_answer]):
            with self.assertRaises(ValueError):
                await normalize_public_http_url("https://public-looking.example/article")

    async def test_accepts_public_host_and_removes_fragment(self):
        public_answer = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("8.8.8.8", 443),
        )
        with patch("spaces.renderer.url_safety.socket.getaddrinfo", return_value=[public_answer]):
            normalized = await normalize_public_http_url("https://example.com/article#section")
        self.assertEqual(normalized, "https://example.com/article")


if __name__ == "__main__":
    unittest.main()
