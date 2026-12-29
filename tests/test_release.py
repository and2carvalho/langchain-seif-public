"""Contrato ReleaseManifest, digest de projeto e geração protegida do grafo."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.graph_assets import ArquivoGeradoDivergente, gerar_langgraph
from langchain_seif.models import Capacidade, Equipe, Invariante, ToolkitRecord
from langchain_seif.projects import novo_projeto, set_active_project
from langchain_seif.release import (
    ReleaseManifest,
    calcular_digest,
    calcular_digest_release,
    criar_release_manifest,
    runtime_atual,
)


def test_release_manifest_reserva_skills_e_runtime():
    manifest = criar_release_manifest(
        projeto="exemplo",
        equipe="equipe-a",
        fontes=[{"id": "seif-cli", "pin": {"tipo": "commit", "valor": "abcdef0"}}],
        toolkits=[{"id": "base", "pin": {"tipo": "sha256", "valor": "sha256:" + "d" * 64}}],
        policy_digest="sha256:" + "b" * 64,
        skills=[{
            "id": "ancoragem-do-workspace",
            "pin": {"tipo": "sha256", "valor": "sha256:" + "c" * 64},
            "fonte": "pasta",
            "selecao": {"modo": "fixo", "sha256": "sha256:" + "c" * 64},
        }],
        grafos=[{"id": "tipos", "pin": {"tipo": "sha256", "valor": "sha256:" + "e" * 64}}],
        runtime=runtime_atual(seif="1.2.3"),
    )
    schema = ReleaseManifest.model_json_schema()
    assert manifest.skills[0].selecao.modo == "fixo"
    assert manifest.fontes[0].id == "seif-cli"
    assert manifest.runtime.seif == "1.2.3"
    assert calcular_digest_release(manifest) != calcular_digest_release(
        manifest.model_dump(mode="json") | {"extensoes": {"release": {"x-teste": {"campo": "valor"}}}}
    )
    assert "runtime" in schema["properties"]
    assert "skills" in schema["properties"]
    assert set(ReleaseManifest.model_fields) >= {"skills", "runtime", "extensoes"}


def test_digest_manifesto_nao_depende_do_diretorio_da_copia(tmp_path: Path):
    projeto_x = tmp_path / "x"
    projeto_y = tmp_path / "y"
    projeto_x.mkdir()
    projeto_y.mkdir()
    for raiz in (projeto_x, projeto_y):
        (raiz / "projeto.yaml").write_text("nome: projeto-exemplo\n", encoding="utf-8")
    campos = {
        "projeto": "projeto-exemplo",
        "equipe": "equipe-a",
        "fontes": [{"id": "seif-cli", "pin": {"tipo": "commit", "valor": "abcdef0123"}}],
        "toolkits": [{"id": "seif", "pin": {"tipo": "sha256", "valor": "sha256:" + "1" * 64}}],
        "policy_digest": "sha256:" + "2" * 64,
        "skills": [{
            "id": "ancoragem-do-workspace",
            "pin": {"tipo": "sha256", "valor": "sha256:" + "3" * 64},
            "fonte": "pasta",
            "selecao": {"modo": "fixo", "sha256": "sha256:" + "3" * 64},
        }],
        "grafos": [{"id": "tipos", "pin": {"tipo": "sha256", "valor": "sha256:" + "4" * 64}}],
        "runtime": runtime_atual(seif="1.2.3"),
    }
    manifesto_x = criar_release_manifest(**campos)
    manifesto_y = criar_release_manifest(**campos)
    assert calcular_digest(projeto_x) == calcular_digest(projeto_y)
    assert manifesto_x.digest == manifesto_y.digest
    assert str(projeto_x) not in manifesto_x.model_dump_json()
    assert str(projeto_y) not in manifesto_y.model_dump_json()


def test_release_rejeita_caminhos_absolutos_em_referencias_e_extensoes():
    campos = {
        "projeto": "projeto-exemplo",
        "equipe": "equipe-a",
        "policy_digest": "sha256:" + "2" * 64,
        "runtime": runtime_atual(seif="1.2.3"),
    }
    with pytest.raises(ValidationError):
        criar_release_manifest(**campos, fontes=[{
            "id": "/tmp/fonte",
            "pin": {"tipo": "commit", "valor": "abcdef0123"},
        }])
    with pytest.raises(ValidationError):
        criar_release_manifest(**campos, extensoes={"release": {"x-teste": {"local": "/tmp/projeto"}}})


def test_calcular_digest_ignora_indice_e_releases(tmp_path: Path):
    projeto = tmp_path / "projeto"
    projeto.mkdir()
    (projeto / "projeto.yaml").write_text("nome: teste\n", encoding="utf-8")
    (projeto / ".langchain-seif").mkdir()
    (projeto / ".langchain-seif" / "projeto.sqlite").write_text("db1", encoding="utf-8")
    (projeto / "releases").mkdir()
    (projeto / "releases" / "a.json").write_text("release1", encoding="utf-8")
    (projeto / "locais.yaml").write_text("path: /tmp/one\n", encoding="utf-8")
    (projeto / ".DS_Store").write_text("metadata", encoding="utf-8")
    (projeto / "rascunho.txt").write_text("fora da lista do projeto", encoding="utf-8")
    digest = calcular_digest(projeto)
    (projeto / ".langchain-seif" / "projeto.sqlite").write_text("db2", encoding="utf-8")
    (projeto / "releases" / "a.json").write_text("release2", encoding="utf-8")
    (projeto / "locais.yaml").write_text("path: /tmp/two\n", encoding="utf-8")
    (projeto / ".DS_Store").write_text("other metadata", encoding="utf-8")
    (projeto / "rascunho.txt").write_text("outra coisa", encoding="utf-8")
    assert calcular_digest(projeto) == digest
    (projeto / "liberacoes.yaml").write_text("liberacoes: []\n", encoding="utf-8")
    assert calcular_digest(projeto) != digest
    digest_com_liberacoes = calcular_digest(projeto)
    (projeto / "projeto.yaml").write_text("nome: outro\n", encoding="utf-8")
    assert calcular_digest(projeto) != digest_com_liberacoes


def test_geracao_langgraph_idempotente_e_com_guarda_de_digest(tmp_path: Path):
    projeto = tmp_path / "projeto"
    novo_projeto(projeto, nome="Grafo")
    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="equipe-grafo")
        toolkit = ToolkitRecord(nome="toolkit-a", policy_padrao={})
        equipe.toolkits.append(toolkit)
        sessao.add_all([equipe, toolkit])
        sessao.commit()
        equipe_id = equipe.id

    primeiro = gerar_langgraph(projeto, equipe_id)
    digest = primeiro["x-langchain-seif"]["projeto_digest"]
    segundo = gerar_langgraph(projeto, equipe_id)
    assert segundo["x-langchain-seif"]["projeto_digest"] == digest
    config = json.loads((projeto / "langgraph.json").read_text(encoding="utf-8"))
    assert config["graphs"]["agent"] == "graph.py:graph"
    (projeto / "graph.py").write_text("# alteração manual\n", encoding="utf-8")
    with pytest.raises(ArquivoGeradoDivergente):
        gerar_langgraph(projeto, equipe_id)
    gerar_langgraph(projeto, equipe_id, forcar=True)
    fechar_engines_projeto(str(projeto))
    set_active_project(None)


def test_composicao_une_padroes_e_apenas_restringe_policy(tmp_path: Path):
    projeto = tmp_path / "projeto"
    novo_projeto(projeto, nome="Composição")
    policy_a = {
        "schema_version": 1,
        "ferramentas": {"permitir_pago": True, "permitir_esqueleto": True,
                        "max_chamadas_por_tool": 2, "max_chamadas_thread": 3, "retry_max": 1},
        "execucao": {"max_passos": 10, "ao_bloquear": "encerrar"},
    }
    policy_b = {
        "schema_version": 1,
        "ferramentas": {"permitir_pago": False, "permitir_esqueleto": True,
                        "max_chamadas_por_tool": 5, "max_chamadas_thread": 8, "retry_max": 2},
        "execucao": {"max_passos": 20, "ao_bloquear": "escalar"},
    }
    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="equipe-composicao")
        inv_a = Invariante(codigo="INV-A", enunciado="A")
        inv_b = Invariante(codigo="INV-B", enunciado="B")
        capacidade = Capacidade(nome="ctx-teste", tipo="ctx_projeto", verificacao={})
        ta = ToolkitRecord(nome="toolkit-composicao-a", policy_padrao=policy_a,
                           adaptadores_exigidos=["adaptador:Um"])
        tb = ToolkitRecord(nome="toolkit-composicao-b", policy_padrao=policy_b,
                           adaptadores_exigidos=["adaptador:Dois"])
        ta.invariantes.append(inv_a)
        ta.capacidades.append(capacidade)
        tb.invariantes.append(inv_b)
        equipe.invariantes.append(inv_b)
        equipe.toolkits.extend([ta, tb])
        sessao.add_all([equipe, ta, tb, inv_a, inv_b, capacidade])
        sessao.commit()
        from langchain_seif.services.composicao_toolkits import compor_equipe

        composto = compor_equipe(sessao, equipe.id)
        assert composto["policy"]["ferramentas"]["permitir_pago"] is False
        assert composto["policy"]["ferramentas"]["max_chamadas_por_tool"] == 2
        assert composto["policy"]["execucao"]["max_passos"] == 10
        assert set(composto["invariantes"]) == {inv_a.id, inv_b.id}
        assert composto["capacidades"] == [capacidade.id]
        assert composto["adaptadores_faltantes"] == ["adaptador:Dois", "adaptador:Um"]
    fechar_engines_projeto(str(projeto))
    set_active_project(None)


def test_runtime_so_atribui_engine_ao_binario_no_pin(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from langchain_seif.release_build import _runtime_do_projeto

    fonte = tmp_path / "fontes" / "seif"
    fonte.mkdir(parents=True)
    (fonte / "fonte.yaml").write_text("pin:\n  seif_cli_commit: abcdef1\n  engine_version: 0.8.5\n")
    monkeypatch.setattr("subprocess.run", lambda *a, **k: SimpleNamespace(
        stdout="seif 1 (commit abcdef123456, built now)"))
    runtime = _runtime_do_projeto(tmp_path, "1")
    assert runtime.seif_cli == "abcdef123456" and runtime.seif_engine == "0.8.5"
    monkeypatch.setattr("subprocess.run", lambda *a, **k: SimpleNamespace(
        stdout="seif 1 (commit abcdef123456+tree.123, built now)"))
    assert _runtime_do_projeto(tmp_path, "1").seif_engine == "desconhecido"


def test_release_recusa_artefato_com_caminho_duplicado():
    artefato = {"caminho": "context/a.md", "sha256": "sha256:" + "0" * 64, "tamanho": 0}
    with pytest.raises(ValueError, match="mesmo caminho de artefato"):
        criar_release_manifest(projeto="p", equipe="e", policy_digest="sha256:" + "1" * 64,
                               runtime=runtime_atual(), artefatos=[artefato, artefato])
