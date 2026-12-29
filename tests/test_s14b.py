"""S14b: grafo de recursos neutro (``projeto grafo --json``), cada aresta com ``origin``."""

from __future__ import annotations

import json

import pytest
from helpers_release import montar_projeto_exemplo
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.grafo_recursos import FORMATO_V1, FORMATO_V2, grafo_de_recursos


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


def arestas(grafo, relacao=None):
    return {(a["de"], a["para"]) for a in grafo["edges"] if relacao in (None, a["relacao"])}


def test_grafo_do_projeto_exemplo_com_origin_em_cada_aresta(exemplo):
    """Emissor v1 (ids do banco), mantido por uma versão atrás de ``--formato v1``."""
    raiz, _ = exemplo
    with criar_sessao_local()() as sessao:
        grafo = grafo_de_recursos(sessao, raiz, formato="v1")
    assert grafo["formato"] == FORMATO_V1 and grafo["truncated"] is False and grafo["maxNodes"] == 500
    ids = {n["id"] for n in grafo["nodes"]}
    assert {"equipe:1", "tool:consultar_pedido", "perfil:atendimento", "fluxo:verificar", "capacidade:verificar_saude",
            "invariante:INV-LIBERADAS", "contexto:atendimento/responder", "skill:ancoragem-do-workspace"} <= ids
    assert all(a["origin"] and a["de"] in ids and a["para"] in ids for a in grafo["edges"])
    assert ("capacidade:verificar_saude", "tool:saude") in arestas(grafo, "cumprida_por")
    assert ("perfil:atendimento", "fluxo:verificar") in arestas(grafo, "ancora_por")
    objetivo = next(n["id"] for n in grafo["nodes"] if n["tipo"] == "objetivo")
    assert (objetivo, "tool:registrar_nota") in arestas(grafo, "include")
    assert (objetivo, "contexto:atendimento/responder") in arestas(grafo, "le_contexto")
    # A skill existe, mas nenhum registro a liga a nada: nó sem aresta (relação não inventada).
    assert not any("skill:ancoragem-do-workspace" in (a["de"], a["para"]) for a in grafo["edges"])
    assert {a["origin"] for a in grafo["edges"]} <= {
        "db:equipe", "db:equipe_comando", "db:equipe_invariante", "db:agente_classe", "db:objetivo",
        "db:objetivo_comando", "db:objetivo.perfil_papel_id", "db:perfil_papel.fluxo_id", "db:ligacao_capacidade",
        "db:equipe_toolkit", "db:toolkit_fonte", "db:comando.fonte_id", "db:relacao", "db:perfil_papel_toolkit",
        "db:perfil_papel_invariante", "db:toolkit_invariante", "context/atendimento/responder/",
    }
    assert str(raiz.parent) not in json.dumps(grafo)


def test_unknowns_truncamento_e_filtro_por_equipe(exemplo):
    raiz, equipe_id = exemplo
    (raiz / "fluxos" / "verificar.yaml").unlink()
    with criar_sessao_local()() as sessao:
        grafo = grafo_de_recursos(sessao, raiz, max_nos=3, formato="v1")
        assert grafo["truncated"] is True and len(grafo["nodes"]) == 3
        assert {n["tipo"] for n in grafo["nodes"]} <= {"projeto", "equipe", "agente"}
        ids = {n["id"] for n in grafo["nodes"]}
        assert all(a["de"] in ids and a["para"] in ids for a in grafo["edges"])
        completo = grafo_de_recursos(sessao, raiz, equipe_id=equipe_id, formato="v1")
        assert any("fluxo verificar" in u for u in completo["unknowns"])
        v2 = grafo_de_recursos(sessao, raiz, equipe_id=equipe_id)
        assert [u["code"] for u in v2["unknowns"]] == ["FLUXO_AUSENTE"]
        assert "fluxo verificar" in v2["unknowns"][0]["detail"]
        assert not any(n["tipo"] == "fluxo" for n in completo["nodes"])
        with pytest.raises(LookupError):
            grafo_de_recursos(sessao, raiz, equipe_id=999)


def test_cli_projeto_grafo_json(exemplo):
    raiz, _ = exemplo
    resultado = CliRunner().invoke(app, ["projeto", "grafo", "--json", "--projeto", str(raiz)])
    assert resultado.exit_code == 0, resultado.output
    assert json.loads(resultado.output)["formato"] == FORMATO_V2
    v1 = CliRunner().invoke(app, ["projeto", "grafo", "--json", "--formato", "v1", "--projeto", str(raiz)])
    assert v1.exit_code == 0, v1.output
    assert json.loads(v1.output)["formato"] == FORMATO_V1
    assert CliRunner().invoke(app, ["projeto", "grafo", "--projeto", str(raiz)]).exit_code != 0
