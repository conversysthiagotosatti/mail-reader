"""
Ponto de entrada: inicia a aplicação, trata exceções globais e reinicia o loop em erro.
Execute a partir do diretório email_service: python run.py
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    from app.main import run_application

    run_application()


if __name__ == "__main__":
    backoff_s = 10
    while True:
        try:
            main()
        except KeyboardInterrupt:
            raise SystemExit(0) from None
        except Exception:
            traceback.print_exc()
            time.sleep(backoff_s)
