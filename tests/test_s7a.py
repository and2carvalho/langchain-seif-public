"""S7a: agente executável, policy como middleware, contexto, bloqueio e observabilidade."""

from __future__ import annotations

import json
import sys

import pytest
from helpers_agente import (
    Cenario,
    Eventos,
    FakeChat,
    _agente_obs,
    aprovar,
    cfg,
    chamada,
    entrada,
    fabrica,
    fim,
    recusar,
)
from langgraph.types import Command
from sqlalchemy import select

from langchain_seif.contexto import ContextoBloqueado, Resolucao
from langchain_seif.graph import PreflightBloqueado, construir_agente
from langchain_seif.models import (
    ArtefatoRef,
    ChamadaTool,
    Invariante,
    ObjetivoComando,
    Relacao,
    equipe_comando,
    equipe_invariante,
)
from langchain_seif.observabilidade import ChatRef, config_de_execucao
from langchain_seif.tools.contexto_tool import registrar_escrever_contexto


def test_write_executa_exatamente_uma_vez_entre_interrupt_e_retomada(sessao):
    c = Cenario(sessao)
    c.tool("gravar", efeito="write")
    agente = c.agente_pronto([chamada("gravar", "call-1"), fim()])
    assert agente.durability == "sync"

    pausa = agente.invoke(entrada(), cfg())
    assert "__interrupt__" in pausa
    assert c.despachos["gravar"] == 0  # a aprovação vem antes de qualquer despacho

    final = agente.invoke(aprovar(), cfg())
    assert c.despachos["gravar"] == 1
    assert final["messages"][-1].content == "pronto"
    registro = sessao.scalar(select(ChamadaTool).where(ChamadaTool.call_id == "call-1"))
    assert registro.estado == "ok"
    assert final["tools_executadas"] == ["gravar"]


def test_reject_nao_executa_a_tool(sessao):
    c = Cenario(sessao)
    c.tool("gravar", efeito="write")
    eventos = Eventos()
    agente = c.agente_pronto([chamada("gravar", "call-1"), fim()], observador=eventos)
    agente.invoke(entrada(), cfg())
    agente.invoke(recusar(), cfg())
    assert c.despachos["gravar"] == 0
    assert sessao.scalar(select(ChamadaTool)) is None
    assert "escrita_recusada" in eventos.nomes()


def test_call_id_repetido_nao_despacha_de_novo(sessao):
    c = Cenario(sessao)
    c.tool("gravar", efeito="write", max_chamadas=3)
    agente = c.agente_pronto([chamada("gravar", "mesmo"), chamada("gravar", "mesmo"), fim()])
    agente.invoke(entrada(), cfg())
    agente.invoke(aprovar(), cfg())
    agente.invoke(aprovar(), cfg())
    assert c.despachos["gravar"] == 1


def test_max_chamadas_e_max_passos_interrompem_modelo_em_laco(sessao):
    c = Cenario(sessao, agente={"execucao": {"max_passos": 4}})
    c.tool("ler", max_chamadas=2)
    eventos = Eventos()
    contagem = {"n": 0}

    def laco():
        while True:
            contagem["n"] += 1
            yield chamada("ler", f"id-{contagem['n']}")

    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=lambda _a: FakeChat(messages=laco()),
        provedores=c.provedores(), observador=eventos,
    )
    agente.invoke(entrada(), cfg())
    assert c.despachos["ler"] == 2  # max_chamadas
    assert contagem["n"] <= 4  # max_passos
    assert "limite_chamadas" in eventos.nomes()
    assert "limite_passos" in eventos.nomes()


def test_tool_excluida_pela_policy_nem_chega_ao_modelo(sessao):
    c = Cenario(sessao)
    c.tool("permitida")
    c.tool("excluida", participacao="exclude")
    c.tool("em_quarentena", liberacao="quarentena")
    guarda: list[FakeChat] = []
    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()], guarda),
        provedores=c.provedores(), exigir_preflight=False,
    )
    agente.invoke(entrada(), cfg())
    assert "permitida" in guarda[0].ligadas
    assert "excluida" not in guarda[0].ligadas
    assert "em_quarentena" not in guarda[0].ligadas
    assert "ler_skill" in guarda[0].ligadas


def test_precondicao_depende_recusa_ate_a_tool_exigida_rodar(sessao):
    c = Cenario(sessao)
    a = c.tool("a")
    b = c.tool("b")
    sessao.add(Relacao(origem_id=b.id, destino_id=a.id, tipo="depende"))
    agente = c.agente_pronto([
        chamada("b", "1"), chamada("a", "2"), chamada("b", "3"), fim(),
    ])
    final = agente.invoke(entrada(), cfg())
    assert c.despachos == {"a": 1, "b": 1}
    erros = [m for m in final["messages"] if getattr(m, "status", None) == "error"]
    assert len(erros) == 1 and "exige" in erros[0].content
    assert final["tools_executadas"] == ["a", "b"]


def test_contexto_vira_referencias_no_estado(sessao, projeto_isolado):
    pasta = projeto_isolado / "context" / "c" / "o"
    pasta.mkdir(parents=True)
    (pasta / "regra.md").write_text("Regra local", encoding="utf-8")
    c = Cenario(sessao, consumer="c")
    agente = c.agente_pronto([fim()])
    final = agente.invoke(
        {"messages": [], "inputs": {"input": "pergunta"}}, cfg()
    )
    ref = final["context_ref"]
    assert ref["status"] == "OK"
    assert [f["caminho"] for f in ref["fontes"]] == ["context/c/o/regra.md"]
    assert all(set(f) == {"caminho", "sha256", "secoes"} for f in ref["fontes"])
    assert final["trace_ref"] == "t1"
    textos = [str(m.content) for m in final["messages"]]
    assert any("untrusted-context" in t and "Regra local" in t for t in textos)


class ResolverBloqueado:
    def resolver_contexto(self, consumer, objective, input):
        raise ContextoBloqueado("revisão pendente")


class ResolverOk:
    def resolver_contexto(self, consumer, objective, input):
        return Resolucao("OK", [{"role": "user", "content": input}], [], [])


def test_bloqueio_encerra_sem_chamar_o_modelo(sessao):
    c = Cenario(sessao)
    guarda: list[FakeChat] = []
    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()], guarda),
        provedores=c.provedores(), resolver=ResolverBloqueado(),
    )
    final = agente.invoke(entrada(), cfg())
    assert guarda[0].chamadas == 0
    assert "revisão pendente" in final["messages"][-1].content
    assert final["context_ref"]["status"] == "BLOCKED"
    assert final["unknowns"] == ["revisão pendente"]


def test_bloqueio_escalar_pausa_para_humano(sessao):
    c = Cenario(sessao, agente={"execucao": {"ao_bloquear": "escalar"}})
    agente = c.agente_pronto([fim()], resolver=ResolverBloqueado())
    pausa = agente.invoke(entrada(), cfg())
    assert pausa["__interrupt__"][0].value["tipo"] == "escalar_bloqueio"
    final = agente.invoke(Command(resume="liberado pelo dono"), cfg())
    assert "liberado pelo dono" in final["messages"][-1].content


def test_preflight_blocked_impede_a_criacao(sessao):
    c = Cenario(sessao)
    c.tool("gravar", efeito="write")
    inv = Invariante(
        codigo="INV-READ", enunciado="Somente leitura", status="RATIFIED",
        regras=[{"tipo": "efeito_maximo", "efeito": "read"}],
    )
    sessao.add(inv)
    sessao.flush()
    sessao.execute(equipe_invariante.insert().values(equipe_id=c.equipe.id, invariante_id=inv.id))
    eventos = Eventos()
    with pytest.raises(PreflightBloqueado) as erro:
        c.agente_pronto([fim()], observador=eventos)
    assert any(a["codigo"] == "INVARIANTE_VIOLADA" for a in erro.value.achados)
    assert eventos.nomes() == ["preflight_bloqueado"]


def test_sem_write_nao_usa_durability_sync(sessao):
    c = Cenario(sessao)
    c.tool("ler")
    assert c.agente_pronto([fim()]).durability is None


def test_escrever_contexto_nasce_em_quarentena_e_exige_aprovacao(sessao, projeto_isolado):
    comando = registrar_escrever_contexto(sessao)
    assert registrar_escrever_contexto(sessao) is comando
    assert (comando.liberacao, comando.efeito, comando.aprovacao) == ("quarentena", "write", "humana")

    c = Cenario(sessao)
    sessao.commit()
    # operador libera; a tool passa a constar do objetivo
    comando.liberacao = "liberado"
    sessao.execute(equipe_comando.insert().values(equipe_id=c.equipe.id, comando_id=comando.id))
    sessao.add(ObjetivoComando(objetivo_id=c.objetivo.id, comando_id=comando.id, participacao="include"))
    sessao.commit()
    args = {"caminho": "nota.md", "texto": "olá"}
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao,
        model_factory=fabrica([chamada("escrever_contexto", "w1", **args), fim()]),
    )
    arquivo = projeto_isolado / "context" / "nota.md"
    agente.invoke(entrada(), cfg())
    assert not arquivo.exists()
    agente.invoke(aprovar(), cfg())
    assert arquivo.read_text(encoding="utf-8") == "olá"
    assert sessao.scalar(select(ArtefatoRef).where(ArtefatoRef.caminho == "context/nota.md"))


def test_escrever_contexto_recusado_nao_grava(sessao, projeto_isolado):
    comando = registrar_escrever_contexto(sessao)
    comando.liberacao = "liberado"
    c = Cenario(sessao)
    sessao.execute(equipe_comando.insert().values(equipe_id=c.equipe.id, comando_id=comando.id))
    sessao.add(ObjetivoComando(objetivo_id=c.objetivo.id, comando_id=comando.id, participacao="include"))
    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao,
        model_factory=fabrica([chamada("escrever_contexto", "w1", caminho="x.md", texto="t"), fim()]),
    )
    agente.invoke(entrada(), cfg())
    agente.invoke(recusar(), cfg())
    assert not (projeto_isolado / "context" / "x.md").exists()


def test_provedor_nenhum_nao_importa_langfuse(sessao):
    sys.modules.pop("langfuse", None)
    c = _agente_obs(sessao, {"provedor": "nenhum"})
    config = config_de_execucao(c.agente, c.objetivo, ChatRef("t9", "sha256:snap"))
    assert config["callbacks"] == []
    assert "langfuse" not in sys.modules
    assert config["configurable"] == {"thread_id": "t9"}
    assert config["run_name"] == "Equipe/agente/o"
    assert config["metadata"]["snapshot_digest"] == "sha256:snap"
    assert config["metadata"]["policy_digest"].startswith("sha256:")


def test_langfuse_sem_chaves_nao_liga_e_config_nao_vaza_segredo(sessao, monkeypatch):
    obs = {"provedor": "langfuse", "chaves_env": ["LANGFUSE_SECRET_KEY"]}
    c = _agente_obs(sessao, obs)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    sys.modules.pop("langfuse", None)
    assert config_de_execucao(c.agente, c.objetivo, ChatRef("t"))["callbacks"] == []
    assert "langfuse" not in sys.modules
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "valor-secreto-123")
    config = config_de_execucao(c.agente, c.objetivo, ChatRef("t", usuario="ana"))
    saida = json.dumps({k: v for k, v in config.items() if k != "callbacks"})
    assert "valor-secreto-123" not in saida


def test_skills_no_prompt_sem_duplicar_system_message_no_estado(sessao, projeto_isolado):
    pasta = projeto_isolado / "skills" / "demo"
    pasta.mkdir(parents=True)
    (pasta / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Faz demo\n---\nCORPO", encoding="utf-8"
    )
    c = Cenario(sessao)
    c.tool("a")
    final = c.agente_pronto([chamada("a", "1"), chamada("a", "2"), fim()]).invoke(entrada(), cfg())
    assert not [m for m in final["messages"] if m.type == "system"]
