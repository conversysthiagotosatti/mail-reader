"""Envio SMTP (STARTTLS, porta típica 587) com logs passo a passo."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Sequence

from app.config import Config

logger = logging.getLogger("email_service.smtp")


def send_smtp_message(
    cfg: Config,
    *,
    subject: str,
    body: str,
    to_addrs: str | Sequence[str],
) -> None:
    if cfg.email_auth == "oauth2_m365":
        raise RuntimeError(
            "SMTP: envio com EMAIL_AUTH=oauth2_m365 não está implementado; "
            "desative SMTP_ENABLED ou use EMAIL_AUTH=password para o envio."
        )
    if not cfg.smtp_host.strip():
        raise RuntimeError("SMTP: defina SMTP_HOST (ou use caixa Microsoft 365 / Outlook para inferência).")
    recipients = [to_addrs] if isinstance(to_addrs, str) else list(to_addrs)
    recipients = [r.strip() for r in recipients if r and str(r).strip()]
    if not recipients:
        raise RuntimeError("SMTP: nenhum destinatário (SMTP_TO / lista vazia).")

    logger.info(
        "SMTP | passo 1/5 | Abrir ligação a %s:%s (timeout 90s)",
        cfg.smtp_host,
        cfg.smtp_port,
    )
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=90) as smtp:
        logger.info("SMTP | passo 2/5 | EHLO inicial")
        smtp.ehlo()
        logger.info("SMTP | passo 3/5 | STARTTLS + EHLO após TLS")
        ctx = ssl.create_default_context()
        smtp.starttls(context=ctx)
        smtp.ehlo()
        logger.info("SMTP | passo 4/5 | LOGIN como %s", cfg.email_user)
        smtp.login(cfg.email_user, cfg.email_pass)
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg.email_user
        msg["To"] = ", ".join(recipients)
        msg.set_content(body)
        logger.info(
            "SMTP | passo 5/5 | Enviar mensagem (MAIL FROM / RCPT / DATA) para %s",
            recipients,
        )
        smtp.send_message(msg)
    logger.info("SMTP | concluído | Sessão terminada com sucesso")


def send_processed_summary(cfg: Config, parsed: dict) -> None:
    """Notificação opcional após processar um e-mail (modo só JSON)."""
    titulo = (parsed.get("titulo") or "").strip() or "(sem assunto)"
    subj = "[Mail-reader] E-mail processado: " + titulo[:200]
    body = (
        "Resumo do item lido pela caixa configurada em EMAIL_USER.\n\n"
        f"Título: {parsed.get('titulo')}\n"
        f"De: {parsed.get('remetente')}\n"
        f"Data: {parsed.get('data')}\n"
        f"Message-ID: {parsed.get('message_id')}\n\n"
        f"{(parsed.get('descricao') or '')[:6000]}"
    )
    send_smtp_message(cfg, subject=subj, body=body, to_addrs=cfg.smtp_notify_to)
