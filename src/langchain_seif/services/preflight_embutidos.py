"""Verificadores embutidos do preflight (definidos na S5, executados na S6).

Cada verificador é somente leitura e devolve achados estruturados no vocabulário
do preflight (``BLOCKED`` / ``READY_WITH_UNKNOWNS``) sem executar efeitos.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from langchain_seif.models import AgenteClasse, Comando, Invariante
from langchain_seif.policy import (
    EfeitoMaximo,
    EscritaExigeAprovacao,
    ExigirAprovacao,
    FerramentasProibidas,
    Observabilidade,
    SomenteLiberadas,
    validar_regras_invariante,
)
from langchain_seif.skills.fontes import FonteDeSkills
from langchain_seif.skills.modelos import SelecaoSkill
from langchain_seif.skills.preflight import skill_valida

_STATUS_INATIVOS = frozenset({"REVOKED", "INACTIVE", "DEPRECATED"})


def verificar_skills(
    referencias: dict[str, SelecaoSkill], fonte: FonteDeSkills
) -> list[dict[str, Any]]:
    """Valida as referências fixas/rotuladas do release sem executar conteúdo."""
    achados = []
    for nome, selecao in referencias.items():
        resultado = skill_valida(nome, selecao, fonte)
        if not resultado["ok"]:
            achados.append({
                "status": "BLOCKED",
                "codigo": "SKILL_INVALIDA",
                "skill": nome,
                "mensagem": resultado["erro"],
            })
    return achados


def verificar_tools_liberadas(comandos: list[Comando]) -> list[dict[str, Any]]:
    """Garante que toda tool efetiva e seu servidor (se MCP) estejam liberados."""
    bloqueios: list[dict[str, Any]] = []
    for cmd in comandos:
        nome = cmd.nome_tool or cmd.nome
        if cmd.liberacao != "liberado":
            bloqueios.append(
                {
                    "status": "BLOCKED",
                    "codigo": "TOOL_NAO_LIBERADA",
                    "tool": nome,
                    "mensagem": f"Tool '{nome}' está em '{cmd.liberacao}'.",
                }
            )
            continue
        if cmd.executor == "mcp" or (cmd.executor == "cli" and cmd.fonte is not None):
            fn = cmd.fonte
            if fn is None or fn.estado != "liberado":
                estado_fn = fn.estado if fn is not None else "ausente"
                bloqueios.append(
                    {
                        "status": "BLOCKED",
                        "codigo": "TOOL_NAO_LIBERADA",
                        "tool": nome,
                        "mensagem": (
                            f"Fonte da tool '{nome}' não está liberada ({estado_fn})."
                        ),
                    }
                )
    return bloqueios


def verificar_efeito_classificado(comandos: list[Comando]) -> list[dict[str, Any]]:
    """Garante que nenhuma tool efetiva tenha ``efeito_classificado=False``."""
    bloqueios: list[dict[str, Any]] = []
    for cmd in comandos:
        if not cmd.efeito_classificado:
            nome = cmd.nome_tool or cmd.nome
            bloqueios.append(
                {
                    "status": "BLOCKED",
                    "codigo": "EFEITO_NAO_CLASSIFICADO",
                    "tool": nome,
                    "mensagem": f"Tool '{nome}' ainda não teve seu efeito classificado.",
                }
            )
    return bloqueios


def verificar_invariantes(
    comandos: list[Comando], invariantes: list[Invariante]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Avalia regras tipadas das invariantes ativas sobre as tools efetivas.

    Retorna ``(bloqueios, incognitas)``. Invariantes sem ``regras`` vão para
    ``incognitas`` como documentadas e não executáveis.
    """
    bloqueios: list[dict[str, Any]] = []
    incognitas: list[dict[str, Any]] = []

    for inv in invariantes:
        if inv.status in _STATUS_INATIVOS:
            continue
        if not inv.regras:
            incognitas.append(
                {
                    "status": "READY_WITH_UNKNOWNS",
                    "codigo": "INVARIANTE_NAO_EXECUTAVEL",
                    "invariante": inv.codigo,
                    "mensagem": f"Invariante '{inv.codigo}' não possui regras executáveis.",
                }
            )
            continue

        # Revalida regras tipadas usando os mesmos modelos Pydantic
        regras_json = validar_regras_invariante(inv.regras)
        for raw in regras_json:
            tipo = raw["tipo"]
            if tipo == "efeito_maximo":
                regra = EfeitoMaximo.model_validate(raw)
                if regra.efeito == "read":
                    for cmd in comandos:
                        if cmd.efeito == "write":
                            bloqueios.append(
                                {
                                    "status": "BLOCKED",
                                    "codigo": "INVARIANTE_VIOLADA",
                                    "invariante": inv.codigo,
                                    "tool": cmd.nome_tool or cmd.nome,
                                    "mensagem": (
                                        f"{inv.codigo}: tool '{cmd.nome_tool or cmd.nome}' "
                                        "tem efeito 'write' (máximo permitido: 'read')."
                                    ),
                                }
                            )
            elif tipo == "ferramentas_proibidas":
                regra_fp = FerramentasProibidas.model_validate(raw)
                proibidas = set(regra_fp.nomes_tool)
                for cmd in comandos:
                    if cmd.nome_tool in proibidas or cmd.nome in proibidas:
                        bloqueios.append(
                            {
                                "status": "BLOCKED",
                                "codigo": "INVARIANTE_VIOLADA",
                                "invariante": inv.codigo,
                                "tool": cmd.nome_tool or cmd.nome,
                                "mensagem": (
                                    f"{inv.codigo}: tool '{cmd.nome_tool or cmd.nome}' proibida."
                                ),
                            }
                        )
            elif tipo == "exigir_aprovacao":
                regra_ea = ExigirAprovacao.model_validate(raw)
                alvos = set(regra_ea.nomes_tool)
                for cmd in comandos:
                    if (cmd.nome_tool in alvos or cmd.nome in alvos) and (
                        cmd.aprovacao != "humana"
                    ):
                        bloqueios.append(
                            {
                                "status": "BLOCKED",
                                "codigo": "INVARIANTE_VIOLADA",
                                "invariante": inv.codigo,
                                "tool": cmd.nome_tool or cmd.nome,
                                "mensagem": (
                                    f"{inv.codigo}: tool '{cmd.nome_tool or cmd.nome}' "
                                    "exige aprovacao='humana'."
                                ),
                            }
                        )
            elif tipo == "escrita_exige_aprovacao":
                EscritaExigeAprovacao.model_validate(raw)
                for cmd in comandos:
                    if cmd.efeito == "write" and cmd.aprovacao != "humana":
                        bloqueios.append(
                            {
                                "status": "BLOCKED",
                                "codigo": "INVARIANTE_VIOLADA",
                                "invariante": inv.codigo,
                                "tool": cmd.nome_tool or cmd.nome,
                                "mensagem": (
                                    f"{inv.codigo}: tool write '{cmd.nome_tool or cmd.nome}' "
                                    "está com aprovacao='nenhuma'."
                                ),
                            }
                        )
            elif tipo == "somente_liberadas":
                SomenteLiberadas.model_validate(raw)
                bloqueios.extend(verificar_tools_liberadas(comandos))

    return bloqueios, incognitas


def verificar_observabilidade(
    agente: AgenteClasse, env: Mapping[str, str] | None = None
) -> list[dict[str, Any]]:
    """Verifica apenas a presença de variáveis de observabilidade e alerta sobre LangSmith."""
    ambiente = os.environ if env is None else env
    obs = Observabilidade.model_validate(agente.observabilidade or {})
    avisos: list[dict[str, Any]] = []

    if obs.provedor == "langfuse":
        for var in obs.chaves_env:
            if not ambiente.get(var):
                avisos.append(
                    {
                        "status": "READY_WITH_UNKNOWNS",
                        "codigo": "OBSERVABILIDADE_VAR_AUSENTE",
                        "variavel": var,
                        "mensagem": (
                            f"Variável '{var}' ausente no ambiente; Langfuse ficará desligado."
                        ),
                    }
                )

    langsmith = str(ambiente.get("LANGSMITH_TRACING", "")).strip().lower()
    if langsmith in ("1", "true", "yes", "on"):
        avisos.append(
            {
                "status": "READY_WITH_UNKNOWNS",
                "codigo": "LANGSMITH_TRACING_ATIVO",
                "variavel": "LANGSMITH_TRACING",
                "mensagem": (
                    "LANGSMITH_TRACING está ativo no ambiente; LangChain pode enviar traces a um serviço pago."
                ),
            }
        )

    return avisos
