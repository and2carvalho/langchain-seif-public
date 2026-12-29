"""Testes do seed real do `seif-cli` (privado): rodam com o repositório do framework ao lado.

    uv run --directory <langchain-seif> pytest <esta pasta>

Usa os fixtures do framework (`tests/conftest.py`) e aponta `LANGCHAIN_SEIF_SEED_SEIF` para
a pasta `seed-seif` vizinha.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
SEED_REAL = AQUI.parent / "seed-seif"
os.environ["LANGCHAIN_SEIF_SEED_SEIF"] = str(SEED_REAL)


def _repositorio() -> Path:
    for candidato in (os.environ.get("LANGCHAIN_SEIF_REPO"), AQUI.parents[1], AQUI.parents[1].parent / "langchain-seif"):
        if candidato and (Path(candidato) / "tests" / "conftest.py").is_file():
            return Path(candidato)
    raise RuntimeError("repositório langchain-seif não encontrado (defina LANGCHAIN_SEIF_REPO)")


TESTES = _repositorio() / "tests"
sys.path.insert(0, str(TESTES))
_spec = importlib.util.spec_from_file_location("conftest_framework", TESTES / "conftest.py")
_framework = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_framework)
projeto_isolado = _framework.projeto_isolado
fake_seif = _framework.fake_seif
sessao = _framework.sessao
pytest_collection_modifyitems = _framework.pytest_collection_modifyitems
