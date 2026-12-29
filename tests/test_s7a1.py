"""S7a.1: conteúdo no Langfuse, fonte interna, adaptador de contexto, pseudônimo e importação."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from helpers_agente import Cenario, Eventos, _agente_obs, fabrica, fim
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select

from langchain_seif.catalog_sync import reconstruir_banco
from langchain_seif.contexto import AdaptadorIndisponivel
from langchain_seif.database import criar_sessao_local
from langchain_seif.graph import PreflightBloqueado, construir_agente
from langchain_seif.liberacoes import registrar_liberacao
from langchain_seif.models import Comando, Fonte
from langchain_seif.observabilidade import (
    ChatRef,
    LangfuseDesligado,
    _cliente_langfuse,
    config_de_execucao,
    mascarar_conteudo,
    pseudonimo_usuario,
)
from langchain_seif.policy import Adaptadores
from langchain_seif.projects import novo_projeto, set_active_project
from langchain_seif.services.preflight import preflight

HOST_INALCANCAVEL = "http://127.0.0.1:9"
CHAVES = {"public_key": "pk-lf-falsa", "secret_key": "sk-lf-falsa", "base_url": HOST_INALCANCAVEL}


@pytest.fixture
def langfuse_limpo(monkeypatch):
    from langfuse._client.resource_manager import LangfuseResourceManager

    monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "teste")
    LangfuseResourceManager._instances.clear()
    yield
    for instancia in list(LangfuseResourceManager._instances.values()):
        instancia.shutdown()
    LangfuseResourceManager._instances.clear()


def _exportar(registrar_conteudo: bool):
    exportador = InMemorySpanExporter()
    cliente = _cliente_langfuse(registrar_conteudo, span_exporter=exportador, **CHAVES)
    with cliente.start_as_current_observation(
        name="passo", as_type="span", input={"pergunta": "dado sensivel"},
        metadata={"equipe": "E", "policy_digest": "sha256:abc"},
    ) as span:
        span.update(
            output="resposta sensivel", level="ERROR",
            status_message="falhou com argumento secreto-xyz",
        )
    cliente.flush()
    spans = exportador.get_finished_spans()
    assert spans
    return [dict(s.attributes) for s in spans]


def test_conteudo_mascarado_quando_registrar_conteudo_falso(langfuse_limpo):
    for atributos in _exportar(False):
        assert "langfuse.observation.input" not in atributos
        assert "langfuse.observation.output" not in atributos
        assert "langfuse.observation.status_message" not in atributos
        assert atributos["langfuse.observation.level"] == "ERROR"
        assert "secreto-xyz" not in str(atributos)
        assert atributos["masking.applied"] is True
        assert "dado sensivel" not in str(atributos) and "resposta sensivel" not in str(atributos)
    assert any("policy_digest" in str(a) for a in _exportar_metadados())


def _exportar_metadados():
    from langfuse._client.resource_manager import LangfuseResourceManager

    LangfuseResourceManager._instances.clear()
    return _exportar(False)


def test_conteudo_enviado_quando_registrar_conteudo_verdadeiro(langfuse_limpo):
    atributos = _exportar(True)
    assert any("dado sensivel" in a.get("langfuse.observation.input", "") for a in atributos)
    assert any("resposta sensivel" in a.get("langfuse.observation.output", "") for a in atributos)
    assert any("secreto-xyz" in a.get("langfuse.observation.status_message", "") for a in atributos)
    assert not any("masking.applied" in a for a in atributos)


def test_contrato_do_sdk_langfuse_para_a_conferencia_da_mascara(langfuse_limpo):
    """Falha alto se uma versão do SDK tirar o atributo privado que a conferência lê."""
    from langfuse import Langfuse

    cliente = Langfuse(mask_otel_spans=mascarar_conteudo, **CHAVES)
    assert cliente._resources is not None
    assert cliente._resources.mask_otel_spans is mascarar_conteudo


def test_cliente_existente_com_outra_politica_desliga_o_handler(langfuse_limpo):
    assert _cliente_langfuse(True, **CHAVES) is not None
    with pytest.raises(LangfuseDesligado) as erro:
        _cliente_langfuse(False, **CHAVES)  # reaproveitaria o cliente sem máscara
    assert erro.value.motivo == "cliente_existente_com_outra_politica"


def test_sdk_sem_resources_desliga_com_motivo(langfuse_limpo, monkeypatch):
    import langfuse

    class SemResources:
        def __init__(self, **_):
            pass

    monkeypatch.setattr(langfuse, "Langfuse", SemResources)
    with pytest.raises(LangfuseDesligado) as erro:
        _cliente_langfuse(False)
    assert erro.value.motivo == "sdk_incompativel"


def test_desligamento_emite_evento_com_o_motivo(langfuse_limpo, monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", CHAVES["public_key"])
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", CHAVES["secret_key"])
    monkeypatch.setenv("LANGFUSE_BASE_URL", HOST_INALCANCAVEL)
    assert _cliente_langfuse(True) is not None  # cliente anterior, sem máscara
    eventos, eventos2 = Eventos(), Eventos()
    with criar_sessao_local()() as sessao:
        c = _agente_obs(sessao, {
            "provedor": "langfuse", "chaves_env": ["LANGFUSE_PUBLIC_KEY"],
            "registrar_conteudo": False,
        })
        config = config_de_execucao(c.agente, c.objetivo, ChatRef("t"), eventos)
        assert config["callbacks"] == []
        assert eventos.itens == [
            ("langfuse_desligado", {"motivo": "cliente_existente_com_outra_politica"})
        ]
        monkeypatch.delenv("LANGFUSE_PUBLIC_KEY")
        config_de_execucao(c.agente, c.objetivo, ChatRef("t"), eventos2)
    assert eventos2.itens == [("langfuse_desligado", {"motivo": "chaves_ausentes"})]


def test_handler_real_importa_com_chaves_falsas_e_host_inalcancavel(
    langfuse_limpo, monkeypatch
):
    from langfuse.langchain import CallbackHandler

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", CHAVES["public_key"])
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", CHAVES["secret_key"])
    monkeypatch.setenv("LANGFUSE_BASE_URL", HOST_INALCANCAVEL)
    with criar_sessao_local()() as sessao:
        c = _agente_obs(sessao, {
            "provedor": "langfuse",
            "chaves_env": ["LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"],
        })
        config = config_de_execucao(c.agente, c.objetivo, ChatRef("t1", "sha256:s"))
    assert len(config["callbacks"]) == 1
    assert isinstance(config["callbacks"][0], CallbackHandler)
    assert config["metadata"]["langfuse_session_id"] == "t1"


def test_pseudonimo_hmac_por_projeto(tmp_path: Path, projeto_isolado):
    a = pseudonimo_usuario("ana@example.com")
    assert a == pseudonimo_usuario("ana@example.com")
    assert a != pseudonimo_usuario("beto@example.com")
    import hashlib

    assert a != "u-" + hashlib.sha256(b"ana@example.com").hexdigest()[:32]
    segredo = projeto_isolado / ".langchain-seif" / "segredo-usuario"
    assert segredo.is_file() and (segredo.stat().st_mode & 0o077) == 0

    outro = tmp_path / "outro"
    (outro / ".langchain-seif").mkdir(parents=True)
    (outro / "projeto.yaml").write_text("nome: o\nformato_versao: 1\n", encoding="utf-8")
    set_active_project(outro)
    assert pseudonimo_usuario("ana@example.com") != a


def _comando_nucleo():
    with criar_sessao_local()() as sessao:
        comando = sessao.scalar(select(Comando).where(Comando.nome_tool == "escrever_contexto"))
        assert comando is not None
        return (comando.liberacao, comando.fonte.nome, comando.fonte.confianca,
                comando.fonte.tipo, comando.efeito, comando.aprovacao, comando.idempotencia)


@pytest.mark.parametrize("sem_seif", [False, True])
def test_projeto_novo_registra_escrever_contexto_em_quarentena(tmp_path, sem_seif):
    raiz = tmp_path / "novo"
    novo_projeto(raiz, nome="Novo", liberar="classificadas" if not sem_seif else "nada", sem_seif=sem_seif)
    esperado = ("quarentena", "nucleo", "proprio", "python", "write", "humana", "registro")
    assert _comando_nucleo() == esperado
    if not sem_seif:
        reconstruir_banco()
        assert _comando_nucleo() == esperado
        reconstruir_banco()  # idempotente
        with criar_sessao_local()() as sessao:
            assert len(sessao.scalars(select(Fonte).where(Fonte.nome == "nucleo")).all()) == 1
            assert len(sessao.scalars(
                select(Comando).where(Comando.nome_tool == "escrever_contexto")
            ).all()) == 1


def test_liberacoes_yaml_nunca_tem_fonte_desconhecida(tmp_path):
    raiz = tmp_path / "novo"
    novo_projeto(raiz, nome="Novo", liberar="classificadas")
    with criar_sessao_local()() as sessao:
        comando = sessao.scalar(select(Comando).where(Comando.nome_tool == "escrever_contexto"))
        comando.liberacao = "liberado"
        registrar_liberacao(comando, motivo="teste", sessao=sessao, raiz=raiz)
        sessao.commit()
    texto = (raiz / "liberacoes.yaml").read_text(encoding="utf-8")
    assert "desconhecida" not in texto
    registros = yaml.safe_load(texto)["liberacoes"]
    assert any(r["fonte"] == "nucleo" and r["nome"] == "escrever_contexto" for r in registros)
    reconstruir_banco()
    assert "desconhecida" not in (raiz / "liberacoes.yaml").read_text(encoding="utf-8")
    assert _comando_nucleo()[0] == "liberado"  # a liberação do operador sobrevive


def test_padrao_do_contexto_e_pasta():
    assert Adaptadores().contexto == "pasta"


def test_seif_ctx_sem_binario_bloqueia_no_preflight_e_nao_substitui(projeto_isolado, monkeypatch):
    # Desde a S6b o adaptador seif-ctx existe; sem o binário ele bloqueia em vez de cair na pasta.
    from langchain_seif.config import get_settings

    monkeypatch.setenv("SEIF_BIN", "seif-inexistente-s7a1")
    get_settings.cache_clear()
    with criar_sessao_local()() as sessao:
        c = Cenario(sessao, consumer="atendimento")
        c.equipe.adaptadores = {"contexto": "seif-ctx"}
        sessao.commit()
        resultado = preflight(c.agente.id, sessao=sessao)
        assert resultado["status"] == "BLOCKED"
        assert any(a["codigo"] == "SEIF_INDISPONIVEL" and a["porta"] == "contexto" for a in resultado["achados"])
        with pytest.raises(PreflightBloqueado):
            construir_agente(c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()]))
        with pytest.raises(AdaptadorIndisponivel):
            construir_agente(
                c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()]),
                exigir_preflight=False,
            )


def test_equipe_nova_sem_adaptadores_usa_pasta_e_passa_no_preflight(projeto_isolado):
    with criar_sessao_local()() as sessao:
        c = Cenario(sessao)
        sessao.commit()
        resultado = preflight(c.agente.id, sessao=sessao)
        assert not any(a["codigo"] == "ADAPTADOR_INDISPONIVEL" for a in resultado["achados"])
