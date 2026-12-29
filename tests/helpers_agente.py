"""Apoio dos testes de agente: modelo falso, cenário de banco e helpers de execução."""

from __future__ import annotations

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from pydantic import Field

from langchain_seif.graph import construir_agente
from langchain_seif.models import (
    AgenteClasse,
    Categoria,
    Comando,
    Equipe,
    Objetivo,
    ObjetivoComando,
    equipe_comando,
)
from langchain_seif.tools.python_provider import PythonToolProvider


class FakeChat(GenericFakeChatModel):
    ligadas: list[str] = Field(default_factory=list)
    chamadas: int = 0
    vistas: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.ligadas = [getattr(t, "name", None) or t["name"] for t in tools]
        return self

    def _generate(self, *args, **kwargs):
        self.chamadas += 1
        self.vistas = list(args[0]) if args else []
        return super()._generate(*args, **kwargs)


def chamada(nome: str, call_id: str, **args) -> AIMessage:
    if not args:
        args = {"input": "x"}
    return AIMessage(content="", tool_calls=[{"name": nome, "args": args, "id": call_id}])


def fim(texto: str = "pronto") -> AIMessage:
    return AIMessage(content=texto)


def fabrica(mensagens, guarda: list | None = None):
    def criar(_agente):
        modelo = FakeChat(messages=iter(mensagens))
        if guarda is not None:
            guarda.append(modelo)
        return modelo

    return criar


class Eventos:
    def __init__(self):
        self.itens: list[tuple[str, dict]] = []

    def evento(self, nome, **dados):
        self.itens.append((nome, dados))

    def nomes(self):
        return [n for n, _ in self.itens]


class Cenario:
    """Equipe com um agente, um objetivo e tools Python que contam despachos."""

    def __init__(self, sessao, *, consumer=None, **politica):
        self.sessao = sessao
        self.despachos: dict[str, int] = {}
        self.ordem: list[str] = []
        self.categoria = Categoria(nome="S7a", super_grupo="cli")
        self.equipe = Equipe(nome="Equipe")
        sessao.add_all([self.categoria, self.equipe])
        sessao.flush()
        self.agente = AgenteClasse(
            equipe_id=self.equipe.id, nome="agente", modelo="fake",
            consumer_id=consumer, policy=politica.get("agente", {}),
        )
        sessao.add(self.agente)
        sessao.flush()
        self.objetivo = Objetivo(agente_id=self.agente.id, nome="o")
        sessao.add(self.objetivo)
        sessao.flush()
        self.comandos: dict[str, Comando] = {}

    def tool(
        self, nome, *, efeito="read", participacao="include", liberacao="liberado",
        no_objetivo=True, **campos,
    ):
        comando = Comando(
            nome=nome, nome_tool=nome, executor="python", categoria_id=self.categoria.id,
            liberacao=liberacao, efeito_classificado=True, efeito=efeito, **campos,
        )
        self.sessao.add(comando)
        self.sessao.flush()
        self.sessao.execute(equipe_comando.insert().values(equipe_id=self.equipe.id, comando_id=comando.id))
        if no_objetivo:
            self.sessao.add(ObjetivoComando(
                objetivo_id=self.objetivo.id, comando_id=comando.id, participacao=participacao
            ))
        self.sessao.flush()
        self.comandos[nome] = comando
        self.despachos[nome] = 0
        return comando

    def outro_agente(self, nome: str, consumer: str) -> AgenteClasse:
        """Segundo agente da equipe, com o mesmo objetivo ``o`` (sem tools)."""
        agente = AgenteClasse(
            equipe_id=self.equipe.id, nome=nome, modelo="fake", consumer_id=consumer, policy={},
        )
        self.sessao.add(agente)
        self.sessao.flush()
        self.sessao.add(Objetivo(agente_id=agente.id, nome="o"))
        self.sessao.flush()
        return agente

    def provedores(self):
        def fazer(nome):
            def funcao(input, flags=""):
                self.despachos[nome] += 1
                self.ordem.append(nome)
                return f"{nome}-ok"

            return funcao

        return {"python": PythonToolProvider({n: fazer(n) for n in self.comandos})}

    def agente_pronto(self, mensagens, **kw):
        self.sessao.commit()
        return construir_agente(
            self.agente.id, "o", sessao=self.sessao, model_factory=fabrica(mensagens),
            provedores=self.provedores(), **kw,
        )


def cfg(thread="t1"):
    return {"configurable": {"thread_id": thread}}


def entrada(texto="oi"):
    return {"messages": [HumanMessage(texto)], "inputs": {}}


def aprovar():
    return Command(resume={"decisions": [{"type": "approve"}]})


def recusar():
    return Command(resume={"decisions": [{"type": "reject", "message": "não"}]})


def _agente_obs(sessao, obs):
    c = Cenario(sessao)
    c.agente.observabilidade = obs
    sessao.commit()
    return c
