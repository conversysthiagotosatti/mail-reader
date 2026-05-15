"""Estado de controle entre painel (run_dashboard) e worker (run.py): ciclo automático e puxar agora."""

from __future__ import annotations

import errno
import json
import threading
import time
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
CONTROL_PATH = _ROOT / "data" / "control.json"

_defaults: dict[str, Any] = {
    "auto_poll_enabled": False,
    "poll_now": False,
}

_file_lock = threading.Lock()


def _atomic_write(data: dict[str, Any]) -> None:
    """Grava control.json; em Windows vários processos podem disputar o ficheiro — retenta em bloqueio transitório."""
    CONTROL_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONTROL_PATH.with_suffix(".tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    last: OSError | None = None
    for attempt in range(15):
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(CONTROL_PATH)
            return
        except OSError as e:
            last = e
            win = getattr(e, "winerror", None)
            retry = isinstance(e, PermissionError) or e.errno in (
                errno.EACCES,
                errno.EPERM,
            )
            if retry or win == 32:
                time.sleep(0.025 * (attempt + 1))
                continue
            raise
    if last is not None:
        raise last
    raise RuntimeError("_atomic_write: falha sem exceção")


def read_control() -> dict[str, Any]:
    """Lê control.json; valores ausentes usam padrão."""
    out = dict(_defaults)
    if not CONTROL_PATH.exists():
        return out
    try:
        raw = json.loads(CONTROL_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            out.update(raw)
    except (json.JSONDecodeError, OSError):
        pass
    out.setdefault("auto_poll_enabled", False)
    out.setdefault("poll_now", False)
    return out


def write_control(updates: dict[str, Any]) -> dict[str, Any]:
    """Mescla updates e grava (uso pelo painel)."""
    with _file_lock:
        cur = read_control()
        for k, v in updates.items():
            if v is None:
                continue
            if k == "auto_poll_enabled":
                cur[k] = bool(v) if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            elif k == "poll_now":
                cur[k] = bool(v) if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            else:
                cur[k] = v
        _atomic_write(cur)
        return cur


def request_manual_poll() -> None:
    """Sinaliza um ciclo IMAP extra (consumido pelo worker)."""
    write_control({"poll_now": True})


def try_consume_manual_poll() -> bool:
    """
    Se poll_now estiver true, zera e retorna True (worker deve executar poll_once).
    Operação atômica leve para evitar dois ciclos seguidos pelo mesmo flag.
    """
    with _file_lock:
        cur = read_control()
        if not cur.get("poll_now"):
            return False
        cur["poll_now"] = False
        _atomic_write(cur)
        return True


def is_auto_poll_enabled() -> bool:
    return bool(read_control().get("auto_poll_enabled", False))


def peek_poll_now_pending() -> bool:
    """Somente leitura (painel): há pedido de puxada aguardando o worker?"""
    return bool(read_control().get("poll_now"))
