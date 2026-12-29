"""Auditoria do seed real do `seif-cli` (antes em tests/test_s8a1, test_s8d e test_s6d)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from langchain_seif.catalog_sync import semente_seif, sincronizar
from langchain_seif.database import criar_sessao_local, get_engine
from langchain_seif.deriva_cli import catalogo_do_cli, deriva_verbos, normalizar_verbo
from langchain_seif.models import Comando
from langchain_seif.projects import novo_projeto

SEED = semente_seif()
ESCREVEM = {
    "memory_query", "context_retrieve", "context_expand", "context_select", "relay_poll",
    "relay_peers", "session_orient", "watermark_extract", "context_learn",
}
NOVOS_AUDITADOS = {
    "workspace kind": "read", "gate check": "read", "artifact export": "write", "gov absorb": "write",
    "gov links infer": "write", "gov orchestration init": "write", "node init": "write", "render pointers": "write",
}
CLONE = Path(os.environ.get("SEIF_CLI_CLONE") or Path.home() / "Documents" / "seif-cli")


def _classificacoes():
    return yaml.safe_load((SEED / "efeitos.yaml").read_text(encoding="utf-8"))["classificacoes"]


def test_e_o_seed_real():
    assert SEED.name == "seed-seif" and len(_classificacoes()) > 50


def test_tools_que_escrevem_estao_como_write_com_aprovacao_humana():
    c = _classificacoes()
    for nome in [*ESCREVEM, "seif memory query"]:
        item = c[nome]
        assert (item["efeito"], item["aprovacao"]) == ("write", "humana"), nome
        assert item["revisor"] != "legado" and item["data"], nome
        assert item["motivo"].startswith("Escreve:"), nome
    assert "Reinforce" in c["memory_query"]["motivo"] and "Reinforce" in c["seif memory query"]["motivo"]


def test_nenhuma_tool_de_leitura_ficou_com_classificacao_herdada():
    leitura = [k for k, v in _classificacoes().items() if v["efeito"] == "read"]
    assert len(leitura) == 48  # +5 leituras auditadas em b19f63f
    assert all(_classificacoes()[k]["revisor"] != "legado" for k in leitura)


def test_projeto_novo_com_perfil_leitura_nao_libera_memory_query(tmp_path):
    resultado = novo_projeto(tmp_path / "p", nome="P", liberar="leitura")
    with criar_sessao_local()() as sessao:
        for nome in ("memory_query", "seif memory query", "context_retrieve"):
            comando = sessao.scalar(select(Comando).where(Comando.nome == nome))
            assert comando.efeito == "write" and comando.liberacao == "quarentena", nome
    assert resultado["liberacao"]["classificacao_herdada"] == 0
    assert resultado["liberacao"]["tools_liberadas"] > 0


def test_ollama_chat_tem_saida_nao_confiavel():
    assert _classificacoes()["ollama_chat"]["saida_nao_confiavel"] is True
    sincronizar(engine=get_engine(), validar_verbos=False)
    with criar_sessao_local()() as sessao:
        comando = sessao.scalar(select(Comando).where(Comando.nome == "ollama_chat"))
        assert comando.saida_nao_confiavel is True and comando.efeito == "read"
        outro = sessao.scalar(select(Comando).where(Comando.nome == "memory_surface"))
        assert outro.saida_nao_confiavel is False


def test_pin_no_fonte_yaml():
    pin = yaml.safe_load((SEED / "fonte.yaml").read_text())["pin"]
    assert pin["seif_cli_commit"] == "b19f63f" and pin["engine_version"] == "0.8.5"


def test_seed_sem_deriva_contra_o_cli_auditado():
    catalogo, _ = catalogo_do_cli()
    if not catalogo:
        pytest.skip("sem clone do seif-cli nem binário")
    resultado = deriva_verbos(SEED)
    assert resultado["novos"] == [] and resultado["removidos"] == [], resultado
    assert resultado["divergencias_de_efeito"] == [], resultado["divergencias_de_efeito"]


def test_verbos_novos_estao_auditados_com_revisor_do_commit():
    por_verbo = {normalizar_verbo(c["nome"]): c for c in _classificacoes().values() if c["tipo"] == "cli"}
    for verbo, efeito in NOVOS_AUDITADOS.items():
        item = por_verbo[verbo]
        assert item["efeito"] == efeito and "603f209" in item["revisor"] and item["classe"]
        assert item["aprovacao"] == ("nenhuma" if efeito == "read" else "humana")
    assert "seif version" not in _classificacoes()


def test_contrato_das_tools_context_contra_o_snapshot_do_cli():
    snapshot = CLONE / "internal" / "contextengine" / "testdata" / "mcp-tools.snapshot.json"
    if not snapshot.is_file():
        pytest.skip("mcp-tools.snapshot.json do seif-cli indisponível")
    esperado = {t["name"]: t.get("inputSchema") for t in json.loads(snapshot.read_text())["tools"]}
    seed = {t["name"]: t.get("inputSchema") for t in json.loads((SEED / "mcp-tools.json").read_text())
            if t.get("servidor") == "seif-context"}
    assert len(esperado) == 8 and set(esperado) == set(seed)
    for nome, esquema in esperado.items():
        assert seed[nome] == esquema, nome


AUDITADOS_S6D1 = {
    "compose plan": "read", "compose validate": "read", "context query": "read",
    "context retrieve": "write", "context project": "read", "workspace member list": "read",
}


def test_verbos_unknown_do_cli_auditados_em_b19f63f():
    por_verbo = {normalizar_verbo(c["nome"]): c for c in _classificacoes().values() if c["tipo"] == "cli"}
    for verbo, efeito in AUDITADOS_S6D1.items():
        item = por_verbo[verbo]
        assert item["efeito"] == efeito and item["auditado_em_commit"] == "b19f63f", verbo
        assert item["aprovacao"] == ("nenhuma" if efeito == "read" else "humana")
