"""S9c: porta integracao, registro por lista permitida, extensões por namespace e preflight."""

from __future__ import annotations

import json
import sys

import pytest
from helpers_agente import Cenario
from helpers_release import montar_projeto_exemplo
from pydantic import ValidationError

from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.integracao import (
    Integracao,
    IntegracaoInvalida,
    carregar_integracao,
    conferir_extensoes,
    integracoes_registradas,
)
from langchain_seif.release import ReleaseExtensoes, criar_release_manifest, runtime_atual
from langchain_seif.release_build import ReleaseRecusado, construir_release
from langchain_seif.runtime import carregar
from langchain_seif.services.preflight import preflight

REF = "integracao_falsa:IntegracaoExemplo"


@pytest.fixture
def permitida(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("INTEGRACOES_PERMITIDAS", json.dumps([REF]))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_extensoes_exigem_namespace_x():
    ReleaseExtensoes(release={"x-a": 1}, tool={"t": {"x-b": {}}}, consumer={"c": {"x-c": []}}, equipe={"x-d": 0})
    for ruim in ({"release": {"campo": 1}}, {"tool": {"t": {"sem-x": 1}}}, {"equipe": {"x-": 1}},
                 {"consumer": {"c": {"X-maiusculo": 1}}}):
        with pytest.raises(ValidationError, match="namespace"):
            ReleaseExtensoes.model_validate(ruim)
    base = {"projeto": "p", "equipe": "e", "policy_digest": "sha256:" + "1" * 64, "runtime": runtime_atual(seif="1")}
    a = criar_release_manifest(**base, extensoes={"release": {"x-a": 1}})
    b = criar_release_manifest(**base, extensoes={"release": {"x-a": 2}})
    assert a.digest != b.digest  # dentro do digest do release


def test_registro_so_pela_lista_permitida():
    with pytest.raises(IntegracaoInvalida, match="lista permitida"):
        carregar_integracao(REF, permitidas=[])
    sys.modules.pop("integracao_falsa", None)
    with pytest.raises(IntegracaoInvalida):
        carregar_integracao(REF, permitidas=[])
    assert "integracao_falsa" not in sys.modules  # fora da lista, nada é importado
    adaptador = carregar_integracao(REF, permitidas=[REF])
    assert isinstance(adaptador, Integracao) and adaptador.namespace == "x-exemplo"
    for ruim in ("integracao_falsa:NamespaceErrado", "integracao_falsa:SemProtocolo",
                 "modulo_que_nao_existe:X", "sem-dois-pontos"):
        with pytest.raises(IntegracaoInvalida):
            carregar_integracao(ruim, permitidas=[ruim])
    with pytest.raises(IntegracaoInvalida, match="duas vezes"):
        integracoes_registradas([REF, REF])


def test_conferir_extensoes_avisa_sem_adaptador_e_valida_com_schema():
    extensoes = ReleaseExtensoes(release={"x-exemplo": {"rotulo": "a"}, "x-outro": {"livre": True}})
    registradas = {"x-exemplo": carregar_integracao(REF, permitidas=[REF])}
    relatorio = conferir_extensoes(extensoes, registradas)
    assert relatorio.ok and relatorio.avisos == ["namespace x-outro sem adaptador registrado: guardado sem validação"]
    ruim = ReleaseExtensoes(tool={"t": {"x-exemplo": {"rotulo": "a", "inesperado": 1}}})
    assert not conferir_extensoes(ruim, registradas).ok


def test_preflight_avisa_namespace_sem_adaptador_e_bloqueia_extensao_invalida(sessao, projeto_isolado, permitida):
    c = Cenario(sessao)
    sessao.commit()
    (projeto_isolado / "extensoes.yaml").write_text("release:\n  x-desconhecido: {a: 1}\n")
    achado = next(a for a in preflight(c.agente.id, sessao=sessao)["achados"] if a["codigo"] == "EXTENSAO_SEM_ADAPTADOR")
    assert achado["status"] == "READY_WITH_UNKNOWNS" and "x-desconhecido" in achado["mensagem"]
    (projeto_isolado / "extensoes.yaml").write_text("release:\n  x-exemplo: {peso: nao-e-numero}\n")
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert "EXTENSAO_INVALIDA" in codigos
    (projeto_isolado / "extensoes.yaml").write_text("release:\n  campo_solto: 1\n")
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert "INTEGRACAO_INVALIDA" in codigos


def test_release_leva_as_extensoes_e_o_adaptador_valida_e_exporta(tmp_path, permitida):
    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    try:
        with criar_sessao_local()() as sessao:
            pasta, manifesto = construir_release(sessao, raiz, equipe_id)
        assert manifesto.extensoes.release == {"x-exemplo": {"rotulo": "referencia", "peso": 2}}
        release = carregar(pasta, digest_esperado=manifesto.digest)
        assert release.extensoes("x-exemplo")["tool"] == {"registrar_nota": {"rotulo": "escrita"}}
        validacao = release.validar_integracoes()
        assert validacao["extensoes"].ok and validacao["adaptadores"]["x-exemplo"].avisos == []
        adaptador = integracoes_registradas()["x-exemplo"]
        [arquivo] = adaptador.exportar(release, tmp_path / "export")
        assert json.loads(arquivo.read_text())["release"] == manifesto.digest
        # extensão inválida para o adaptador registrado: o release não é construído
        (raiz / "extensoes.yaml").write_text("release:\n  x-exemplo: {rotulo: 1, peso: errado}\n")
        with criar_sessao_local()() as sessao, pytest.raises(ReleaseRecusado):
            construir_release(sessao, raiz, equipe_id)
    finally:
        fechar_engines_projeto(str(raiz))


def test_nenhum_adaptador_especifico_no_pacote():
    from importlib import resources

    pacote = resources.files("langchain_seif")
    nomes = {p.name for p in pacote.iterdir()}
    assert "integracao.py" in nomes
    texto = (pacote / "integracao.py").read_text(encoding="utf-8")
    assert "class Integracao(Protocol)" in texto and "x-exemplo" not in texto
