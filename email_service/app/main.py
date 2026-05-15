"""Orquestração: config, logging, scheduler."""

from __future__ import annotations

import logging

from app.config import Config
from app.logger import setup_logging
from app.scheduler import run_scheduler
from app.utils import load_processed_hashes


def run_application() -> None:
    cfg = Config.load()
    log = setup_logging(cfg.logs_dir)
    log.info(
        "Email ticket service iniciado imap=%s:%s pasta=%s smtp=%s:%s envio_smtp=%s intervalo_s=%s api_chamados=%s provedor=%s",
        cfg.email_host,
        cfg.imap_port,
        cfg.email_folder,
        cfg.smtp_host or "(vazio)",
        cfg.smtp_port,
        "ligado" if cfg.smtp_enabled else "desligado",
        cfg.poll_interval,
        "ligada" if cfg.ticket_api_enabled else "desligada (somente JSON)",
        cfg.ticket_provider,
    )
    log.info(
        "Autenticação IMAP: %s",
        "OAuth2 Microsoft (client credentials -> XOAUTH2)"
        if cfg.email_auth == "oauth2_m365"
        else "usuário + senha",
    )
    log.debug("Mailbox IMAP: %s", cfg.email_user)
    if cfg.email_auth == "oauth2_m365" and cfg.smtp_enabled:
        log.warning(
            "SMTP_ENABLED está ligado com EMAIL_AUTH=oauth2_m365: o envio por SMTP não usa este token; "
            "defina SMTP_ENABLED=false no .env ou ocorrerão erros nas notificações SMTP."
        )

    processed = load_processed_hashes(cfg.dedup_file)
    if cfg.dedup_enabled:
        log.info("Anti-duplicidade ativo (%s hashes carregados)", len(processed))

    run_scheduler(cfg, processed)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_application()
