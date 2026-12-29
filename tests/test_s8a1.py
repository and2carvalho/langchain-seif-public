"""S8a.1: efeitos auditados, aviso de classificação herdada, consumer sem contexto, auditoria e delegar."""

from __future__ import annotations

import pytest
import yaml
from helpers_agente import Cenario
from sqlalchemy import select

from langchain_seif.auditoria import AuditoriaArquivo, sanear
from langchain_seif.database import criar_sessao_local
from langchain_seif.liberacoes import resumo_classificacao
from langchain_seif.models import Comando
from langchain_seif.projects import novo_projeto
from langchain_seif.services.preflight import preflight
from langchain_seif.transporte_memoria import criar_tool_delegar, referencia_valida


def test_projeto_novo_com_perfil_leitura_nao_libera_memory_query(tmp_path):
    # A auditoria completa do seed real fica junto do seed privado; aqui, o seed mínimo.
    resultado = novo_projeto(tmp_path / "p", nome="P", liberar="leitura")
    with criar_sessao_local()() as sessao:
        for nome in ("memory_query", "seif memory query"):
            comando = sessao.scalar(select(Comando).where(Comando.nome == nome))
            assert comando.efeito == "write" and comando.liberacao == "quarentena", nome
        lida = sessao.scalar(select(Comando).where(Comando.nome == "artifact_read"))
        assert lida.liberacao == "liberado"
    assert resultado["liberacao"]["classificacao_herdada"] == 0
    assert resultado["liberacao"]["tools_liberadas"] > 0


def test_resumo_conta_classificacao_herdada(tmp_path):
    raiz = tmp_path / "r"
    (raiz / "fontes" / "x").mkdir(parents=True)
    (raiz / "fontes" / "x" / "efeitos.yaml").write_text(yaml.safe_dump({
        "versao": 1, "padroes": {},
        "classificacoes": {"a": {"tipo": "mcp", "nome": "a", "revisor": "legado"},
                           "b": {"tipo": "mcp", "nome": "b", "revisor": "ana"}},
    }))

    class C:
        def __init__(self, nome, liberacao="liberado"):
            self.nome = self.nome_tool = nome
            self.executor, self.liberacao = "mcp", liberacao

    resumo = resumo_classificacao([C("a"), C("b"), C("c", "quarentena")], raiz)
    assert resumo == {
        "tools_liberadas": 2, "classificacao_herdada": 1, "tools_herdadas": ["a"],
        "mensagem": "1 de 2 com classificação herdada",
    }


def test_preflight_avisa_consumer_sem_pasta_de_contexto(sessao, projeto_isolado):
    c = Cenario(sessao, consumer="vendas")
    sessao.commit()
    achados = preflight(c.agente.id, sessao=sessao)["achados"]
    achado = next(a for a in achados if a["codigo"] == "CONSUMER_SEM_CONTEXTO")
    assert achado["status"] == "BLOCKED" and achado["caminho"] == "context/vendas/o/"
    (projeto_isolado / "context" / "vendas" / "o").mkdir(parents=True)
    assert not any(
        a["codigo"] == "CONSUMER_SEM_CONTEXTO" for a in preflight(c.agente.id, sessao=sessao)["achados"]
    )
    (projeto_isolado / "context" / "vendas" / "o").rmdir()
    c.equipe.adaptadores = {"contexto": "desligado"}
    sessao.commit()
    assert not any(
        a["codigo"] == "CONSUMER_SEM_CONTEXTO" for a in preflight(c.agente.id, sessao=sessao)["achados"]
    )


def test_saneamento_da_auditoria_com_a_sonda(tmp_path):
    for chave, valor in (
        ("autorizacao", "Bearer eyJhbGciOi"), ("authorization", "x"), ("cookie", "x"),
        ("cpf", "123"), ("cnpj", "1"), ("credencial", "x"), ("prompt", "conteudo do usuario sensivel"),
        ("mensagem", "x"), ("content", "x"), ("input", "x"), ("output", "x"), ("body", "x"),
        ("nota", "Bearer abcdef"), ("nota", "eyJhbGciOiJIUzI1NiJ9.e30.sig"), ("nota", "123.456.789-09"),
    ):
        assert sanear({chave: valor}) == {chave: "[removido]"}, (chave, valor)
    assert sanear({"tool": "gravar", "chat_id": 7}) == {"tool": "gravar", "chat_id": 7}
    arquivo = AuditoriaArquivo(tmp_path / "a.jsonl")
    arquivo.registrar("chat.handoff", chat_id=1, de="a", para="b", referencias=["r"], prompt="vaza", extra=1)
    linha = arquivo.ler()[0]
    assert "prompt" not in linha and "extra" not in linha
    assert linha["campos_descartados"] == ["extra", "prompt"] and linha["para"] == "b"


@pytest.mark.parametrize("ref", ["..", "a/../b", "/etc", "//host", "http://x", "s3://b", "a b", ""])
def test_delegar_recusa_referencia_que_parece_caminho_ou_url(ref):
    assert not referencia_valida(ref)
    delegar = criar_tool_delegar("a", {"b"})
    saida = delegar.invoke({"name": "delegar", "args": {"consumer": "b", "referencias": [ref]},
                            "id": "x", "type": "tool_call"})
    assert "Referências inválidas" in str(saida.content)


@pytest.mark.parametrize("ref", ["doc-1", "caso:7", "pasta/arquivo.md", "v1.2"])
def test_delegar_aceita_chaves_opacas(ref):
    assert referencia_valida(ref)


def test_api_resumo_de_liberacoes(projeto_isolado):
    from fastapi.testclient import TestClient

    from langchain_seif.database import get_db
    from langchain_seif.main import app

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    app.dependency_overrides[get_db] = sessao_do_projeto
    try:
        corpo = TestClient(app).get("/api/liberacoes/resumo").json()
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert set(corpo) == {"tools_liberadas", "classificacao_herdada", "tools_herdadas", "mensagem"}
    assert corpo["mensagem"].endswith("com classificação herdada")


def test_cli_perfil_leitura_imprime_n_de_m(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from langchain_seif.cli import app
    from langchain_seif.config import get_settings

    raiz = tmp_path / "p"
    novo_projeto(raiz, nome="P", liberar="nada")
    monkeypatch.setenv("OPERATOR_TOKEN", "t")
    get_settings.cache_clear()
    try:
        resultado = CliRunner().invoke(app, ["projeto", "liberar", "--perfil", "leitura"])
    finally:
        get_settings.cache_clear()
    assert resultado.exit_code == 0, resultado.output
    import re

    achado = re.search(r"(\d+) de (\d+) com classificação herdada", resultado.output)
    assert achado and achado.group(1) == "0" and int(achado.group(2)) > 0
    # Uma tool de leitura voltando a "legado" passa a contar.
    efeitos = raiz / "fontes" / "seif" / "efeitos.yaml"
    dados = yaml.safe_load(efeitos.read_text(encoding="utf-8"))
    dados["classificacoes"]["artifact_read"]["revisor"] = "legado"
    efeitos.write_text(yaml.safe_dump(dados, sort_keys=False, allow_unicode=True), encoding="utf-8")
    with criar_sessao_local()() as sessao:
        resumo = resumo_classificacao(list(sessao.scalars(select(Comando))), raiz)
    assert resumo["classificacao_herdada"] == 1 and resumo["tools_herdadas"] == ["artifact_read"]
