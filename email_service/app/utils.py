"""Helpers: dedup hash, sender whitelist, simple spam heuristics, IMAP host cleanup."""

from __future__ import annotations

import hashlib
import re
from email.utils import parseaddr


def stable_email_hash(message_id: str | None, subject: str, remetente: str, date: str) -> str:
    """Deterministic hash for anti-duplicidade (same logical email -> same hash)."""
    mid = (message_id or "").strip()
    payload = f"{mid}|{subject}|{remetente}|{date}".encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()


def format_imap_exception_for_ui(exc: BaseException) -> str:
    """
    Converte imaplib.IMAP4.error (ex.: args em bytes) em texto legível para status/log.
    """
    import imaplib

    if isinstance(exc, imaplib.IMAP4.error):
        parts: list[str] = []
        for a in exc.args:
            if isinstance(a, bytes):
                parts.append(a.decode("utf-8", errors="replace"))
            elif a is not None:
                parts.append(str(a))
        body = " ".join(x.strip() for x in parts if str(x).strip()).strip() or "erro IMAP"
        return (
            "Falha IMAP: "
            + body
            + " — verifique EMAIL_USER, EMAIL_PASS (e senha de app, se for Gmail/Microsoft)."
        )
    return str(exc).strip()


def normalize_imap_hostname(host: str) -> str:
    """
    Remove prefixos comuns se o usuário colar URL no lugar do host.
    Ex.: https://imap.mail.com/ -> imap.mail.com ; imap.foo.com:993 -> imap.foo.com
    """
    h = (host or "").strip()
    if not h:
        return h
    low = h.lower()
    for prefix in ("imaps://", "imap://", "https://", "http://"):
        if low.startswith(prefix):
            h = h[len(prefix) :]
            low = h.lower()
            break
    h = h.rstrip("/").split("/", 1)[0]
    if h.count(":") == 1:
        left, right = h.rsplit(":", 1)
        if right.isdigit():
            h = left
    return h.strip()


def extract_email_address(from_header: str) -> str:
    """Return lowercased email from 'Name <addr@x>' or bare address."""
    _, addr = parseaddr(from_header or "")
    return (addr or from_header or "").strip().lower()


def is_sender_allowed(from_header: str, whitelist: frozenset[str]) -> bool:
    """If whitelist empty, all senders allowed; else address must be in whitelist."""
    if not whitelist:
        return True
    addr = extract_email_address(from_header)
    return addr in whitelist


_SPAM_RE = re.compile(r"\b(viagra|cialis|winner|click here|unsubscribe now)\b", re.I)


def looks_like_spam(subject: str, body: str, keywords: frozenset[str]) -> bool:
    """Lightweight checks; extend with SPAM_KEYWORDS in .env."""
    text = f"{subject}\n{body}".lower()
    for kw in keywords:
        if kw and kw in text:
            return True
    if _SPAM_RE.search(text):
        return True
    return False


def load_processed_hashes(path) -> set[str]:
    from pathlib import Path

    p = Path(path)
    if not p.exists():
        return set()
    try:
        return {line.strip() for line in p.read_text(encoding="utf-8").splitlines() if line.strip()}
    except OSError:
        return set()


def append_processed_hash(path, digest: str) -> None:
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(digest + "\n")


def enrich_with_ai(parsed: dict) -> dict:
    """
    Hook opcional para classificação por IA ou campos extras antes do POST.
    Por padrão retorna o mesmo dict; personalize aqui ou delegue a um módulo externo.
    """
    return parsed
