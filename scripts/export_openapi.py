"""Exporta o OpenAPI da API FastAPI para ``docs/openapi.json``.

Este contrato é usado pelo futuro cliente React/TypeScript (S9/S10).

Uso:
    uv run python scripts/export_openapi.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_seif.main import app

OUT = Path("docs/openapi.json")


def main() -> int:
    openapi = app.openapi()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(openapi, indent=2, ensure_ascii=False) + "\n")
    print(f"OpenAPI exportado em {OUT} ({len(openapi.get('paths', {}))} caminhos)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
