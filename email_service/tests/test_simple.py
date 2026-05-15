"""Testes simples com mocks de parser e API."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock

from app.parser import mock_parse_email_bytes, parse_email_bytes, keyword_priority
from app.ticket_service import build_api_payload, mock_create_ticket
import imaplib

from app.utils import (
    extract_email_address,
    format_imap_exception_for_ui,
    is_sender_allowed,
    normalize_imap_hostname,
    stable_email_hash,
)


class TestMocks(unittest.TestCase):
    def test_mock_parser_shape(self):
        raw = b"Subject: X\r\n\r\nbody"
        d = mock_parse_email_bytes(raw)
        self.assertIn("titulo", d)
        self.assertIn("descricao", d)
        self.assertEqual(d["titulo"], "Mock Ticket")

    def test_mock_ticket_returns_201(self):
        cfg = MagicMock()
        cfg.api_url = "http://example"
        cfg.api_token = "t"
        r = mock_create_ticket(cfg, {"titulo": "a"})
        self.assertEqual(r.status_code, 201)


class TestImapErrorFormat(unittest.TestCase):
    def test_login_failed_bytes(self):
        exc = imaplib.IMAP4.error(b"LOGIN failed.")
        s = format_imap_exception_for_ui(exc)
        self.assertIn("LOGIN failed.", s)
        self.assertNotIn("b'", s)


class TestNormalizeHost(unittest.TestCase):
    def test_strip_url_prefix(self):
        self.assertEqual(normalize_imap_hostname("https://imap.mail.org/"), "imap.mail.org")
        self.assertEqual(normalize_imap_hostname("imaps://imap.gmail.com"), "imap.gmail.com")
        self.assertEqual(normalize_imap_hostname("imap.office365.com:993"), "imap.office365.com")


class TestUtils(unittest.TestCase):
    def test_stable_hash(self):
        h1 = stable_email_hash("<a>", "s", "f", "d")
        h2 = stable_email_hash("<a>", "s", "f", "d")
        self.assertEqual(h1, h2)

    def test_whitelist(self):
        self.assertTrue(is_sender_allowed("User <a@b.com>", frozenset()))
        self.assertTrue(is_sender_allowed("User <a@b.com>", frozenset({"a@b.com"})))
        self.assertFalse(is_sender_allowed("User <x@y.com>", frozenset({"a@b.com"})))

    def test_extract_email(self):
        self.assertEqual(extract_email_address("N <u@d.org>"), "u@d.org")


class TestParser(unittest.TestCase):
    def test_keyword_priority(self):
        self.assertEqual(keyword_priority("urgente", ""), "alta")
        self.assertEqual(keyword_priority("x", "erro no sistema"), "media")
        self.assertEqual(keyword_priority("oi", "ok"), "baixa")

    def test_parse_minimal_rfc822(self):
        raw = (
            b"From: a@b.com\r\n"
            b"To: c@d.com\r\n"
            b"Subject: =?UTF-8?B?VGVzdGU=?=\r\n"
            b"Message-ID: <id@test>\r\n"
            b"MIME-Version: 1.0\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            b"\r\n"
            b"Hello body\r\n"
        )
        d = parse_email_bytes(raw)
        self.assertEqual(d["titulo"], "Teste")
        self.assertIn("Hello body", d["descricao"])


class TestTicketPayload(unittest.TestCase):
    def test_generic_payload(self):
        cfg = MagicMock()
        cfg.ticket_provider = "generic"
        p = build_api_payload(
            cfg,
            {
                "titulo": "T",
                "descricao": "D",
                "remetente": "U <u@e.com>",
                "data": "now",
            },
        )
        self.assertEqual(p["titulo"], "T")
        self.assertEqual(p["email_solicitante"], "u@e.com")

    def test_create_ticket_retries(self):
        from app.config import Config
        from app.ticket_service import create_ticket

        mock_post = MagicMock(
            side_effect=[
                MagicMock(status_code=503, text="bad"),
                MagicMock(status_code=201, text="ok"),
            ]
        )
        sess = MagicMock()
        sess.post = mock_post
        cfg = MagicMock(
            spec=Config,
            api_url="https://api.test/chamados",
            api_token="tok",
            api_timeout=5.0,
            api_max_retries=3,
            ticket_provider="generic",
        )
        r = create_ticket(
            cfg,
            {
                "titulo": "T",
                "descricao": "D",
                "remetente": "u@e.com",
                "data": "d",
            },
            session=sess,
        )
        self.assertEqual(r.status_code, 201)
        self.assertEqual(mock_post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
