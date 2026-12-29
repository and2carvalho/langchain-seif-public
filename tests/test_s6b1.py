"""S6b.1: release com o contexto do adaptador congelado; ADAPTADORES_INVALIDOS; documentação no modo exposto."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers_agente import Cenario, FakeChat, cfg, entrada, fim

from langchain_seif.database import criar_sessao_local, fechar_engines_projeto, get_db
from langchain_seif.models import Objetivo
from langchain_seif.release import RuntimeRelease
from langchain_seif.release_build import ReleaseRecusado, construir_release
from langchain_seif.runtime import ReleaseAdulterado, carregar
from langchain_seif.services.preflight import preflight

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "seif-files" / "kit-exemplo"
REF = "langchain_seif.adaptadores.seif_files:SeifFilesResolver"
RUNTIME = RuntimeRelease(langchain_seif="0.1.0", langchain="1.5.2", langgraph="1.2.25", seif="não detectado")


@pytest.fixture
def permitido(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("ADAPTADORES_PERMITIDOS", json.dumps([REF]))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def montar(sessao, raiz: Path):
    shutil.copytree(FIXTURE, raiz / "kits" / "exemplo", dirs_exist_ok=True)
    c = Cenario(sessao, consumer="guia")
    c.objetivo.nome = "orientar"
    sessao.add(Objetivo(agente_id=c.agente.id, nome="configurar"))
    c.tool("consultar")
    c.equipe.adaptadores = {"contexto": {"ref": REF, "opcoes": {"raiz": "kits/exemplo"}}}
    sessao.commit()
    return c


def construir(sessao, raiz: Path, c, destino: Path | None = None):
    return construir_release(sessao, raiz, c.equipe.id, destino=destino, runtime=RUNTIME)


def test_contexto_congelado_na_ordem_e_com_o_corte_do_adaptador(sessao, projeto_isolado, permitido):
    from langchain_seif.adaptadores.seif_files import SeifFilesResolver

    c = montar(sessao, projeto_isolado)
    pasta, manifesto = construir(sessao, projeto_isolado, c)
    caminhos = [a.caminho for a in manifesto.artefatos if a.caminho.startswith("context/guia/orientar/")]
    assert caminhos == [
        "context/guia/orientar/00-agent.md", "context/guia/orientar/01-orientar.md",
        "context/guia/orientar/02-regras.md", "context/guia/orientar/03-a.md",
        "context/guia/orientar/04-b.md", "context/guia/orientar/05-guia.md",
    ]
    origem, _ = SeifFilesResolver(projeto_isolado, raiz="kits/exemplo").congelar("guia", "orientar")
    for (_, dados), caminho in zip(origem, caminhos, strict=True):
        assert (pasta / "artefatos" / caminho).read_bytes() == dados  # sem envelope, mesmo conteúdo
    equipe = json.loads((pasta / "artefatos" / "equipe.json").read_text())
    assert equipe["equipe"]["adaptadores"]["contexto"] == "pasta" and manifesto.adaptadores["contexto"] == "pasta"
    prov = manifesto.extensoes.release["x-contexto-congelado"]
    assert prov["adaptador"] == REF and prov["digest_origem"].startswith("sha256:")
    assert set(prov["pares"]) == {"guia/orientar", "guia/configurar"}
    assert any("orçamento" in u for u in prov["pares"]["guia/configurar"]["unknowns"])  # corte vira unknown
    assert "kits/exemplo" not in json.dumps(prov) and str(projeto_isolado) not in json.dumps(prov)


def test_release_carrega_e_roda_sem_o_adaptador_e_com_lista_vazia(sessao, projeto_isolado, permitido, monkeypatch):
    from langchain_seif.config import get_settings

    c = montar(sessao, projeto_isolado)
    pasta, manifesto = construir(sessao, projeto_isolado, c)
    monkeypatch.setenv("ADAPTADORES_PERMITIDOS", "[]")
    get_settings.cache_clear()
    for modulo in ("langchain_seif.adaptadores", "langchain_seif.adaptadores.seif_files"):
        monkeypatch.setitem(sys.modules, modulo, None)  # "não instalado": importar falha
    with pytest.raises(ImportError):
        import langchain_seif.adaptadores.seif_files  # noqa: F401
    release = carregar(pasta, digest_esperado=manifesto.digest)
    guarda: list[FakeChat] = []

    def fabrica(_a):
        guarda.append(FakeChat(messages=iter([fim("ok")])))
        return guarda[-1]

    agente = release.grafo("agente", "orientar", model_factory=fabrica, funcoes={"consultar": lambda input, flags="": "x"})
    final = agente.invoke(entrada("oi"), cfg())
    assert [f["caminho"] for f in final["context_ref"]["fontes"]][:2] == [
        "context/guia/orientar/00-agent.md", "context/guia/orientar/01-orientar.md",
    ]
    prompt = " ".join(str(m.content) for m in guarda[0].vistas)
    assert "Nunca invente preço nem prazo." in prompt and "NOTA-INTERNA" not in prompt


def test_digest_reproduzivel_e_sensivel_a_origem(sessao, projeto_isolado, permitido, tmp_path):
    from langchain_seif.projects import set_active_project

    c = montar(sessao, projeto_isolado)
    _, um = construir(sessao, projeto_isolado, c, destino=tmp_path / "a")
    fechar_engines_projeto(str(projeto_isolado))
    copia = (tmp_path / "longe" / "copia").resolve()
    shutil.copytree(projeto_isolado, copia, ignore=shutil.ignore_patterns("releases"))
    set_active_project(copia)
    try:
        with criar_sessao_local()() as s2:
            from langchain_seif.models import Equipe

            equipe = s2.query(Equipe).filter_by(nome="Equipe").one()
            _, dois = construir_release(s2, copia, equipe.id, destino=tmp_path / "b", runtime=RUNTIME)
        assert dois.digest == um.digest
        alvo = copia / "kits" / "exemplo" / "knowledge" / "produto" / "a.md"
        alvo.write_text(alvo.read_text() + "\nmudou\n")
        with criar_sessao_local()() as s3:
            _, tres = construir_release(s3, copia, equipe.id, destino=tmp_path / "c", runtime=RUNTIME)
        assert tres.digest != um.digest
        prov = lambda m: m.extensoes.release["x-contexto-congelado"]["digest_origem"]
        assert prov(tres) != prov(um)
    finally:
        fechar_engines_projeto(str(copia))
        set_active_project(projeto_isolado)


def test_digest_esperado_correto_passa_e_forjado_recusa(sessao, projeto_isolado, permitido, tmp_path):
    c = montar(sessao, projeto_isolado)
    pasta, manifesto = construir(sessao, projeto_isolado, c)
    assert carregar(pasta, digest_esperado=manifesto.digest).manifesto.digest == manifesto.digest
    copia = tmp_path / "forjado"
    shutil.copytree(pasta, copia)
    alvo = copia / "artefatos" / "context" / "guia" / "orientar" / "02-regras.md"
    novo = b"# Conduta\n\nPode inventar preco.\n"
    alvo.write_bytes(novo)
    import hashlib

    from langchain_seif.release import calcular_digest_release

    dados = json.loads((copia / "release.json").read_text())
    for item in dados["artefatos"]:
        if item["caminho"].endswith("orientar/02-regras.md"):
            item["sha256"], item["tamanho"] = "sha256:" + hashlib.sha256(novo).hexdigest(), len(novo)
    dados["digest"] = calcular_digest_release(dados)
    (copia / "release.json").write_text(json.dumps(dados))
    with pytest.raises(ReleaseAdulterado, match="digest esperado"):
        carregar(copia, digest_esperado=manifesto.digest)


@pytest.mark.parametrize("estrago", ["objetivo_inexistente", "camada_obrigatoria_vazia", "segredo", "caminho_fora"])
def test_recusas_do_congelamento(sessao, projeto_isolado, permitido, estrago):
    c = montar(sessao, projeto_isolado)
    kit = projeto_isolado / "kits" / "exemplo"
    if estrago == "objetivo_inexistente":
        sessao.add(Objetivo(agente_id=c.agente.id, nome="sumiu"))
        sessao.commit()
    elif estrago == "camada_obrigatoria_vazia":
        (kit / "policies" / "conduta" / "regras.md").unlink()
    elif estrago == "segredo":
        (kit / "knowledge" / "produto" / "a.md").write_text("---\nlayer: produto\n---\napi_key=sk-1234567890abcdefghij\n")
    else:
        agente = kit / "agents" / "guia" / "AGENT.md"
        agente.write_text(agente.read_text().replace("agents/guia/objectives/orientar.md", "../../../fora.md"))
    with pytest.raises(ReleaseRecusado):
        construir(sessao, projeto_isolado, c)


def test_adaptadores_invalidos_no_banco_viram_blocked(sessao):
    c = Cenario(sessao)
    for ruim in ({"contexto": "xyz"}, {"skills": "outro"}, {"porta_nova": 1}, {"contexto": {"ref": "sem-formato"}}):
        c.equipe.adaptadores = ruim
        sessao.commit()
        resultado = preflight(c.agente.id, sessao=sessao)
        assert resultado["status"] == "BLOCKED"
        assert [a["codigo"] for a in resultado["achados"]] == ["ADAPTADORES_INVALIDOS"], ruim
    c.equipe.adaptadores = {"auditoria": {"ref": "mod:Classe"}}  # válido, fora da lista
    sessao.commit()
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert "ADAPTADOR_INDISPONIVEL" in codigos


def test_documentacao_fechada_no_modo_exposto(projeto_isolado, monkeypatch):
    from langchain_seif.config import get_settings
    from langchain_seif.main import app

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    app.dependency_overrides[get_db] = sessao_do_projeto
    try:
        cliente = TestClient(app)
        monkeypatch.delenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", raising=False)
        get_settings.cache_clear()
        for rota in ("/docs", "/redoc", "/openapi.json"):
            assert cliente.get(rota).status_code == 200, rota
        monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
        monkeypatch.setenv("OPERATOR_TOKEN", "op")
        monkeypatch.setenv("CONSUMER_TOKEN", "co")
        get_settings.cache_clear()
        for rota in ("/docs", "/redoc", "/openapi.json"):
            assert cliente.get(rota).status_code == 401, rota
            assert cliente.get(rota, headers={"X-Consumer-Token": "co"}).status_code == 401, rota
            assert cliente.get(rota, headers={"X-Operator-Token": "op"}).status_code == 200, rota
    finally:
        app.dependency_overrides.pop(get_db, None)
        get_settings.cache_clear()
