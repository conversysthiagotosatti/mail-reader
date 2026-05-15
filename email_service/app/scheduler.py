"""Poll loop: IMAP -> parse -> ticket API -> mark read; optional dedup."""

from __future__ import annotations

import json
import logging
import time
from collections import deque

import schedule

from app import email_reader, smtp_sender
from app.config import Config
from app.control_state import is_auto_poll_enabled, try_consume_manual_poll
from app.parser import parse_email_bytes
from app.ticket_service import create_ticket
from app.status_store import record_parsed_email, record_poll_cycle
from app.utils import (
    append_processed_hash,
    enrich_with_ai,
    extract_email_address,
    format_imap_exception_for_ui,
    is_sender_allowed,
    load_processed_hashes,
    looks_like_spam,
    stable_email_hash,
)

logger = logging.getLogger("email_service.scheduler")

# Fila interna: mensagens buscadas neste ciclo (processamento serial)
_processing_queue: deque[tuple[bytes, bytes]] = deque()


def poll_once(cfg: Config, processed_hashes: set[str]) -> None:
    """Single IMAP cycle: fetch UNSEEN, enqueue, process each, mark read on success or skip."""
    cycle_t0 = time.perf_counter()
    unseen = 0
    err: str | None = None
    try:
        with email_reader.imap_connection(cfg) as conn:
            batch = list(email_reader.fetch_unseen_rfc822(conn, cfg.email_folder))
            unseen = len(batch)
            _processing_queue.clear()
            for item in batch:
                _processing_queue.append(item)

            while _processing_queue:
                uid, raw = _processing_queue.popleft()
                try:
                    _process_one_message(cfg, conn, uid, raw, processed_hashes)
                except Exception:
                    logger.exception("Failed processing uid=%s", uid)
    except RuntimeError as e:
        err = format_imap_exception_for_ui(e)
        if str(e).startswith("IMAP/"):
            logger.error("%s", e)
        else:
            logger.exception("IMAP poll cycle failed")
        raise
    except Exception as e:
        err = format_imap_exception_for_ui(e)
        logger.exception("IMAP poll cycle failed")
        raise
    finally:
        record_poll_cycle(
            duration_s=time.perf_counter() - cycle_t0,
            unseen_count=unseen,
            error=err,
        )
    logger.debug("Poll cycle total_s=%.3f", time.perf_counter() - cycle_t0)


def _process_one_message(
    cfg: Config,
    conn,
    uid: bytes,
    raw: bytes,
    processed_hashes: set[str],
) -> float:
    """Returns elapsed seconds for this message."""
    t0 = time.perf_counter()
    parsed = parse_email_bytes(raw)
    digest = stable_email_hash(
        parsed.get("message_id"),
        parsed["titulo"],
        parsed["remetente"],
        parsed["data"],
    )

    if cfg.dedup_enabled and digest in processed_hashes:
        logger.info("Skip duplicate hash=%s titulo=%s", digest[:12], parsed["titulo"][:80])
        email_reader.mark_as_read(conn, cfg.email_folder, uid)
        return time.perf_counter() - t0

    if not is_sender_allowed(parsed["remetente"], cfg.senders_whitelist):
        logger.info(
            "Skip sender not in whitelist: %s",
            extract_email_address(parsed["remetente"]),
        )
        email_reader.mark_as_read(conn, cfg.email_folder, uid)
        return time.perf_counter() - t0

    if looks_like_spam(parsed["titulo"], parsed["descricao"], cfg.spam_keywords):
        logger.info("Skip spam-like message titulo=%s", parsed["titulo"][:80])
        email_reader.mark_as_read(conn, cfg.email_folder, uid)
        return time.perf_counter() - t0

    parsed = enrich_with_ai(parsed)

    if not cfg.ticket_api_enabled:
        record_parsed_email(parsed)
        blob = json.dumps(
            {
                "titulo": parsed.get("titulo"),
                "descricao": parsed.get("descricao"),
                "remetente": parsed.get("remetente"),
                "data": parsed.get("data"),
                "message_id": parsed.get("message_id"),
            },
            ensure_ascii=False,
        )
        logger.info(
            "Email (somente JSON, API desligada): %s%s",
            blob[:1800],
            "…" if len(blob) > 1800 else "",
        )
        if cfg.smtp_enabled:
            try:
                smtp_sender.send_processed_summary(cfg, parsed)
            except Exception as e:
                logger.error("SMTP: falha ao notificar por e-mail — %s", e)
    else:
        resp = create_ticket(cfg, parsed)
        if resp.status_code >= 400:
            logger.error(
                "API error status=%s titulo=%s response=%s",
                resp.status_code,
                parsed["titulo"][:120],
                resp.text[:800],
            )
            return time.perf_counter() - t0

    if cfg.dedup_enabled:
        processed_hashes.add(digest)
        append_processed_hash(cfg.dedup_file, digest)

    email_reader.mark_as_read(conn, cfg.email_folder, uid)
    elapsed = time.perf_counter() - t0
    logger.info(
        "Processed email titulo=%s remetente=%s tempo_s=%.3f",
        parsed["titulo"][:120],
        extract_email_address(parsed["remetente"]),
        elapsed,
    )
    return elapsed


def run_scheduler(cfg: Config, processed_hashes: set[str] | None = None) -> None:
    """Agenda poll a cada POLL_INTERVAL; respeita control.json (auto on/off e puxar agora)."""
    hashes = processed_hashes if processed_hashes is not None else load_processed_hashes(cfg.dedup_file)

    def job():
        try:
            if not is_auto_poll_enabled():
                return
            live_cfg = Config.load()
            poll_once(live_cfg, hashes)
        except ValueError as e:
            logger.error("Configuração inválida ou incompleta: %s", e)
        except RuntimeError as e:
            if str(e).startswith("IMAP/"):
                logger.error("%s", e)
            else:
                logger.exception("Scheduled job error")
        except Exception:
            logger.exception("Scheduled job error")

    schedule.clear()
    last_interval = max(5, int(cfg.poll_interval))

    def reschedule_if_needed() -> None:
        nonlocal last_interval
        try:
            live = Config.load()
            iv = max(5, int(live.poll_interval))
            if iv != last_interval:
                schedule.clear()
                last_interval = iv
                schedule.every(last_interval).seconds.do(job)
                logger.info("Intervalo de poll atualizado para %s s", last_interval)
        except ValueError:
            pass

    schedule.every(last_interval).seconds.do(job)
    logger.info(
        "Scheduler iniciado intervalo_s=%s (por defeito só poll manual pelo painel; auto opcional em data/control.json)",
        last_interval,
    )
    if is_auto_poll_enabled():
        job()
    else:
        logger.info("Ciclo automático desligado — use o painel «Puxar e-mails agora».")

    while True:
        schedule.run_pending()
        reschedule_if_needed()
        if try_consume_manual_poll():
            try:
                live_cfg = Config.load()
                logger.info("Poll manual solicitado pelo painel.")
                poll_once(live_cfg, hashes)
            except ValueError as e:
                logger.error("Configuração inválida ou incompleta: %s", e)
            except RuntimeError as e:
                if str(e).startswith("IMAP/"):
                    logger.error("%s", e)
                else:
                    logger.exception("Erro no poll manual")
            except Exception:
                logger.exception("Erro no poll manual")
        time.sleep(1)
