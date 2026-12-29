"""Gera o release sintético de referência em ``tests/fixtures/release-exemplo/`` (S9a).

Uso: ``uv run python -m scripts.gerar_release_exemplo``. O projeto é montado do zero numa
pasta temporária e o bloco ``runtime`` é fixo, então o digest só muda quando o formato ou o
conteúdo de exemplo mudam. Serve de referência de conformidade para quem integra (issue #2).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from helpers_release import DESTINO, gerar


def main() -> int:
    final = gerar(DESTINO)
    print(f"release de exemplo em {final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
