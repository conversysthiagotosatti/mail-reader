"""Persistência de status do último ciclo de leitura (para o painel web)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
STATUS_PATH = _ROOT / "data" / "runtime_status.json"
_MAX_EVENTS = 80
_MAX_STORED_EMAILS = 50
_MAX_DESC_CHARS = 12000

_lock = threading.Lock()


def _defaults() -> dict[str, Any]:
    return {
        "polls_total": 0,
        "events": [],
        "recent_emails": [],
    }


def _read() -> dict[str, Any]:
    base = _defaults()
    if not STATUS_PATH.exists():
        return base
    try:
        data = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return base
        for k, v in base.items():
            if k not in data:
                data[k] = v
        return data
    except (json.JSONDecodeError, OSError):
        return base


def _write(data: dict[str, Any]) -> None:
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS_PATH)


def record_poll_cycle(
    *,
    duration_s: float,
    unseen_count: int,
    error: str | None,
) -> None:
    with _lock:
        data = _read()
        data["last_poll_at"] = datetime.now(timezone.utc).isoformat()
        data["last_duration_s"] = round(duration_s, 4)
        data["last_unseen_count"] = unseen_count
        data["last_error"] = error
        data["polls_total"] = int(data.get("polls_total", 0)) + 1
        events: list[dict[str, Any]] = list(data.get("events") or [])
        msg = f"Ciclo concluído: {unseen_count} não lido(s), {duration_s:.2f}s"
        if error:
            msg = f"Erro: {error}"
        events.append(
            {
                "at": data["last_poll_at"],
                "type": "error" if error else "info",
                "message": msg,
            }
        )
        data["events"] = events[-_MAX_EVENTS:]
        _write(data)


def get_snapshot() -> dict[str, Any]:
    with _lock:
        return _read()


def record_parsed_email(parsed: dict[str, Any]) -> None:
    """Acrescenta e-mail parseado (JSON) para o painel; trunca descrição longa."""
    desc = str(parsed.get("descricao") or "")
    if len(desc) > _MAX_DESC_CHARS:
        desc = desc[:_MAX_DESC_CHARS] + "…"
    entry = {
        "titulo": parsed.get("titulo"),
        "descricao": desc,
        "remetente": parsed.get("remetente"),
        "data": parsed.get("data"),
        "message_id": parsed.get("message_id"),
    }
    with _lock:
        data = _read()
        emails: list[dict[str, Any]] = list(data.get("recent_emails") or [])
        emails.append(
            {
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "email": entry,
            }
        )
        data["recent_emails"] = emails[-_MAX_STORED_EMAILS:]
        _write(data)
