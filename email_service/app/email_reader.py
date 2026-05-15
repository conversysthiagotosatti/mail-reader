"""IMAP SSL: fetch UNSEEN, decode bodies, mark as read."""

from __future__ import annotations

import imaplib
import logging
import socket
from contextlib import contextmanager
from typing import Generator, Iterator

from app.config import Config
from app.m365_oauth import get_app_access_token

logger = logging.getLogger("email_service.email_reader")


def _imap_auth_hint(host: str) -> str:
    h = (host or "").lower()
    if "gmail" in h:
        return (
            "Dica Gmail: ative IMAP nas configurações da conta e use uma 'Senha de app' "
            "se tiver 2FA (a senha normal da conta não funciona)."
        )
    if "office365" in h or "outlook" in h:
        return (
            "Microsoft 365 / Outlook: o tenant pode bloquear login IMAP só com usuário+senha. "
            "Peça ao administrador: (1) caixa com IMAP ativado; (2) se a política permitir, "
            "senha de aplicativo para o usuário; (3) ou desativar 'Security defaults' / exceção para IMAP legado — "
            "muitas empresas exigem OAuth2 (use EMAIL_AUTH=oauth2_m365 no .env)."
        )
    return "Confira se o provedor exige senha de aplicativo em vez da senha do webmail."


def _imap_oauth_m365_hint() -> str:
    return (
        "OAuth2 (client credentials): permissão de aplicativo IMAP.AccessAsApp no Exchange Online, "
        "consentimento de administrador e Application Access Policy (Exchange) permitindo este app "
        "para o mailbox em EMAIL_USER. Confira M365_TENANT_ID (ID do locatário no Entra ID)."
    )


def _imap_error_message(err: imaplib.IMAP4.error) -> str:
    if not err.args:
        return "LOGIN falhou."
    first = err.args[0]
    if isinstance(first, bytes):
        return first.decode("utf-8", errors="replace").strip()
    return str(first).strip()


@contextmanager
def imap_connection(cfg: Config) -> Generator[imaplib.IMAP4_SSL, None, None]:
    hlow = (cfg.email_host or "").lower()
    if hlow.startswith("smtp.") and "imap" not in hlow:
        raise RuntimeError(
            "IMAP/CONFIG: EMAIL_HOST parece ser de envio (SMTP), ex. smtp.office365.com. "
            "Para ler a caixa use o host IMAP (Microsoft 365: outlook.office365.com) e IMAP_PORT=993."
        )
    if cfg.imap_port in (25, 465, 587, 2525):
        raise RuntimeError(
            "IMAP/CONFIG: IMAP_PORT parece ser uma porta SMTP (%s). "
            "Use IMAP_PORT=993 para leitura; porta de envio vai em EMAIL_PORT/SMTP_PORT (ex.: 587)."
            % (cfg.imap_port,)
        )
    try:
        conn = imaplib.IMAP4_SSL(cfg.email_host, cfg.imap_port)
    except socket.gaierror as e:
        raise RuntimeError(
            "IMAP/DNS: não foi possível resolver o servidor '%s' (Windows 11001 / getaddrinfo). "
            "Use só o hostname em EMAIL_HOST (ex.: imap.gmail.com), sem https://. "
            "Se for um domínio de exemplo (imap.seudominio.com), troque pelo servidor real do seu e-mail."
            % (cfg.email_host,)
        ) from e
    except OSError as e:
        raise RuntimeError(
            "IMAP/REDE: falha ao abrir conexão com %s:%s — %s"
            % (cfg.email_host, cfg.imap_port, e)
        ) from e
    try:
        if cfg.email_auth == "oauth2_m365":
            access = get_app_access_token(
                cfg.m365_tenant_id,
                cfg.m365_client_id,
                cfg.m365_client_secret,
            )

            def _xoauth2(_: bytes) -> bytes:
                # imaplib base64-encodes o retorno do callback antes de enviar ao servidor.
                auth_str = "user=" + cfg.email_user + "\x01auth=Bearer " + access + "\x01\x01"
                return auth_str.encode("utf-8")

            typ, _ = conn.authenticate("XOAUTH2", _xoauth2)
            if typ != "OK":
                raise RuntimeError(
                    "IMAP/AUTH: XOAUTH2 não aceito (resposta não OK). " + _imap_oauth_m365_hint()
                )
        else:
            typ, _ = conn.login(cfg.email_user, cfg.email_pass)
            if typ != "OK":
                raise RuntimeError(
                    "IMAP/AUTH: o servidor não aceitou o LOGIN (resposta não OK). "
                    + _imap_auth_hint(cfg.email_host)
                )
    except imaplib.IMAP4.error as e:
        detail = _imap_error_message(e).rstrip(".")
        hint = (
            _imap_oauth_m365_hint()
            if cfg.email_auth == "oauth2_m365"
            else _imap_auth_hint(cfg.email_host)
        )
        raise RuntimeError(
            "IMAP/AUTH: falha no login IMAP para o usuário '%s' no host '%s'. "
            "Servidor: %s — %s"
            % (cfg.email_user, cfg.email_host, detail, hint)
        ) from e

    try:
        yield conn
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def _select_folder(conn: imaplib.IMAP4_SSL, folder: str) -> None:
    typ, _ = conn.select(folder, readonly=False)
    if typ != "OK":
        raise RuntimeError(f"IMAP SELECT failed for folder: {folder}")


def fetch_unseen_rfc822(conn: imaplib.IMAP4_SSL, folder: str) -> Iterator[tuple[bytes, bytes]]:
    """
    Yield (uid, raw_rfc822) for each UNSEEN message.
    uid is ASCII bytes for STORE commands.
    """
    _select_folder(conn, folder)
    typ, data = conn.search(None, "UNSEEN")
    if typ != "OK" or not data or not data[0]:
        return
    uids = data[0].split()
    for uid in uids:
        typ, parts = conn.fetch(uid, "(RFC822)")
        if typ != "OK" or not parts:
            logger.warning("FETCH failed for uid=%s", uid)
            continue
        raw: bytes | None = None
        for chunk in parts:
            if chunk is None:
                continue
            if isinstance(chunk, tuple) and len(chunk) >= 2 and isinstance(chunk[1], bytes):
                raw = chunk[1]
                break
            if isinstance(chunk, bytes) and chunk.startswith(b"RFC822"):
                continue
        if raw is None:
            logger.warning("Unexpected FETCH structure for uid=%s", uid)
            continue
        yield uid, raw


def mark_as_read(conn: imaplib.IMAP4_SSL, folder: str, uid: bytes) -> None:
    _select_folder(conn, folder)
    typ, _ = conn.store(uid, "+FLAGS", "\\Seen")
    if typ != "OK":
        raise RuntimeError(f"STORE \\Seen failed for uid={uid!r}")


def iter_unseen_messages(cfg: Config) -> Iterator[tuple[bytes, bytes]]:
    """Context-managed iteration over UNSEEN (uid, rfc822)."""
    with imap_connection(cfg) as conn:
        yield from fetch_unseen_rfc822(conn, cfg.email_folder)
