"""Microsoft Entra: token OAuth2 (client credentials) para IMAP XOAUTH2."""

from __future__ import annotations

import threading
import time

import requests

_SCOPE = "https://outlook.office365.com/.default"
_TOKEN_LOCK = threading.Lock()
# (tenant_id, client_id, client_secret) -> (access_token, expires_at_unix)
_cache: dict[tuple[str, str, str], tuple[str, float]] = {}


def get_app_access_token(
    tenant_id: str,
    client_id: str,
    client_secret: str,
    *,
    timeout: float = 30.0,
) -> str:
    t = tenant_id.strip()
    cid = client_id.strip()
    csec = client_secret.strip()
    key = (t.lower(), cid, csec)
    now = time.time()
    with _TOKEN_LOCK:
        hit = _cache.get(key)
        if hit and now < hit[1] - 120:
            return hit[0]

    url = f"https://login.microsoftonline.com/{t}/oauth2/v2.0/token"
    r = requests.post(
        url,
        data={
            "client_id": cid,
            "client_secret": csec,
            "scope": _SCOPE,
            "grant_type": "client_credentials",
        },
        timeout=timeout,
    )
    if not r.ok:
        try:
            body = r.json()
            desc = str(body.get("error_description") or body.get("error") or r.text)
        except Exception:
            desc = r.text or ""
        raise RuntimeError(
            "OAuth2/M365: falha ao obter token (HTTP %s). %s"
            % (r.status_code, desc[:800].strip())
        )
    payload = r.json()
    token = payload.get("access_token")
    if not token:
        raise RuntimeError("OAuth2/M365: resposta sem access_token.")
    exp_in = int(payload.get("expires_in") or 3600)
    with _TOKEN_LOCK:
        _cache[key] = (str(token), now + exp_in)
    return str(token)
