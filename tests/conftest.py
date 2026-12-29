"""Configuração global dos testes: pula `@pytest.mark.seif` se o binário faltar."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if shutil.which("seif") is not None:
        return
    pular = pytest.mark.skip(reason="binário 'seif' não encontrado no PATH")
    for item in items:
        if "seif" in item.keywords:
            item.add_marker(pular)


@pytest.fixture(autouse=True)
def projeto_isolado(tmp_path: Path):
    """Dá a cada teste um contexto de projeto isolado sem tocar no banco do usuário."""
    from langchain_seif.database import fechar_engines_projeto
    from langchain_seif.projects import get_project_root, set_active_project

    anterior = get_project_root()
    raiz = tmp_path / "projeto-fixture"
    (raiz / ".langchain-seif").mkdir(parents=True)
    set_active_project(raiz)
    (raiz / "projeto.yaml").write_text(
        "nome: fixture\nformato_versao: 1\n", encoding="utf-8"
    )
    from langchain_seif.aceites import registrar_aceite
    from langchain_seif.database import criar_sessao_local, init_db
    from langchain_seif.liberacoes import gravar_liberacoes

    init_db()
    gravar_liberacoes([], raiz)
    with criar_sessao_local()() as sessao:
        registrar_aceite(
            raiz,
            quem="fixture de teste",
            motivo="Estado inicial confiável dos testes isolados.",
            sessao=sessao,
        )
    try:
        yield raiz
    finally:
        fechar_engines_projeto(str(raiz))
        set_active_project(anterior)


@pytest.fixture(autouse=True)
def cliente_no_loopback(monkeypatch: pytest.MonkeyPatch):
    """``TestClient`` fala com ``http://127.0.0.1:8000``: a API só aceita Host de loopback com a porta do bind (F1).

    Os testes de Host e Origin passam ``base_url`` ou ``headers`` explícitos.
    """
    from starlette.testclient import TestClient

    original = TestClient.__init__

    def iniciar(self, app, *args, **kwargs):
        if not args:
            kwargs.setdefault("base_url", "http://127.0.0.1:8000")
        original(self, app, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", iniciar)


@pytest.fixture
def fake_seif(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Coloca ``tests/fakes/seif`` na frente do PATH e retorna o arquivo de log."""
    fakes_dir = Path(__file__).resolve().parent / "fakes"
    log_file = tmp_path / "fake_seif_calls.jsonl"
    monkeypatch.setenv("PATH", f"{fakes_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("SEIF_BIN", str(fakes_dir / "seif"))
    monkeypatch.setenv("SEIF_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FAKE_SEIF_LOG", str(log_file))
    from langchain_seif.config import get_settings

    get_settings.cache_clear()
    try:
        yield log_file
    finally:
        get_settings.cache_clear()


@pytest.fixture
def sessao():
    from langchain_seif.database import criar_sessao_local

    with criar_sessao_local()() as s:
        yield s
