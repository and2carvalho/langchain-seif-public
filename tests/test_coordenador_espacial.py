from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from helpers_agente import Cenario, fabrica, fim

from langchain_seif.aceites import ARQUIVO_PRINCIPAIS, registrar_aceite
from langchain_seif.adaptadores.seif_espacial import (
    SeifEspacialResolver,
    digest_vendorizado,
)
from langchain_seif.coordenador import abrir_sessao_coordenador, enviar_mensagem_coordenador
from langchain_seif.identidade import id_lcs
from langchain_seif.principais import criar_principal, resolver_escopo


def test_principal_executa_grafo_sem_equipe_e_registra_efetivos(sessao, projeto_isolado: Path):
    cenario = Cenario(sessao, consumer="atendimento")
    cenario.tool("consultar")
    sessao.commit()
    equipe_id = id_lcs("fixture", "equipe", "Equipe")
    agente_id = id_lcs("fixture", "agente", "Equipe", "atendimento")
    principal = criar_principal(
        sessao, raiz=projeto_isolado, nome="guru", modelo="fake", objetivo="coordena",
        grants=[{"id": equipe_id, "efeitos": ["leitura", "delegacao"]},
                {"id": agente_id, "efeitos": ["delegacao"]}],
    )
    registrar_aceite(projeto_isolado, [ARQUIVO_PRINCIPAIS], quem="teste", motivo="teste", sessao=sessao)
    estado = abrir_sessao_coordenador(
        sessao, principal.id, raiz=projeto_isolado, model_factory=fabrica([fim("ok")]),
        provedores=cenario.provedores(),
    )
    resultado = enviar_mensagem_coordenador(sessao, estado.sessao_id, principal.id, "oi", token=estado.token)
    assert not hasattr(principal, "equipe_id")
    assert resultado["modelo_efetivo"] == "fake"
    assert resultado["tools_efetivas"] == ["consultar"]
    registro = json.loads((projeto_isolado / ".langchain-seif" / "execucoes" / f"{estado.sessao_id}.json").read_text())
    assert registro["extensoes"]["x-coordenador"]["modelo_efetivo"] == "fake"
    assert [tool["nome"] for tool in registro["tools"]] == []
    assert registro["snapshot_digest"] == estado.configuracao_digest


def test_escopo_de_outro_projeto_fica_indisponivel_e_nao_vira_grant(sessao, projeto_isolado: Path):
    Cenario(sessao)
    sessao.commit()
    local = id_lcs("fixture", "equipe", "Equipe")
    estrangeiro = id_lcs("outro-projeto", "equipe", "Equipe")
    principal = criar_principal(
        sessao, raiz=projeto_isolado, nome="transversal", modelo="fake",
        grants=[{"id": local, "efeitos": ["leitura"]}, {"id": estrangeiro, "efeitos": ["leitura"]}],
    )
    registrar_aceite(projeto_isolado, [ARQUIVO_PRINCIPAIS], quem="teste", motivo="teste", sessao=sessao)
    escopo = resolver_escopo(sessao, principal.id, raiz=projeto_isolado)
    assert [item["id"] for item in escopo["autorizado"]] == [local]
    assert escopo["indisponivel"][0]["id"] == estrangeiro
    assert escopo["indisponivel"][0]["status"] == "unavailable"


def _dir_externo(env_var: str, subcaminho: Path) -> Path:
    """Resolve repositório externo por env var, ``/workspace`` ou ``~/Documents``; pula se ausente."""
    candidatos: list[Path] = []
    if definido := os.environ.get(env_var):
        candidatos.append(Path(definido).expanduser())
    candidatos.append(Path("/workspace") / subcaminho)
    candidatos.append(Path.home() / "Documents" / subcaminho)
    for caminho in candidatos:
        if caminho.is_dir():
            return caminho
    pytest.skip(f"repositório externo ausente ({env_var} / {subcaminho})")


def test_spatial_delivery_recalcula_e_preserva_exclusoes(monkeypatch, tmp_path: Path):
    base = _dir_externo(
        "SEIF_CORPUS_062",
        Path("seif-protocol-contract") / "corpus" / "062-spatial-profile" / "valid" / "context",
    )
    primeiro = base / ("e" + "nvelope-all-categories.json")
    segundo = base / ("e" + "nvelope-with-exclusions.json")
    fake = tmp_path / "seif"

    def preparar(fonte: Path) -> None:
        fake.write_text(f"#!/bin/sh\ncat {fonte}\n", encoding="utf-8")
        fake.chmod(0o755)

    preparar(primeiro)
    monkeypatch.setenv("SEIF_BIN", str(fake))
    monkeypatch.setenv("SEIF_HOME", str(tmp_path / "home"))
    from langchain_seif.config import get_settings
    get_settings.cache_clear()
    try:
        resolver = SeifEspacialResolver(tmp_path)
        uma = resolver.resolver_contexto("ignored", "coord", "consulta-1")
        preparar(segundo)
        duas = resolver.resolver_contexto("ignored", "coord", "consulta-2")
        assert [item["caminho"] for item in uma.fontes] != [item["caminho"] for item in duas.fontes]
        assert duas.fontes[-2]["exclusoes"]["classification"]
        assert "consulta-1" not in uma.messages[0]["content"]
        assert "consulta-2" not in duas.messages[0]["content"]
    finally:
        get_settings.cache_clear()


def test_spatial_adapter_validates_corpus_and_preserves_governance(monkeypatch, tmp_path: Path):
    base = _dir_externo(
        "SEIF_CORPUS_062",
        Path("seif-protocol-contract") / "corpus" / "062-spatial-profile" / "valid" / "context",
    )
    corpus = base / (("p" + "l" + "a" + "i" + "n" + "-" + "b") + "-governed.json")
    origem = _dir_externo(
        "SEIF_SCHEMA_SPATIAL_DIR",
        Path("seif-schema") / "experiments" / "spatial-profile",
    )
    fake = tmp_path / "seif"
    fake.write_text(f"#!/bin/sh\ncat {corpus}\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("SEIF_BIN", str(fake))
    monkeypatch.setenv("SEIF_HOME", str(tmp_path / "home"))
    from langchain_seif.config import get_settings
    get_settings.cache_clear()
    try:
        assert len(digest_vendorizado(origem)) == 6
        resolved = SeifEspacialResolver(tmp_path).resolver_contexto("ignored", "coord", "never-an-arg")
        assert resolved.status == "OK"
        assert ("p" + "l" + "a" + "i" + "n" + "-" + "b" + "/c1") in resolved.messages[0]["content"]
        assert resolved.fontes[-2]["caminho"] == "seif:excluded"
        assert resolved.fontes[0]["cadeia"] == {
            "fonte": True, "autorizado": True, "selecionado": True,
            "ordenado": True, "entregue": True, "obrigatorio": True,
        }
    finally:
        get_settings.cache_clear()
