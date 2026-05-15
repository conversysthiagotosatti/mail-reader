"""Painel web mínimo: apenas busca Microsoft Graph."""

from __future__ import annotations

import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from app.conversys_helpdesk import integrate_one_graph_message, integrate_unread_graph_to_conversys
from app.graph_mail import fetch_graph_mail_snapshot

_ROOT = Path(__file__).resolve().parent.parent


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(_ROOT / "templates"),
        static_folder=str(_ROOT / "static"),
    )

    @app.get("/")
    def index():
        return render_template("dashboard.html")

    @app.get("/api/graph-mail")
    def api_graph_mail():
        try:
            top = min(100, max(1, int(request.args.get("top", "25"))))
        except ValueError:
            top = 25
        return jsonify(fetch_graph_mail_snapshot(top=top))

    @app.post("/api/integrar-chamados-conversys")
    def api_integrar_chamados_conversys():
        """
        Lê e-mails não lidos no Graph e cria chamados no backend Django via
        ``POST /api/v1/helpdesk/email-ingest/chamado/`` com ``Authorization: Bearer`` (JWT).
        """
        try:
            top = min(50, max(1, int(request.args.get("top", "15"))))
        except ValueError:
            top = 15
        return jsonify(integrate_unread_graph_to_conversys(top=top))

    @app.post("/api/integrar-chamados-conversys/um")
    def api_integrar_um_chamado_conversys():
        """Cria um chamado a partir de um único ``graph_message_id`` (corpo do JSON)."""
        body = request.get_json(force=True, silent=True) or {}
        mid = ""
        if isinstance(body, dict):
            mid = str(body.get("graph_message_id") or "").strip()
        if not mid:
            return jsonify({"ok": False, "error": "Envie JSON: {\"graph_message_id\": \"...\"}"}), 400
        return jsonify(integrate_one_graph_message(mid))

    return app


def run_dashboard(host: str | None = None, port: int | None = None) -> None:
    h = host or os.getenv("DASHBOARD_HOST", "127.0.0.1")
    p = int(os.getenv("DASHBOARD_PORT", "8765")) if port is None else port
    app = create_app()
    app.run(host=h, port=p, debug=False, use_reloader=False)
