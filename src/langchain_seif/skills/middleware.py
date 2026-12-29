"""Middleware LangChain que injeta somente metadados das skills no prompt."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import SystemMessage

from langchain_seif.skills.fontes import FonteDeSkills


class SkillsPromptMiddleware(AgentMiddleware):
    """Anexa nome e descrição ao prompt de sistema; os corpos ficam para ``ler_skill``.

    O bloco entra só na requisição ao modelo (``wrap_model_call``). Gravá-lo no estado
    repetiria uma ``SystemMessage`` a cada passo, no meio da conversa.
    """

    def __init__(self, fonte: FonteDeSkills):
        super().__init__()
        self.fonte = fonte

    def _bloco(self) -> str | None:
        itens = self.fonte.listar()
        if not itens:
            return None
        return "Skills disponíveis (use ler_skill para carregar instruções):\n" + "\n".join(
            f"- {item.nome}: {item.descricao}" for item in itens
        )

    def _com_bloco(self, request: Any) -> Any:
        bloco = self._bloco()
        if bloco is None:
            return request
        atual = request.system_message
        texto = f"{atual.content}\n\n{bloco}" if atual is not None and atual.content else bloco
        return request.override(system_message=SystemMessage(content=texto))

    def wrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return handler(self._com_bloco(request))

    async def awrap_model_call(
        self, request: Any, handler: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        return await handler(self._com_bloco(request))


class AncoragemPromptMiddleware(AgentMiddleware):
    """Acrescenta ao prompt o que o fluxo de ancoragem deixou no estado.

    Corpo das skills que um passo ativou (``skills_ativas``) e avisos do fluxo
    (``avisos_fluxo``), como um passo recusado pelo operador.
    """

    def __init__(self, fonte: FonteDeSkills | None, *, limite: int = 20_000):
        super().__init__()
        self.fonte = fonte
        self.limite = limite

    def _acrescimo(self, state: dict[str, Any]) -> str:
        blocos = []
        for nome in state.get("skills_ativas") or []:
            try:
                corpo = self.fonte.ler(nome, "SKILL.md")[: self.limite] if self.fonte else ""
            except (OSError, ValueError):
                continue
            if corpo:
                blocos.append(f"<skill-ativa name={nome!r}>\n{corpo}\n</skill-ativa>")
        avisos = state.get("avisos_fluxo") or []
        if avisos:
            blocos.append("Avisos do fluxo de ancoragem:\n" + "\n".join(f"- {a}" for a in avisos))
        return "\n".join(blocos)

    def _com_estado(self, request: Any) -> Any:
        extra = self._acrescimo(getattr(request, "state", None) or {})
        if not extra:
            return request
        atual = request.system_message
        base = f"{atual.content}\n\n" if atual is not None and atual.content else ""
        return request.override(system_message=SystemMessage(content=base + extra))

    def wrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return handler(self._com_estado(request))

    async def awrap_model_call(
        self, request: Any, handler: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        return await handler(self._com_estado(request))
