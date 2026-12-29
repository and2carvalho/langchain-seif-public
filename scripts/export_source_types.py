"""Exporta os source types ``seif.view-source-type.v1`` do langchain-seif para ``docs/view/source-types/``.

Uso: ``uv run python scripts/export_source_types.py``. As definições vêm de ``langchain_seif.views_source_types``; um teste
confere que os arquivos publicados são idênticos ao que o código gera (como o OpenAPI).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_seif.views import digest_do_valor
from langchain_seif.views_source_types import definicoes

SAIDA = Path("docs/view/source-types")


def texto(definicao: dict) -> str:
    return json.dumps(definicao, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    SAIDA.mkdir(parents=True, exist_ok=True)
    for identificador, definicao in definicoes().items():
        (SAIDA / f"{identificador}.source-type.json").write_text(texto(definicao), encoding="utf-8")
        print(f"{identificador} {definicao['version']} {digest_do_valor(definicao)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
