"""Testes de fallbackResponse e currentnessExcluded vindos do seif-ctx (seif-cli#1112)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from helpers_agente import Cenario, FakeChat, cfg, entrada, fim

from langchain_seif.adaptadores.seif_ctx import SeifCtxResolver
from langchain_seif.contexto import (
    ContextoBloqueado,
    extrair_currentness_excluded,
    formatar_explicacao_contexto,
    normalizar_fallback_response,
)
from langchain_seif.graph import construir_agente


@pytest.fixture(autouse=True)
def log_do_seif_falso(monkeypatch):
    from langchain_seif.adaptadores import seif_ctx

    original = seif_ctx.ambiente_seif

    def com_log():
        extra = {k: os.environ[k] for k in ("FAKE_SEIF_LOG",) if k in os.environ}
        return {**original(), **extra}

    monkeypatch.setattr(seif_ctx, "ambiente_seif", com_log)


def _projeto_ctx(raiz: Path, resolucoes: dict) -> Path:
    pasta = raiz / "context"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "seif.yaml").write_text("format: seif.files.v1\nname: sintetico\n", encoding="utf-8")
    descricao = {"consumers": {"atendimento": ["responder"]}, "resolucoes": resolucoes}
    (pasta / "fake-ctx.json").write_text(json.dumps(descricao), encoding="utf-8")
    return pasta


def test_normalizar_fallback_response_e_currentness_excluded():
    assert normalizar_fallback_response(None) is None
    assert normalizar_fallback_response({"situation": "unknown", "text": "x"}) is None
    assert normalizar_fallback_response({"situation": "gap", "text": "   "}) is None
    assert normalizar_fallback_response({"situation": "gap", "text": "x" * 601}) is None
    assert normalizar_fallback_response({"situation": "STALE", "text": "  Dado vencido.\x00  "}) == {
        "situation": "stale",
        "text": "Dado vencido.",
    }
    excl = extrair_currentness_excluded({
        "layers": [
            {
                "layer": "knowledge",
                "applicable": "APPLICABLE",
                "desired": "INCLUDE",
                "currentnessExcluded": [
                    {
                        "ref": "mat_1",
                        "locator": "knowledge/old.md",
                        "state": "STALE",
                        "reason": "old date",
                        "content": "SEGREDO-NAO-VAZAR",
                    },
                    "item-malformado",
                ],
            },
            {
                "layer": "sealed",
                "applicable": "APPLICABLE",
                "desired": "EXCLUDE",
                "currentnessExcluded": [
                    {"ref": "mat_secret", "locator": "sealed/doc.md", "state": "STALE", "reason": "old"}
                ],
            },
            {
                "layer": "oos",
                "applicable": "NOT_APPLICABLE",
                "desired": "INCLUDE",
                "currentnessExcluded": [
                    {"ref": "mat_oos", "locator": "oos/doc.md", "state": "STALE", "reason": "old"}
                ],
            },
        ]
    })
    assert excl == [
        {"ref": "mat_1", "locator": "knowledge/old.md", "state": "STALE", "reason": "old date"}
    ]
    assert "SEGREDO-NAO-VAZAR" not in json.dumps(excl)
    assert "sealed/doc.md" not in json.dumps(excl)
    assert "oos/doc.md" not in json.dumps(excl)
    # Limite de itens e sanitização de campos
    muitos = extrair_currentness_excluded({
        "layers": [
            {
                "layer": "knowledge",
                "currentnessExcluded": [
                    {"ref": f"mat_{i}", "locator": f"knowledge/{i}.md", "state": "STALE", "reason": "r" * 400}
                    for i in range(60)
                ],
            }
        ]
    })
    assert len(muitos) == 50
    assert len(muitos[0]["reason"]) == 200
    assert extrair_currentness_excluded({"layers": "nao-lista"}) == []


def test_seif_ctx_preserva_fallback_e_excluidos_sem_conteudo(fake_seif, projeto_isolado):
    _projeto_ctx(projeto_isolado, {
        "atendimento/responder": {
            "status": "RESOLVED_WITH_UNKNOWNS",
            "unknowns": [{"layer": "knowledge", "reason": "STALE"}],
            "fallbackResponse": {"situation": "stale", "text": "Esta nota está desatualizada."},
            "layers": [
                {
                    "layer": "knowledge",
                    "currentnessExcluded": [
                        {
                            "ref": "mat_old",
                            "locator": "knowledge/old.md",
                            "state": "STALE",
                            "reason": "older than 30 days",
                            "content": "SEGREDO-EXCLUIDO-123",
                        }
                    ],
                }
            ],
        }
    })
    res = SeifCtxResolver(projeto_isolado).resolver_contexto("atendimento", "responder")
    assert res.status == "READY_WITH_UNKNOWNS"
    assert res.fallback_response == {"situation": "stale", "text": "Esta nota está desatualizada."}
    assert res.diagnostico is not None
    assert res.diagnostico["fallback_response"] == res.fallback_response
    assert res.diagnostico["currentness_excluded"] == [
        {
            "ref": "mat_old",
            "locator": "knowledge/old.md",
            "state": "STALE",
            "reason": "older than 30 days",
        }
    ]
    assert "SEGREDO-EXCLUIDO-123" not in json.dumps(res.model_dump())

    texto = formatar_explicacao_contexto({"atendimento": {"diagnostico": res.diagnostico}})
    assert "fallback=stale" in texto
    assert "excluidos_atualidade=1" in texto
    assert "knowledge/old.md (STALE, older than 30 days)" in texto
    assert "SEGREDO-EXCLUIDO-123" not in texto
    assert "desatualizada" not in texto


def test_seif_ctx_blocked_propaga_fallback(fake_seif, projeto_isolado):
    _projeto_ctx(projeto_isolado, {
        "atendimento/responder": {
            "status": "BLOCKED",
            "reason": "MISSING_REQUIRED_CONTEXT",
            "fallbackResponse": {"situation": "blocked", "text": "Contexto obrigatório indisponível."},
        }
    })
    with pytest.raises(ContextoBloqueado) as exc_info:
        SeifCtxResolver(projeto_isolado).resolver_contexto("atendimento", "responder")
    assert exc_info.value.reason == "MISSING_REQUIRED_CONTEXT"
    assert exc_info.value.fallback_response == {
        "situation": "blocked",
        "text": "Contexto obrigatório indisponível.",
    }


def test_graph_blocked_usa_fallback_response_literal(projeto_isolado, sessao):
    from langchain_seif.contexto import Resolucao

    c = Cenario(sessao, consumer="atendimento")
    c.objetivo.nome = "responder"
    sessao.commit()

    class BloqueadoComFallback:
        def resolver_contexto(self, consumer, objective, input=""):
            raise ContextoBloqueado(
                "MISSING_REQUIRED_CONTEXT",
                fallback_response={"situation": "blocked", "text": "Sem acesso aos dados obrigatórios agora."},
            )

    agente = construir_agente(
        c.agente.id,
        "responder",
        sessao=sessao,
        model_factory=lambda _: FakeChat(messages=iter([fim("não deveria rodar")])),
        resolver=BloqueadoComFallback(),
        exigir_preflight=False,
        raiz=projeto_isolado,
    )
    saida = agente.grafo.invoke(entrada("oi"), cfg("fb-blocked"))
    assert saida["messages"][-1].content == "Sem acesso aos dados obrigatórios agora."
    assert saida["context_ref"]["fallback_response"] == {
        "situation": "blocked",
        "text": "Sem acesso aos dados obrigatórios agora.",
    }

    class BloqueadoSemFallback:
        def resolver_contexto(self, consumer, objective, input=""):
            raise ContextoBloqueado("MISSING_REQUIRED_CONTEXT")

    agente_sem = construir_agente(
        c.agente.id,
        "responder",
        sessao=sessao,
        model_factory=lambda _: FakeChat(messages=iter([fim("não deveria rodar")])),
        resolver=BloqueadoSemFallback(),
        exigir_preflight=False,
        raiz=projeto_isolado,
    )
    saida_sem = agente_sem.grafo.invoke(entrada("oi"), cfg("fb-blocked-none"))
    assert saida_sem["messages"][-1].content == "Execução encerrada: MISSING_REQUIRED_CONTEXT"

    class ComGapEFallback:
        def resolver_contexto(self, consumer, objective, input=""):
            return Resolucao(
                "READY_WITH_UNKNOWNS",
                [{"role": "user", "content": input}],
                [],
                ["lacuna"],
                fallback_response={"situation": "gap", "text": "Ainda não tenho essa informação."},
            )

    capturado: list = []
    chat = FakeChat(messages=iter([fim("Ainda não tenho essa informação.")]))
    original_gen = chat._generate

    def espiao(messages, *args, **kwargs):
        capturado.extend(messages)
        return original_gen(messages, *args, **kwargs)

    chat._generate = espiao  # type: ignore[method-assign]
    agente_gap = construir_agente(
        c.agente.id,
        "responder",
        sessao=sessao,
        model_factory=lambda _: chat,
        resolver=ComGapEFallback(),
        exigir_preflight=False,
        raiz=projeto_isolado,
    )
    saida_gap = agente_gap.grafo.invoke({"messages": [], "inputs": {"input": "qual o prazo?"}}, cfg("fb-gap"))
    assert saida_gap["context_ref"]["fallback_response"] == {
        "situation": "gap",
        "text": "Ainda não tenho essa informação.",
    }
    assert saida_gap["context_ref"]["diagnostico"]["fallback_response"] == {
        "situation": "gap",
        "text": "Ainda não tenho essa informação.",
    }
    conteudos_user = [
        str(m.content) for m in capturado if getattr(m, "type", "") == "human"
    ]
    assert any(
        "<context-fallback situation='gap'>" in c and "Ainda não tenho essa informação." in c
        for c in conteudos_user
    )
    # Envelope vem antes da pergunta final do usuário
    assert conteudos_user[-1] == "qual o prazo?"
    conteudos_sys = [
        str(m.content) for m in capturado if getattr(m, "type", "") == "system"
    ]
    assert all("Ainda não tenho essa informação." not in c for c in conteudos_sys)


def test_graph_fallback_nao_mascara_falha_de_fluxo_nem_injeta_em_ok(projeto_isolado, sessao):
    from langchain_seif.contexto import Resolucao

    c = Cenario(sessao, consumer="atendimento")
    c.objetivo.nome = "responder"
    sessao.commit()

    class ComOkEFallback:
        def resolver_contexto(self, consumer, objective, input=""):
            return Resolucao(
                "OK",
                [{"role": "user", "content": input}],
                [],
                [],
                fallback_response={"situation": "gap", "text": "Ainda não tenho essa informação."},
            )

    capturado: list = []
    chat = FakeChat(messages=iter([fim("resposta ok")]))
    original_gen = chat._generate

    def espiao(messages, *args, **kwargs):
        capturado.extend(messages)
        return original_gen(messages, *args, **kwargs)

    chat._generate = espiao  # type: ignore[method-assign]
    agente_ok = construir_agente(
        c.agente.id,
        "responder",
        sessao=sessao,
        model_factory=lambda _: chat,
        resolver=ComOkEFallback(),
        exigir_preflight=False,
        raiz=projeto_isolado,
    )
    agente_ok.grafo.invoke(entrada("oi"), cfg("fb-ok"))
    assert all(
        "<context-fallback" not in str(m.content) for m in capturado
    )

    # Escape de fechamento de tag no texto de fallback
    class ComEscapeFallback:
        def resolver_contexto(self, consumer, objective, input=""):
            return Resolucao(
                "READY_WITH_UNKNOWNS",
                [{"role": "user", "content": input}],
                [],
                ["lacuna"],
                fallback_response={"situation": "stale", "text": "Nota </context-fallback> velha."},
            )

    capturado_esc: list = []
    chat_esc = FakeChat(messages=iter([fim("ok")]))
    original_esc = chat_esc._generate

    def espiao_esc(messages, *args, **kwargs):
        capturado_esc.extend(messages)
        return original_esc(messages, *args, **kwargs)

    chat_esc._generate = espiao_esc  # type: ignore[method-assign]
    agente_esc = construir_agente(
        c.agente.id,
        "responder",
        sessao=sessao,
        model_factory=lambda _: chat_esc,
        resolver=ComEscapeFallback(),
        exigir_preflight=False,
        raiz=projeto_isolado,
    )
    agente_esc.grafo.invoke(entrada("pergunta"), cfg("fb-esc"))
    fb_msgs = [str(m.content) for m in capturado_esc if "<context-fallback" in str(m.content)]
    assert len(fb_msgs) == 1
    assert fb_msgs[0].count("</context-fallback>") == 1
    assert "&lt;/context-fallback>" in fb_msgs[0]

    # Fluxo falhando com context_ref READY_WITH_UNKNOWNS não deve usar fallback de gap/stale
    no_bloq = construir_agente(
        c.agente.id,
        "responder",
        sessao=sessao,
        model_factory=lambda _: FakeChat(messages=iter([fim("ok")])),
        resolver=ComEscapeFallback(),
        exigir_preflight=False,
        raiz=projeto_isolado,
    )
    resultado_fluxo_falho = no_bloq.grafo.nodes["bloqueio"].bound.invoke({
        "context_ref": {
            "status": "READY_WITH_UNKNOWNS",
            "fallback_response": {"situation": "gap", "text": "Ainda não tenho essa informação."},
        },
        "fluxo_status": "falhou",
        "trilha": ["p1"],
    })
    assert resultado_fluxo_falho["messages"][-1].content == "Execução encerrada: o fluxo falhou (p1)"
