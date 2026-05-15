"""REST client for ticket creation with retries and provider-specific payloads."""

from __future__ import annotations

import logging
from typing import Any

import requests

from app.config import Config
from app.parser import keyword_priority
from app.utils import extract_email_address

logger = logging.getLogger("email_service.ticket")


def _build_payload_generic(parsed: dict) -> dict[str, Any]:
    prio = keyword_priority(parsed.get("titulo", ""), parsed.get("descricao", ""))
    return {
        "titulo": parsed["titulo"],
        "descricao": parsed["descricao"],
        "remetente": parsed["remetente"],
        "email_solicitante": extract_email_address(parsed.get("remetente", "")),
        "data": parsed["data"],
        "prioridade": prio,
    }


def _build_payload_softdesk(parsed: dict) -> dict[str, Any]:
    """Common Softdesk-style shape (adjust keys to your tenant API)."""
    base = _build_payload_generic(parsed)
    return {
        "assunto": base["titulo"],
        "descricao": base["descricao"],
        "usuario_email": base["email_solicitante"],
        "data_abertura": base["data"],
        "prioridade": base["prioridade"],
    }


def _build_payload_conversys(parsed: dict) -> dict[str, Any]:
    """Placeholder mapping for Conversys-style APIs."""
    base = _build_payload_generic(parsed)
    return {
        "TituloChamado": base["titulo"],
        "Texto": base["descricao"],
        "EmailUsuario": base["email_solicitante"],
        "DataRegistro": base["data"],
        "Prioridade": base["prioridade"],
    }


def build_api_payload(cfg: Config, parsed: dict) -> dict[str, Any]:
    p = cfg.ticket_provider
    if p == "softdesk":
        return _build_payload_softdesk(parsed)
    if p == "conversys":
        return _build_payload_conversys(parsed)
    return _build_payload_generic(parsed)


def create_ticket(cfg: Config, parsed: dict, session: requests.Session | None = None) -> requests.Response:
    """POST ticket with manual retries on 5xx/429 and network errors."""
    payload = build_api_payload(cfg, parsed)
    headers = {
        "Authorization": f"Bearer {cfg.api_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    own_session = session is None
    sess = session or requests.Session()
    last_resp: requests.Response | None = None
    last_exc: Exception | None = None

    for attempt in range(1, cfg.api_max_retries + 1):
        try:
            resp = sess.post(cfg.api_url, json=payload, headers=headers, timeout=cfg.api_timeout)
            last_resp = resp
            if resp.status_code < 500 and resp.status_code != 429:
                if own_session:
                    sess.close()
                return resp
            logger.warning(
                "API transient status=%s attempt=%s/%s body=%s",
                resp.status_code,
                attempt,
                cfg.api_max_retries,
                resp.text[:500],
            )
        except requests.RequestException as e:
            last_exc = e
            logger.warning("API request error attempt=%s/%s: %s", attempt, cfg.api_max_retries, e)

    if own_session:
        sess.close()
    if last_exc:
        raise last_exc
    if last_resp is not None:
        return last_resp
    raise RuntimeError("Ticket API failed after retries")


def mock_create_ticket(_cfg: Config, parsed: dict, **_kwargs) -> object:
    """Test double: returns a simple object with status_code 201."""
    class _R:
        status_code = 201
        text = "created"

    logger.info("mock_create_ticket payload keys=%s", list(parsed.keys()))
    return _R()
