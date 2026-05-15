"""Microsoft Graph: token (client credentials) + listagem de mensagens."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    load_dotenv(_ROOT / ".env")


def _token_url(tenant_id: str) -> str:
    return f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"


def _graph_messages_endpoint(mailbox: str) -> str:
    base = "https://graph.microsoft.com/v1.0"
    user_seg = quote(mailbox, safe="@")
    return f"{base}/users/{user_seg}/messages"


def _sender_label(from_block: Any) -> str:
    if not isinstance(from_block, dict):
        return ""
    em = from_block.get("emailAddress") or {}
    if not isinstance(em, dict):
        return ""
    name = (em.get("name") or "").strip()
    addr = (em.get("address") or "").strip()
    if name and addr:
        return f"{name} <{addr}>"
    return addr or name


def _body_content(message: dict[str, Any]) -> str:
    body = message.get("body")
    if not isinstance(body, dict):
        return ""
    return (body.get("content") or "").strip()


def _summarize_message(m: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": m.get("id") or "",
        "from": _sender_label(m.get("from")),
        "subject": m.get("subject") or "",
        "body": _body_content(m),
        "isRead": bool(m.get("isRead")),
        "receivedDateTime": m.get("receivedDateTime") or "",
    }


def obtain_graph_access_token() -> tuple[str | None, str | None]:
    """(access_token, error_message)."""
    _load_env()
    tenant = (os.getenv("M365_TENANT_ID") or "").strip()
    client_id = (os.getenv("M365_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("M365_CLIENT_SECRET") or "").strip()
    if not all([tenant, client_id, client_secret]):
        return None, "M365_TENANT_ID, M365_CLIENT_ID ou M365_CLIENT_SECRET em falta"
    tr = requests.post(
        _token_url(tenant),
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "https://graph.microsoft.com/.default",
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=60,
    )
    if not tr.ok:
        return None, f"Token HTTP {tr.status_code}: {(tr.text or '')[:800]}"
    access = (tr.json() or {}).get("access_token")
    if not access:
        return None, "Resposta de token sem access_token"
    return str(access), None


def list_graph_messages(
    mailbox: str,
    access_token: str,
    *,
    top: int = 25,
    only_unread: bool = False,
    order: str = "desc",
) -> tuple[list[dict[str, Any]], str | None]:
    """Lista mensagens; retorna (lista resumida, erro)."""
    url = _graph_messages_endpoint(mailbox)
    od = "asc" if order.lower() == "asc" else "desc"
    params: dict[str, Any] = {
        "$top": min(999, max(1, top)),
        "$orderby": f"receivedDateTime {od}",
        "$select": "id,subject,from,body,isRead,receivedDateTime",
    }
    if only_unread:
        params["$filter"] = "isRead eq false"
    r = requests.get(
        url,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        params=params,
        timeout=90,
    )
    if not r.ok:
        return [], f"Mensagens HTTP {r.status_code}: {(r.text or '')[:800]}"
    data = r.json()
    values = data.get("value") or []
    out: list[dict[str, Any]] = []
    for m in values:
        if isinstance(m, dict):
            out.append(_summarize_message(m))
    return out, None


def get_graph_message_by_id(
    mailbox: str,
    access_token: str,
    message_id: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """GET uma mensagem por id; retorna (resumo ou None, erro)."""
    mid = (message_id or "").strip()
    if not mid:
        return None, "graph_message_id vazio"
    base = "https://graph.microsoft.com/v1.0"
    user_seg = quote(mailbox, safe="@")
    qmid = quote(mid, safe="")
    url = f"{base}/users/{user_seg}/messages/{qmid}"
    params = {"$select": "id,subject,from,body,isRead,receivedDateTime"}
    r = requests.get(
        url,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        params=params,
        timeout=90,
    )
    if not r.ok:
        return None, f"Mensagem HTTP {r.status_code}: {(r.text or '')[:800]}"
    data = r.json()
    if not isinstance(data, dict):
        return None, "Resposta inválida"
    return _summarize_message(data), None


def mark_graph_message_read(mailbox: str, access_token: str, message_id: str) -> bool:
    if not message_id.strip():
        return False
    seg = quote(mailbox, safe="@")
    mid = quote(message_id, safe="")
    url = f"https://graph.microsoft.com/v1.0/users/{seg}/messages/{mid}"
    r = requests.patch(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json={"isRead": True},
        timeout=30,
    )
    return r.ok


def fetch_graph_mail_snapshot(top: int = 25) -> dict[str, Any]:
    """Painel: ok, error, messages[] (inclui id)."""
    _load_env()
    mailbox = (os.getenv("EMAIL_USER") or "").strip()
    out: dict[str, Any] = {"ok": False, "error": None, "messages": []}
    if not mailbox:
        out["error"] = "EMAIL_USER em falta"
        return out

    access, err = obtain_graph_access_token()
    if err:
        out["error"] = err
        return out

    msgs, err2 = list_graph_messages(mailbox, access, top=top, only_unread=False)
    if err2:
        out["error"] = err2
        return out
    out["messages"] = msgs
    out["ok"] = True
    return out


def fetch_graph_unread_messages(top: int = 15) -> dict[str, Any]:
    """Integração: inclui access_token e mailbox para PATCH após criar chamado."""
    _load_env()
    mailbox = (os.getenv("EMAIL_USER") or "").strip()
    out: dict[str, Any] = {
        "ok": False,
        "error": None,
        "mailbox": mailbox,
        "access_token": None,
        "messages": [],
    }
    if not mailbox:
        out["error"] = "EMAIL_USER em falta"
        return out

    access, err = obtain_graph_access_token()
    if err:
        out["error"] = err
        return out

    msgs, err2 = list_graph_messages(mailbox, access, top=top, only_unread=True, order="asc")
    if err2:
        out["error"] = err2
        return out
    out["access_token"] = access
    out["messages"] = msgs
    out["ok"] = True
    return out
