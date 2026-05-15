"""
Painel web de configuração e monitoramento.
Uso (na pasta email_service): .\\venv\\Scripts\\python.exe run_dashboard.py
Abra no navegador: http://127.0.0.1:8765
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    from app.dashboard_app import run_dashboard

    run_dashboard()


if __name__ == "__main__":
    main()
