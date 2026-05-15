"""Load and validate configuration from .env + optional data/settings.json."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import FrozenSet

from dotenv import load_dotenv

from app.utils import normalize_imap_hostname

# Project root: parent of app/
_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = _ROOT / "data" / "settings.json"


def _split_csv(value: str | None) -> FrozenSet[str]:
    if not value or not value.strip():
        return frozenset()
    return frozenset(x.strip().lower() for x in value.split(",") if x.strip())


def load_json_settings() -> dict:
    if not SETTINGS_PATH.exists():
        return {}
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def save_json_settings(data: dict) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _pick_str(key: str, j: dict, default: str = "") -> str:
    if key in j:
        v = j[key]
        if v is None:
            return (os.getenv(key) or default).strip()
        s = str(v).strip()
        if s:
            return s
    return (os.getenv(key) or default).strip()


def _pick_int(key: str, j: dict, default: int) -> int:
    raw = _pick_str(key, j, str(default))
    try:
        return int(raw)
    except ValueError:
        return default


def _pick_float(key: str, j: dict, default: float) -> float:
    raw = _pick_str(key, j, str(default))
    try:
        return float(raw)
    except ValueError:
        return default


def _pick_bool(key: str, j: dict, default: bool) -> bool:
    if key in j and isinstance(j[key], bool):
        return j[key]
    raw = _pick_str(key, j, "true" if default else "false").lower()
    return raw in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    email_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    smtp_enabled: bool
    smtp_notify_to: str
    email_user: str
    email_pass: str
    email_auth: str
    m365_tenant_id: str
    m365_client_id: str
    m365_client_secret: str
    email_folder: str
    ticket_api_enabled: bool
    api_url: str
    api_token: str
    poll_interval: int
    api_timeout: float
    api_max_retries: int
    senders_whitelist: FrozenSet[str] = field(default_factory=frozenset)
    spam_keywords: FrozenSet[str] = field(default_factory=frozenset)
    dedup_enabled: bool = True
    dedup_file: Path = field(default_factory=lambda: _ROOT / "data" / "processed_hashes.txt")
    logs_dir: Path = field(default_factory=lambda: _ROOT / "logs")
    ticket_provider: str = "generic"

    @classmethod
    def load(cls) -> Config:
        """IMAP e credenciais de caixa vêm só do .env; demais chaves: .env + data/settings.json."""
        load_dotenv(_ROOT / ".env")
        j = load_json_settings()

        def _env_strip(key: str, default: str = "") -> str:
            return (os.getenv(key) or default).strip()

        def _env_int(key: str, default: int) -> int:
            raw = _env_strip(key, "")
            if not raw:
                return default
            try:
                return int(raw)
            except ValueError:
                return default

        host = normalize_imap_hostname(_env_strip("EMAIL_HOST"))
        user = _env_strip("EMAIL_USER")
        password = _env_strip("EMAIL_PASS")
        auth_mode = (_env_strip("EMAIL_AUTH", "password").lower() or "password")
        if auth_mode not in ("password", "oauth2_m365"):
            auth_mode = "password"
        m365_tenant = _env_strip("M365_TENANT_ID")
        m365_cid = _env_strip("M365_CLIENT_ID")
        m365_sec = _env_strip("M365_CLIENT_SECRET")
        ticket_api_enabled = _pick_bool("TICKET_API_ENABLED", j, False)
        api_url = _pick_str("API_URL", j)
        token = _pick_str("API_TOKEN", j)

        if auth_mode == "oauth2_m365":
            missing = [
                name
                for name, val in [
                    ("EMAIL_HOST", host),
                    ("EMAIL_USER", user),
                    ("M365_TENANT_ID", m365_tenant),
                    ("M365_CLIENT_ID", m365_cid),
                    ("M365_CLIENT_SECRET", m365_sec),
                ]
                if not val
            ]
        else:
            missing = [
                name
                for name, val in [
                    ("EMAIL_HOST", host),
                    ("EMAIL_USER", user),
                    ("EMAIL_PASS", password),
                ]
                if not val
            ]
        if ticket_api_enabled:
            if not api_url:
                missing.append("API_URL")
            if not token:
                missing.append("API_TOKEN")
        if missing:
            raise ValueError(f"Missing required configuration: {', '.join(missing)}")

        def _env_int_opt(key: str) -> int | None:
            s = _env_strip(key)
            if not s:
                return None
            try:
                v = int(s)
                return v if 1 <= v <= 65535 else None
            except ValueError:
                return None

        # IMAP: IMAP_PORT; se omitido, EMAIL_PORT legado (993/143) ou 993 se EMAIL_PORT for porta SMTP (587/465).
        imap_explicit = _env_int_opt("IMAP_PORT")
        smtp_explicit = _env_int_opt("SMTP_PORT")
        email_port_legacy = _env_int_opt("EMAIL_PORT")
        smtp_port_hints = frozenset({25, 465, 587, 2525})
        if imap_explicit is not None:
            imap_port = imap_explicit
        elif email_port_legacy is not None and email_port_legacy not in smtp_port_hints:
            imap_port = email_port_legacy
        else:
            imap_port = 993

        if smtp_explicit is not None:
            smtp_port = smtp_explicit
        elif email_port_legacy is not None and email_port_legacy in smtp_port_hints:
            smtp_port = email_port_legacy
        else:
            smtp_port = 587

        smtp_host = _env_strip("SMTP_HOST")
        if not smtp_host:
            hlow = host.lower()
            if "office365" in hlow or "outlook" in hlow:
                smtp_host = "smtp.office365.com"

        smtp_enabled = _env_strip("SMTP_ENABLED", "false").lower() in ("1", "true", "yes", "on")
        smtp_notify_to = _env_strip("SMTP_TO") or user

        folder = _env_strip("EMAIL_FOLDER", "INBOX") or "INBOX"
        poll = max(5, _pick_int("POLL_INTERVAL", j, 30))
        timeout = _pick_float("API_TIMEOUT", j, 30.0)
        retries = max(1, min(10, _pick_int("API_MAX_RETRIES", j, 3)))
        whitelist = _split_csv(_pick_str("SENDERS_WHITELIST", j))
        spam_kw = _split_csv(_pick_str("SPAM_KEYWORDS", j))
        dedup = _pick_bool("DEDUP_ENABLED", j, True)
        dedup_path_str = _pick_str("DEDUP_FILE", j, str(_ROOT / "data" / "processed_hashes.txt"))
        dedup_path = Path(dedup_path_str)
        logs_str = _pick_str("LOGS_DIR", j, str(_ROOT / "logs"))
        logs = Path(logs_str)
        provider = _pick_str("TICKET_PROVIDER", j, "generic").lower() or "generic"

        return cls(
            email_host=host,
            imap_port=imap_port,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            smtp_enabled=smtp_enabled,
            smtp_notify_to=smtp_notify_to,
            email_user=user,
            email_pass=password,
            email_auth=auth_mode,
            m365_tenant_id=m365_tenant,
            m365_client_id=m365_cid,
            m365_client_secret=m365_sec,
            email_folder=folder,
            ticket_api_enabled=ticket_api_enabled,
            api_url=api_url if ticket_api_enabled else "",
            api_token=token if ticket_api_enabled else "",
            poll_interval=poll,
            api_timeout=timeout,
            api_max_retries=retries,
            senders_whitelist=whitelist,
            spam_keywords=spam_kw,
            dedup_enabled=dedup,
            dedup_file=dedup_path,
            logs_dir=logs,
            ticket_provider=provider,
        )

    @classmethod
    def from_env(cls) -> Config:
        """Alias para compatibilidade."""
        return cls.load()
