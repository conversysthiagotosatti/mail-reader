"""Parse MIME messages into structured ticket fields."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import Message
from email.policy import default as email_policy
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser


class _HTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4"):
            self._chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip > 0:
            self._skip -= 1
        if tag in ("p", "div", "table", "section"):
            self._chunks.append("\n")

    def handle_data(self, data):
        if self._skip == 0 and data:
            self._chunks.append(data)

    def text(self) -> str:
        raw = "".join(self._chunks)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def _strip_html(html: str) -> str:
    p = _HTMLToText()
    try:
        p.feed(html)
        p.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)
    return p.text()


def _decode_payload(part: Message) -> str:
    charset = part.get_content_charset() or "utf-8"
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    for enc in (charset, "utf-8", "latin-1", "cp1252", "iso-8859-1"):
        try:
            return payload.decode(enc, errors="replace")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def _walk_text_parts(msg: Message) -> tuple[str, str]:
    """Return (plain, html) best-effort bodies."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if part.get_content_maintype() == "multipart":
                continue
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            if ctype == "text/plain":
                plain_parts.append(_decode_payload(part))
            elif ctype == "text/html":
                html_parts.append(_decode_payload(part))
    else:
        ctype = msg.get_content_type()
        raw = _decode_payload(msg)
        if ctype == "text/html":
            html_parts.append(raw)
        else:
            plain_parts.append(raw)

    return "\n".join(plain_parts).strip(), "\n".join(html_parts).strip()


def _decode_mime_header(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip()
    raw = str(value)
    chunks: list[str] = []
    for part, charset in decode_header(raw):
        if isinstance(part, bytes):
            chunks.append(part.decode(charset or "utf-8", errors="replace"))
        else:
            chunks.append(part)
    return "".join(chunks).strip()


def _subject_and_from(msg: Message) -> tuple[str, str]:
    subj = _decode_mime_header(msg.get("Subject"))
    from_ = _decode_mime_header(msg.get("From"))
    return subj, from_


def _message_date(msg: Message) -> str:
    raw = msg.get("Date")
    if not raw:
        return format_datetime(datetime.now(timezone.utc))
    try:
        dt = parsedate_to_datetime(str(raw))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return format_datetime(dt)
    except (TypeError, ValueError, OverflowError):
        return str(raw)


def parse_email_bytes(raw: bytes) -> dict:
    """
    Build structured dict: titulo, descricao, remetente, data, message_id (internal).
    """
    msg = message_from_bytes(raw, policy=email_policy)
    titulo, remetente = _subject_and_from(msg)
    plain, html = _walk_text_parts(msg)

    if plain:
        descricao = plain
    elif html:
        descricao = _strip_html(html)
    else:
        descricao = ""

    if not descricao.strip():
        descricao = f"(Sem corpo) Assunto: {titulo or '(sem assunto)'}"

    mid = (msg.get("Message-ID") or "").strip()

    return {
        "titulo": titulo or "(sem assunto)",
        "descricao": descricao.strip(),
        "remetente": remetente,
        "data": _message_date(msg),
        "message_id": mid,
    }


def mock_parse_email_bytes(raw: bytes) -> dict:
    """Test double: fixed shape without full MIME parsing."""
    return {
        "titulo": "Mock Ticket",
        "descricao": raw.decode("utf-8", errors="replace")[:500] or "empty",
        "remetente": "mock@example.com",
        "data": "Mon, 1 Jan 2024 00:00:00 +0000",
        "message_id": "<mock@id>",
    }


def keyword_priority(titulo: str, descricao: str) -> str:
    """Optional rule-based priority (placeholder for IA)."""
    blob = f"{titulo} {descricao}".lower()
    if any(x in blob for x in ("urgente", "critical", "down", "indisponível")):
        return "alta"
    if any(x in blob for x in ("problema", "erro", "falha")):
        return "media"
    return "baixa"
