"""S6e: contrato do protocolo como dado, portão de comportamento e identidade ``x-seif``.

Sem SEIF (sem a integração ``x-seif``), nada muda e nada avisa. Os vetores do corpus 055
rodam só com o pacote ``seif_protocol_contract`` (ou o clone ao lado) e o corpus.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest
import yaml
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.protocolo import (
    ARQUIVO,
    carregar_protocolo,
    comportamento_ativo,
    gerar_de_contrato,
)
from langchain_seif.release import RuntimeRelease
from langchain_seif.release_build import construir_release
from langchain_seif.services.preflight import preflight

RAIZ_REPO = Path(__file__).resolve().parents[1]
CONTRATO = Path(os.environ.get("SEIF_PROTOCOL_CONTRACT") or RAIZ_REPO.parent.parent / "seif-protocol-contract")
REF = "langchain_seif.adaptadores.seif_protocolo:SeifProtocolo"


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


@pytest.fixture
def com_seif(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("INTEGRACOES_PERMITIDAS", json.dumps([REF]))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def referencia(monkeypatch):
    """O código de referência do protocolo: instalado (extra) ou do clone ao lado."""
    try:
        import seif_protocol_contract.asset_version_v1  # noqa: F401
    except ImportError:
        if not (CONTRATO / "src" / "seif_protocol_contract").is_dir():
            pytest.skip("seif_protocol_contract indisponível")
        monkeypatch.syspath_prepend(str(CONTRATO / "src"))
    from seif_protocol_contract import asset_version_v1

    return asset_version_v1


@pytest.fixture
def sem_pacote(monkeypatch):
    for nome in ("seif_protocol_contract", "seif_protocol_contract.asset_version_v1"):
        monkeypatch.setitem(sys.modules, nome, None)


def construir(raiz: Path, equipe_id: int):
    with criar_sessao_local()() as sessao:
        return construir_release(sessao, raiz, equipe_id, destino=raiz / "out", runtime=RuntimeRelease(**RUNTIME_FIXO))


def codigos(equipe_id_do_agente: int = 1) -> set[str]:
    with criar_sessao_local()() as sessao:
        return {a["codigo"] for a in preflight(equipe_id_do_agente, sessao=sessao)["achados"]}


# --------------------------------------------------------------------------- sem SEIF


def test_sem_seif_nada_muda_nem_avisa(exemplo, sem_pacote):
    raiz, equipe_id = exemplo
    assert not (raiz / ARQUIVO).exists()
    assert carregar_protocolo(raiz).origem == "seed"
    assert comportamento_ativo("x-seif-digest", raiz) is False
    assert not {c for c in codigos() if c.startswith("PROTOCOLO")}
    _, manifesto = construir(raiz, equipe_id)
    assert "x-seif" not in manifesto.extensoes.release


def test_portao_exige_integracao_e_superficie(exemplo, com_seif):
    raiz, _ = exemplo
    assert comportamento_ativo("x-seif-digest", raiz) is True
    assert comportamento_ativo("inventado", raiz) is False
    (raiz / ARQUIVO).write_text(yaml.safe_dump({"versao": 1, "superficies": [
        {"protocolo": "SEIF-SKILL-v1", "estado": "candidata", "comportamentos": []},
        {"protocolo": "SEIF-QUALQUER-v9", "estado": "estavel", "comportamentos": ["x-seif-digest"]},
        {"protocolo": "SEIF-EVIDENCE-v1", "estado": "estavel", "comportamentos": ["liberar-tudo"]},
    ]}))
    contrato = carregar_protocolo(raiz)  # desconhecidos são avisos, não erro
    assert len(contrato.avisos) == 2 and contrato.comportamentos() == set()
    assert comportamento_ativo("x-seif-digest", raiz) is False
    assert "PROTOCOLO_AVISO" in codigos()


# --------------------------------------------------------------------------- sincronizar


def contrato_fixture(pasta: Path, *, versao_manifesto: str = "v0.1") -> Path:
    (pasta / "corpus").mkdir(parents=True, exist_ok=True)
    (pasta / "corpus" / "protocol-conformance-manifest-v0.1.json").write_text(json.dumps({
        "protocol_conformance_manifest_version": versao_manifesto,
        "first_baseline_surfaces": ["SEIF-EVIDENCE-v1", "SEIF-ENVELOPE-v1.1"],
        "entries": [{"id": "x", "layer": "SEIF-DELIVERY-RECEIPT-v1/candidate", "in_first_baseline": False}],
    }))
    (pasta / "corpus" / "055-asset-version-identity.json").write_text(json.dumps({
        "directories": [{"id": "d"}], "prompts": [{"input": {"profile": "langfuse-prompt/1"}}],
    }))
    return pasta


def test_sincronizar_gera_do_manifesto_e_e_idempotente(exemplo, tmp_path, monkeypatch):
    from langchain_seif.config import get_settings

    raiz, _ = exemplo
    origem = contrato_fixture(tmp_path / "contrato")
    monkeypatch.setenv("OPERATOR_TOKEN", "")
    get_settings.cache_clear()
    argumentos = ["protocolo", "sincronizar", "--de", str(origem), "--projeto", str(raiz)]
    assert CliRunner().invoke(app, argumentos).exit_code != 0  # arquivo do operador
    monkeypatch.setenv("OPERATOR_TOKEN", "op-s6e")
    get_settings.cache_clear()
    primeiro = CliRunner().invoke(app, argumentos)
    assert primeiro.exit_code == 0, primeiro.output
    texto = (raiz / ARQUIVO).read_text()
    contrato = carregar_protocolo(raiz)
    assert contrato.origem == ARQUIVO and contrato.comportamentos() == {"x-seif-digest", "recibo-entrega"}
    estados = {(s.protocolo, s.perfil): s.estado for s in contrato.superficies}
    assert estados[("SEIF-EVIDENCE-v1", None)] == "estavel"
    assert estados[("SEIF-SKILL-v1", "agent-skills-dir/1")] == "candidata"
    segundo = CliRunner().invoke(app, argumentos)
    assert segundo.exit_code == 0 and json.loads(segundo.stdout)["mudou"] is False
    assert (raiz / ARQUIVO).read_text() == texto
    # Mudou o manifesto: pede confirmação; recusada, o arquivo fica como estava.
    contrato_fixture(origem, versao_manifesto="v0.2")
    recusado = CliRunner().invoke(app, argumentos, input="n\n")
    assert recusado.exit_code == 1 and (raiz / ARQUIVO).read_text() == texto
    aceito = CliRunner().invoke(app, [*argumentos, "--sim"])
    assert aceito.exit_code == 0 and "v0.2" in (raiz / ARQUIVO).read_text()
    get_settings.cache_clear()


def test_seed_e_exemplo_sem_origem_privada():
    seed = yaml.safe_load((RAIZ_REPO / "src" / "langchain_seif" / "seed" / ARQUIVO).read_text())
    assert set(seed["fonte"]) == {"origem"}  # sem commit, sha256 nem nome de repositório
    assert carregar_protocolo().comportamentos() == {"x-seif-digest"}


def test_contrato_gerado_do_clone_tem_as_superficies_do_exemplo():
    if not (CONTRATO / "corpus" / "protocol-conformance-manifest-v0.1.json").is_file():
        pytest.skip("contrato de referência indisponível")
    gerado = {(s["protocolo"], s.get("perfil")) for s in gerar_de_contrato(CONTRATO)["superficies"]}
    assert {("SEIF-EVIDENCE-v1", None), ("SEIF-SKILL-v1", "agent-skills-dir/1")} <= gerado


# --------------------------------------------------------------------------- identidade x-seif


def test_vetores_do_corpus_055(referencia):
    from langchain_seif.adaptadores.seif_protocolo import identidade_de_skill

    corpus_arquivo = CONTRATO / "corpus" / "055-asset-version-identity.json"
    if not corpus_arquivo.is_file():
        pytest.skip("corpus 055 indisponível")
    aplicados = 0
    for caso in json.loads(corpus_arquivo.read_text())["directories"]:
        entradas, esperado = caso["input"]["entries"], caso["expected"]
        if "error" in esperado or any(e["type"] != "file" for e in entradas):
            continue  # o framework só lê arquivos de skill
        arquivos = {e["path"]: (base64.b64decode(e["bytes_base64"]), e["executable"]) for e in entradas}
        identidade = identidade_de_skill(caso["input"]["root_name"], arquivos)
        assert identidade == {"version_digest": esperado["version_digest"],
                              "capture_digest": esperado["capture_digest"]}, caso["id"]
        aplicados += 1
    assert aplicados >= 1


def test_release_com_seif_guarda_a_identidade_e_nao_muda_o_pin(exemplo, com_seif, referencia):
    raiz, equipe_id = exemplo
    _, manifesto = construir(raiz, equipe_id)
    identidade = manifesto.extensoes.release["x-seif"]["identidade"]
    assert identidade["perfil"] == "agent-skills-dir/1" and "commit" in identidade
    pasta = raiz / "skills" / "ancoragem-do-workspace"
    arvore = [referencia.TreeEntry(p.relative_to(pasta).as_posix(), "file", p.read_bytes(),
                                   bool(p.stat().st_mode & 0o111))
              for p in sorted(pasta.rglob("*")) if p.is_file()]
    esperado = referencia.directory_version("ancoragem-do-workspace", arvore)
    assert identidade["skills"]["ancoragem-do-workspace"]["version_digest"] == esperado.version_digest
    pins = {s.id: s.pin for s in manifesto.skills}
    # Nosso pin `fixo` é outro digest e não muda com o x-seif.
    assert pins["ancoragem-do-workspace"].valor != esperado.version_digest
    assert "PROTOCOLO_SEIF_INDISPONIVEL" not in codigos()


def test_sem_pacote_o_campo_fica_ausente_e_o_preflight_avisa(exemplo, com_seif, sem_pacote):
    raiz, equipe_id = exemplo
    with criar_sessao_local()() as sessao:
        resultado = preflight(1, sessao=sessao)
    achado = next(a for a in resultado["achados"] if a["codigo"] == "PROTOCOLO_SEIF_INDISPONIVEL")
    assert achado["status"] == "READY_WITH_UNKNOWNS"
    _, manifesto = construir(raiz, equipe_id)
    assert "identidade" not in (manifesto.extensoes.release.get("x-seif") or {})
