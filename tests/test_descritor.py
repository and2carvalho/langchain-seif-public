"""Descritor de projeto neutro (``projeto descrever``): só leitura, sem consumidor externo."""

from __future__ import annotations

import json

import pytest
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from typer.testing import CliRunner

from langchain_seif.aceites import arquivos_pendentes
from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.descritor import FORMATO_V1, FORMATO_V2, descrever_projeto


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


MANIFESTO = {"nome": "exemplo", "formato_versao": 1}


def _estado_do_banco(sessao):
    from langchain_seif.models import AceiteArquivo, Comando

    return ([(c.id, c.liberacao, c.efeito, c.efeito_classificado) for c in sessao.query(Comando).order_by(Comando.id)],
            [(a.arquivo, a.digest_aceito) for a in sessao.query(AceiteArquivo).order_by(AceiteArquivo.arquivo)])


def test_descritor_do_projeto_exemplo(exemplo):
    raiz, equipe_id = exemplo
    with criar_sessao_local()() as sessao:
        antes = _estado_do_banco(sessao)
        descritor = descrever_projeto(sessao, raiz, MANIFESTO, formato="v1")
        assert _estado_do_banco(sessao) == antes  # só leitura
        pendentes = arquivos_pendentes(raiz, sessao)
    assert descritor["formato"] == FORMATO_V1 and descritor["tipo"] == "unitario" and descritor["membros"] == []
    equipe = next(e for e in descritor["equipes"] if e["id"] == equipe_id)
    assert equipe["consumers"] and all({"agente", "consumer_id", "objetivos"} <= set(c) for c in equipe["consumers"])
    assert equipe["preflight"]["status"] in {"READY", "READY_WITH_UNKNOWNS", "BLOCKED"}
    assert descritor["aceites"]["pendentes"] == [p["arquivo"] for p in pendentes]
    assert descritor["tools"]["total"] >= 2
    assert descritor["releases"] == [] and descritor["unknowns"] == []
    nao_prontos = [a for a in equipe["preflight"]["agentes"] if a["status"] != "READY"]
    assert len([p for p in descritor["pendente"] if p["tipo"] == "preflight"]) == len(nao_prontos)
    assert str(raiz.parent) not in json.dumps(descritor)


def test_pendente_lista_aceite_mudado_e_tools_em_quarentena(exemplo):
    raiz, _ = exemplo
    (raiz / "fluxos" / "verificar.yaml").write_text(
        (raiz / "fluxos" / "verificar.yaml").read_text() + "\n# mudança\n", encoding="utf-8")
    with criar_sessao_local()() as sessao:
        from langchain_seif.models import Comando

        sessao.query(Comando).first().liberacao = "quarentena"
        sessao.commit()
        descritor = descrever_projeto(sessao, raiz, MANIFESTO, com_preflight=False, formato="v1")
    assert "fluxos/verificar.yaml" in descritor["aceites"]["pendentes"]
    assert {"tipo": "aceite", "ref": "fluxos/verificar.yaml",
            "motivo": "arquivo de segurança mudou desde o aceite"} in descritor["pendente"]
    assert any(p["tipo"] == "liberacao" for p in descritor["pendente"])
    assert "preflight" not in descritor["equipes"][0]
    assert descritor["unknowns"] == ["preflight não executado (--sem-preflight)"]


def test_releases_integros_e_adulterados(exemplo):
    from langchain_seif.release import RuntimeRelease
    from langchain_seif.release_build import construir_release

    raiz, equipe_id = exemplo
    with criar_sessao_local()() as sessao:
        pasta, manifesto = construir_release(sessao, raiz, equipe_id, runtime=RuntimeRelease(**RUNTIME_FIXO))
        copia = pasta.parent / "adulterado"
        import shutil

        shutil.copytree(pasta, copia)
        artefato = next(p for p in (copia / "artefatos").rglob("*") if p.is_file())
        artefato.write_bytes(artefato.read_bytes() + b"x")
        descritor = descrever_projeto(sessao, raiz, MANIFESTO, com_preflight=False, formato="v1")
    por_pasta = {r["pasta"]: r for r in descritor["releases"]}
    assert por_pasta[f"releases/{pasta.name}"] == {"pasta": f"releases/{pasta.name}", "integridade_interna": True,
                                                   "digest_declarado": manifesto.digest,
                                                   "policy_digest": manifesto.policy_digest}
    assert por_pasta["releases/adulterado"]["integridade_interna"] is False


def test_cli_projeto_descrever(exemplo):
    raiz, _ = exemplo
    resultado = CliRunner().invoke(app, ["projeto", "descrever", "--projeto", str(raiz), "--sem-preflight"])
    assert resultado.exit_code == 0, resultado.output
    dados = json.loads(resultado.output)
    assert dados["formato"] == FORMATO_V2 and dados["projeto"]["nome"]
    v1 = CliRunner().invoke(app, ["projeto", "descrever", "--projeto", str(raiz), "--sem-preflight", "--formato", "v1"])
    assert v1.exit_code == 0, v1.output
    assert json.loads(v1.output)["formato"] == FORMATO_V1
