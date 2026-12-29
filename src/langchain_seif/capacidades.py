"""Capacidades de ambiente, união discriminada de verificações e seed padrão (S5)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.orm import Session

from langchain_seif.models import AgenteClasse, Capacidade
from langchain_seif.policy import Adaptadores


class _V(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class VerificacaoCliVerbo(_V):
    tipo: Literal["cli_verbo"] = "cli_verbo"
    verbo: str = Field(min_length=1)


class VerificacaoMcpTool(_V):
    tipo: Literal["mcp_tool"] = "mcp_tool"
    servidor: str = Field(min_length=1)
    nome_tool: str = Field(min_length=1)


class VerificacaoDaemonCapability(_V):
    tipo: Literal["daemon_capability"] = "daemon_capability"
    nome: str = Field(min_length=1)
    estado: Literal["enabled"] = "enabled"


class VerificacaoCtxProjeto(_V):
    tipo: Literal["ctx_projeto"] = "ctx_projeto"
    caminho: str = "context"
    consumer: str | None = None
    objective: str | None = None


class VerificacaoBinario(_V):
    tipo: Literal["binario"] = "binario"
    nome: str = Field(min_length=1)
    versao_min: str | None = None


class VerificacaoEnv(_V):
    tipo: Literal["env"] = "env"
    nome: str = Field(min_length=1)


class VerificacaoEngine(_V):
    tipo: Literal["engine"] = "engine"


Verificacao = Annotated[
    VerificacaoCliVerbo
    | VerificacaoMcpTool
    | VerificacaoDaemonCapability
    | VerificacaoCtxProjeto
    | VerificacaoBinario
    | VerificacaoEnv
    | VerificacaoEngine,
    Field(discriminator="tipo"),
]

_VERIFICACAO_ADAPTER: TypeAdapter[Verificacao] = TypeAdapter(Verificacao)


def validar_verificacao(dados: dict[str, Any]) -> Verificacao:
    """Valida e devolve a verificação tipada pela união discriminada."""
    return _VERIFICACAO_ADAPTER.validate_python(dados)


def capacidade_exigida_pelo_adaptador(
    capacidade: Capacidade, adaptadores: Adaptadores
) -> bool:
    """Retorna True se a capacidade se aplica aos adaptadores ativos da equipe.

    Regra: ``ctx_projeto`` e ``binario node >= 24`` só são
    exigidos quando o adaptador de contexto é ``seif-ctx``. Com ``pasta`` ou
    ``desligado``, não são verificadas.
    """
    verif = validar_verificacao(capacidade.verificacao)
    if isinstance(verif, VerificacaoCtxProjeto):
        return adaptadores.contexto == "seif-ctx"
    if isinstance(verif, VerificacaoBinario):
        if verif.nome == "node":
            return adaptadores.contexto == "seif-ctx"
        if verif.nome == "seif":
            return (
                adaptadores.contexto == "seif-ctx"
                or adaptadores.auditoria == "seif-journal"
                or adaptadores.transporte == "seif-room"
            )
    if isinstance(verif, VerificacaoDaemonCapability):
        return (
            adaptadores.contexto == "seif-ctx"
            or adaptadores.auditoria == "seif-journal"
            or adaptadores.transporte == "seif-room"
        )
    return True


def capacidades_efetivas(
    agente: AgenteClasse, adaptadores: Adaptadores | dict[str, Any] | None = None
) -> list[tuple[Capacidade, bool]]:
    """Lista ``(capacidade, obrigatorio)`` aplicáveis ao agente segundo os adaptadores."""
    if adaptadores is None:
        raw = getattr(agente.equipe, "adaptadores", None) if agente.equipe else None
        adp = Adaptadores.model_validate(raw or {})
    elif isinstance(adaptadores, Adaptadores):
        adp = adaptadores
    else:
        adp = Adaptadores.model_validate(adaptadores)

    resultado: list[tuple[Capacidade, bool]] = []
    for assoc in agente.capacidades:
        if capacidade_exigida_pelo_adaptador(assoc.capacidade, adp):
            resultado.append((assoc.capacidade, assoc.obrigatorio))
    return resultado


CAPACIDADES_PADRAO: tuple[dict[str, Any], ...] = (
    {
        "nome": "ctx_projeto",
        "tipo": "ctx_projeto",
        "verificacao": {"tipo": "ctx_projeto", "caminho": "context"},
        "descricao": "Projeto SEIF ctx válido (exigido apenas com adaptador seif-ctx).",
    },
    {
        "nome": "binario_node_24",
        "tipo": "binario",
        "verificacao": {"tipo": "binario", "nome": "node", "versao_min": "24"},
        "descricao": "Binário Node.js >= 24 acessível (exigido apenas com adaptador seif-ctx).",
    },
    {
        "nome": "relay_watch",
        "tipo": "daemon_capability",
        "verificacao": {"tipo": "daemon_capability", "nome": "relay-watch"},
        "descricao": (
            "Capacidade opcional do daemon (relay-watch) para handoff externo por "
            "seif relay brief/claim/poll; associe com obrigatorio=False."
        ),
    },
)


def garantir_capacidades_padrao(sessao: Session) -> list[Capacidade]:
    """Cria/garante de forma idempotente as capacidades padrão do seed."""
    criadas_ou_existentes: list[Capacidade] = []
    for item in CAPACIDADES_PADRAO:
        validar_verificacao(item["verificacao"])
        cap = sessao.query(Capacidade).filter_by(nome=item["nome"]).first()
        if cap is None:
            cap = Capacidade(**item)
            sessao.add(cap)
            sessao.flush()
        criadas_ou_existentes.append(cap)
    return criadas_ou_existentes
