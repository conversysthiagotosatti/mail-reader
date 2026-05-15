"""
Integração e-mail (Graph) → chamados no backend Conversys via webhook HTTP.

Endpoint: ``POST {base}/api/v1/helpdesk/email-ingest/chamado/``

Autenticação: ``Authorization: Bearer <access>`` obtido com ``get_conversys_bearer_token()``
(``CONVERSYS_ACCESS_TOKEN`` ou ``POST …/auth/novo_login/`` com username, password, cliente).

No servidor, o fallback do solicitante (quando ``from_email`` não casa com um User) usa o PK do
utilizador do JWT se o corpo omitir ``default_solicitante_user_id`` (ver ``HelpdeskEmailChamadoCreateView``).

Opcional no ``.env``: ``CONVERSYS_EMAIL_INGEST_TOKEN`` — enviado como ``X-Helpdesk-Email-Chamado-Token``
em conjunto com o Bearer (integrações híbridas).
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from app import graph_mail

_ROOT = Path(__file__).resolve().parent.parent
_DEDUP_PATH = _ROOT / "data" / "graph_chamados_conversys_ids.txt"
_jwt_cache: dict[str, Any] = {"access": "", "until_mono": 0.0}


def _load_env() -> None:
    load_dotenv(_ROOT / ".env")


def _dedup_load() -> set[str]:
    if not _DEDUP_PATH.exists():
        return set()
    text = _DEDUP_PATH.read_text(encoding="utf-8", errors="replace")
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def _dedup_add(message_id: str) -> None:
    _DEDUP_PATH.parent.mkdir(parents=True, exist_ok=True)
    ids = _dedup_load()
    ids.add(message_id)
    _DEDUP_PATH.write_text("\n".join(sorted(ids)) + "\n", encoding="utf-8")


def strip_html(html: str, max_len: int = 50_000) -> str:
    if not html:
        return ""
    t = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", html)
    t = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:max_len]


def _int_env(name: str) -> int | None:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _softdesk_default_categoria_codigo() -> int | None:
    """
    Código Softdesk (``Categoria.codigo_integracao``) enviado no webhook.
    Padrão 6; ``0`` ou vazio explícito ``CONVERSYS_SOFTDESK_DEFAULT_CATEGORIA_CODIGO=`` desativa o envio.
    """
    raw = (os.getenv("CONVERSYS_SOFTDESK_DEFAULT_CATEGORIA_CODIGO") or "").strip()
    if raw == "0":
        return None
    if raw == "":
        return 6
    try:
        v = int(raw)
        return v if v > 0 else None
    except ValueError:
        return 6


def _email_ingest_path() -> str:
    p = (os.getenv("CONVERSYS_EMAIL_INGEST_PATH") or "/api/v1/helpdesk/email-ingest/chamado/").strip()
    if not p.startswith("/"):
        p = "/" + p
    return p


def _auth_login_path() -> str:
    p = (os.getenv("CONVERSYS_AUTH_LOGIN_PATH") or "/api/v1/auth/novo_login/").strip()
    if not p.startswith("/"):
        p = "/" + p
    return p


def clear_conversys_jwt_cache() -> None:
    """Limpa o JWT em memória (ex.: após 401)."""
    _jwt_cache["access"] = ""
    _jwt_cache["until_mono"] = 0.0


def get_conversys_bearer_token() -> tuple[str | None, str | None]:
    """
    Token JWT ``access`` para o Django (inclui o webhook ``email-ingest/chamado``).

    Ordem: ``CONVERSYS_ACCESS_TOKEN`` no ``.env``; senão ``POST …/auth/novo_login/`` com
    ``CONVERSYS_USERNAME``, ``CONVERSYS_PASSWORD`` e ``CONVERSYS_CLIENTE_CONVERSYS_ID`` (corpo ``cliente``).

    Resposta esperada do backend: JSON com chave ``access`` (SimpleJWT).
    """
    _load_env()
    manual = (os.getenv("CONVERSYS_ACCESS_TOKEN") or "").strip()
    if manual:
        return manual, None

    base = (os.getenv("CONVERSYS_API_BASE_URL") or "").strip().rstrip("/")
    username = (os.getenv("CONVERSYS_USERNAME") or "").strip()
    password = os.getenv("CONVERSYS_PASSWORD") or ""
    cliente = _int_env("CONVERSYS_CLIENTE_CONVERSYS_ID")
    if not base or not username or not password or not cliente:
        return None, (
            "JWT: defina CONVERSYS_ACCESS_TOKEN ou "
            "CONVERSYS_USERNAME + CONVERSYS_PASSWORD + CONVERSYS_CLIENTE_CONVERSYS_ID (cliente no novo_login)."
        )

    ttl_raw = (os.getenv("CONVERSYS_TOKEN_CACHE_SECONDS") or "1500").strip()
    try:
        ttl = max(60, int(ttl_raw))
    except ValueError:
        ttl = 1500

    now = time.monotonic()
    cached = (_jwt_cache.get("access") or "").strip()
    if cached and now < float(_jwt_cache.get("until_mono") or 0.0):
        return cached, None

    url = f"{base}{_auth_login_path()}"
    r = requests.post(
        url,
        json={"username": username, "password": password, "cliente": cliente},
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=60,
    )
    if r.status_code != 200:
        return None, f"novo_login HTTP {r.status_code}: {(r.text or '')[:600]}"

    try:
        data = r.json()
    except json.JSONDecodeError:
        return None, "novo_login: resposta não-JSON"
    if not isinstance(data, dict):
        return None, "novo_login: corpo inválido"
    access = (data.get("access") or "").strip()
    if not access:
        return None, "novo_login: campo access em falta na resposta"

    _jwt_cache["access"] = access
    _jwt_cache["until_mono"] = now + float(ttl)
    return access, None


def _extract_from_email(from_label: str) -> str:
    s = (from_label or "").strip()
    m = re.search(r"<([^>]+@[^>]+)>", s)
    if m:
        return m.group(1).strip().lower()
    if "@" in s:
        return s.lower().split()[-1].strip("<>")[:254]
    return ""


def conversys_settings() -> dict[str, Any] | None:
    """
    Configuração para o webhook: base URL, cliente, JWT (via env / novo_login).
    ``default_solicitante_user_id`` no corpo é opcional — o Django resolve com o utilizador do JWT.
    """
    _load_env()
    base = (os.getenv("CONVERSYS_API_BASE_URL") or "").strip().rstrip("/")
    cliente = _int_env("CONVERSYS_CLIENTE_CONVERSYS_ID")
    if not base or not cliente:
        return None

    manual = (os.getenv("CONVERSYS_ACCESS_TOKEN") or "").strip()
    user = (os.getenv("CONVERSYS_USERNAME") or "").strip()
    password = os.getenv("CONVERSYS_PASSWORD") or ""
    if not manual and (not user or not password):
        return None

    def_sol = _int_env("CONVERSYS_DEFAULT_SOLICITANTE_USER_ID")
    return {
        "base_url": base,
        "cliente_conversys": cliente,
        "email_ingest_token": (os.getenv("CONVERSYS_EMAIL_INGEST_TOKEN") or "").strip(),
        "default_solicitante_user_id": def_sol,
        "solicitante_id": _int_env("CONVERSYS_SOLICITANTE_ID"),
        "prioridade": (os.getenv("CONVERSYS_PRIORIDADE") or "MEDIA").strip() or "MEDIA",
        "status_config_id": _int_env("CONVERSYS_STATUS_CONFIG_ID"),
        "mark_read_after": (os.getenv("CONVERSYS_MARK_GRAPH_READ", "true").lower() in ("1", "true", "yes")),
        "softdesk_default_categoria_codigo": _softdesk_default_categoria_codigo(),
    }


def conversys_config_error_message() -> str:
    _load_env()
    base = (os.getenv("CONVERSYS_API_BASE_URL") or "").strip()
    cliente = _int_env("CONVERSYS_CLIENTE_CONVERSYS_ID")
    manual = (os.getenv("CONVERSYS_ACCESS_TOKEN") or "").strip()
    user = (os.getenv("CONVERSYS_USERNAME") or "").strip()
    password = (os.getenv("CONVERSYS_PASSWORD") or "").strip()
    missing: list[str] = []
    if not base:
        missing.append("CONVERSYS_API_BASE_URL")
    if not cliente:
        missing.append("CONVERSYS_CLIENTE_CONVERSYS_ID")
    if not manual and (not user or not password):
        missing.append("CONVERSYS_ACCESS_TOKEN ou (CONVERSYS_USERNAME + CONVERSYS_PASSWORD) para novo_login")
    if missing:
        return "Em falta no .env: " + ", ".join(missing)
    return "Configuração inválida."


def _post_email_ingest_chamado(
    cfg: dict[str, Any],
    *,
    email_id: str,
    titulo: str,
    descricao: str,
    registro: dict[str, Any],
) -> tuple[int | None, str | None, str | None]:
    """
    POST webhook com Bearer JWT. Retorna (chamado_id, erro, motivo).
    """
    url = f"{cfg['base_url']}{_email_ingest_path()}"
    from_email = _extract_from_email(str(registro.get("from") or ""))

    body: dict[str, Any] = {
        "cliente_conversys": cfg["cliente_conversys"],
        "email_id": email_id,
        "titulo": titulo[:255],
        "descricao": descricao[:50_000],
        "registro": registro,
        "prioridade": cfg["prioridade"],
    }
    if from_email:
        body["from_email"] = from_email
    sid = cfg.get("solicitante_id")
    if sid is not None:
        body["solicitante_id"] = sid
    ds = cfg.get("default_solicitante_user_id")
    if ds is not None:
        body["default_solicitante_user_id"] = ds
    st = cfg.get("status_config_id")
    if st is not None:
        body["status_config_id"] = st
    sdc = cfg.get("softdesk_default_categoria_codigo")
    if sdc is not None:
        body["SOFTDESK_DEFAULT_CATEGORIA_CODIGO"] = int(sdc)

    r: requests.Response | None = None
    for attempt in range(2):
        access, terr = get_conversys_bearer_token()
        if terr:
            return None, terr, None

        headers: dict[str, str] = {
            "Authorization": f"Bearer {access}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        xtok = (cfg.get("email_ingest_token") or "").strip()
        if xtok:
            headers["X-Helpdesk-Email-Chamado-Token"] = xtok

        r = requests.post(url, json=body, headers=headers, timeout=90)
        if r.status_code != 401:
            break
        clear_conversys_jwt_cache()
        if attempt == 1:
            break

    if r is None:
        return None, "Sem resposta do servidor", None

    if r.status_code in (200, 201):
        try:
            data = r.json()
        except json.JSONDecodeError:
            return None, "Resposta não-JSON", None
        if not isinstance(data, dict):
            return None, "Resposta inválida", None
        chamado = data.get("chamado") or {}
        cid = chamado.get("id")
        motivo = data.get("motivo")
        if isinstance(cid, int):
            return cid, None, str(motivo or "")
        return None, str(data)[:600], None

    return None, f"HTTP {r.status_code}: {(r.text or '')[:800]}", None


def _titulo_descricao_from_summary(m: dict[str, Any]) -> tuple[str, str]:
    titulo = (m.get("subject") or "(sem assunto)")[:255]
    raw_body = m.get("body") or ""
    desc = strip_html(raw_body)
    header = f"De: {m.get('from') or ''}\nRecebido: {m.get('receivedDateTime') or ''}\n\n"
    return titulo, header + desc


def integrate_one_graph_message(graph_message_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": False,
        "error": None,
        "skipped_config": False,
        "skipped": False,
        "graph_message_id": (graph_message_id or "").strip(),
        "chamado_id": None,
        "motivo": None,
    }
    mid = out["graph_message_id"]
    if not mid:
        out["error"] = "graph_message_id em falta"
        return out

    cfg = conversys_settings()
    if not cfg:
        out["error"] = conversys_config_error_message()
        out["skipped_config"] = True
        return out

    if mid in _dedup_load():
        out["skipped"] = True
        out["error"] = "Este e-mail já foi integrado neste serviço (dedup local)."
        return out

    _load_env()
    mailbox = (os.getenv("EMAIL_USER") or "").strip()
    if not mailbox:
        out["error"] = "EMAIL_USER em falta"
        return out

    access, err = graph_mail.obtain_graph_access_token()
    if err:
        out["error"] = err
        return out

    m, err2 = graph_mail.get_graph_message_by_id(mailbox, access, mid)
    if err2 or not m:
        out["error"] = err2 or "Mensagem não encontrada"
        return out

    titulo, desc = _titulo_descricao_from_summary(m)
    registro = dict(m)
    chamado_id, err3, motivo = _post_email_ingest_chamado(
        cfg,
        email_id=mid,
        titulo=titulo,
        descricao=desc,
        registro=registro,
    )
    if err3:
        out["error"] = err3
        return out

    _dedup_add(mid)
    if cfg.get("mark_read_after"):
        graph_mail.mark_graph_message_read(mailbox, access, mid)

    out["ok"] = True
    out["chamado_id"] = chamado_id
    out["motivo"] = motivo
    return out


def integrate_unread_graph_to_conversys(top: int = 15) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": False,
        "error": None,
        "skipped_config": False,
        "results": [],
    }
    cfg = conversys_settings()
    if not cfg:
        out["error"] = conversys_config_error_message()
        out["skipped_config"] = True
        return out

    snap = graph_mail.fetch_graph_unread_messages(top=top)
    if not snap.get("ok"):
        out["error"] = snap.get("error") or "Falha ao ler Graph"
        return out

    access = snap.get("access_token")
    mailbox = snap.get("mailbox") or ""
    messages = snap.get("messages") or []
    if not access or not mailbox:
        out["error"] = "Token ou caixa Graph em falta"
        return out

    done = _dedup_load()
    for m in messages:
        mid = (m.get("id") or "").strip()
        if not mid or mid in done:
            out["results"].append(
                {"graph_message_id": mid or None, "skipped": True, "reason": "dedup local ou sem id"}
            )
            continue

        titulo, desc = _titulo_descricao_from_summary(m)
        cid, err, motivo = _post_email_ingest_chamado(
            cfg,
            email_id=mid,
            titulo=titulo,
            descricao=desc,
            registro=dict(m),
        )
        if err:
            out["results"].append({"graph_message_id": mid, "ok": False, "error": err})
            continue

        _dedup_add(mid)
        if cfg.get("mark_read_after"):
            graph_mail.mark_graph_message_read(mailbox, access, mid)

        out["results"].append(
            {"graph_message_id": mid, "ok": True, "chamado_id": cid, "motivo": motivo}
        )

    out["ok"] = True
    return out
