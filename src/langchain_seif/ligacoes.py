"""Capacidades abstratas de fluxo e a ligação delas a tools (S7b).

O fluxo cita só a capacidade. Quem decide qual tool a cumpre é a ligação do projeto
(``ligacao_capacidade``); trocar a ligação não edita o fluxo. A única ligação padrão é a
sondagem de arquivos de ``detectar_workspace``, que dispensa o CLI.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.models import Comando, LigacaoCapacidade


@dataclass(frozen=True)
class CapacidadeDef:
    nome: str
    efeito: Literal["read", "write"]
    descricao: str


CAPACIDADES: dict[str, CapacidadeDef] = {c.nome: c for c in (
    CapacidadeDef("detectar_workspace", "read", "Descobre se o workspace é store, lite ou inexistente."),
    CapacidadeDef("ler_regras_de_governanca", "read", "Lê as regras de governança do workspace."),
    CapacidadeDef("verificar_saude", "read", "Verifica a saúde do workspace."),
    CapacidadeDef("listar_pendencias", "read", "Lista pendências registradas."),
    CapacidadeDef("garantir_estrutura", "write", "Cria o que falta da estrutura de notas, sem sobrescrever."),
    CapacidadeDef("registrar_decisao", "write", "Registra uma decisão."),
    CapacidadeDef("propor_init", "write", "Propõe e, com aprovação, inicializa um workspace."),
    # Memória do SEIF (I4): a busca reforça a relevância (escreve) e a escrita
    # é uma proposta que o dono aprova depois; nenhuma das duas é um BaseStore.
    CapacidadeDef("buscar_memoria", "write", "Busca memórias por relevância (reforça as que achar)."),
    CapacidadeDef(
        "propor_memoria", "write", "Propõe uma memória; fica pendente até o dono aprovar.",
    ),
)}


class LigacaoInvalida(ValueError):
    pass


def sondar_workspace(workspace: Path) -> str:
    """Ligação padrão de ``detectar_workspace``: sobe os diretórios como o CLI faz.

    ``workspace.seif.json`` ou ``.seif/`` indicam ``store``; ``.seif-lite/`` indica
    ``lite``; nada disso indica ``nenhum``. É heurística.
    """
    atual = Path(workspace).resolve()
    for pasta in (atual, *atual.parents):
        if (pasta / "workspace.seif.json").is_file() or (pasta / ".seif").is_dir():
            return "store"
        if (pasta / ".seif-lite").is_dir():
            return "lite"
    return "nenhum"


# ``seif workspace kind`` (none|lite|full|member) no vocabulário da sonda.
TIPOS_DO_CLI = {"none": "nenhum", "lite": "lite", "full": "store", "member": "membro"}


def detectar_workspace(workspace: Path) -> str:
    """``detectar_workspace``: ``seif workspace kind --json`` se ligado; senão, ou se falhar, a sonda."""
    from langchain_seif.config import get_settings

    if get_settings().DETECTAR_WORKSPACE_CLI:
        from langchain_seif.seif_cli import SeifIndisponivel, executar_seif

        try:
            resposta = executar_seif(["workspace", "kind"], ["--path", str(Path(workspace).resolve())])
        except (SeifIndisponivel, PermissionError, ValueError):
            resposta = None
        tipo = TIPOS_DO_CLI.get(str(resposta.get("kind"))) if isinstance(resposta, dict) else None
        if tipo is not None:
            return tipo
    return sondar_workspace(workspace)


PADROES: dict[str, Callable[[Path], str]] = {"detectar_workspace": detectar_workspace}

# Tools do catálogo do SEIF que cumprem cada capacidade de memória (o operador liga).
SUGESTOES_SEIF: dict[str, tuple[str, ...]] = {
    "buscar_memoria": ("seif memory query", "memory_query"),
    "propor_memoria": ("seif memory propose",),
}


def comando_ligado(sessao: Session, capacidade: str) -> Comando | None:
    ligacao = sessao.scalar(
        select(LigacaoCapacidade).where(LigacaoCapacidade.capacidade == capacidade)
    )
    return ligacao.comando if ligacao else None


def esquema_de_entrada(comando: Comando) -> tuple[set[str], set[str]]:
    """(propriedades aceitas, obrigatórias) pelas tools do comando."""
    if comando.input_schema:
        esquema = comando.input_schema
        return set(esquema.get("properties", {})), set(esquema.get("required", []))
    return {"input", "flags"}, set()  # ``input`` ausente vira "" na execução


def conferir_contrato(
    capacidade: str, comando: Comando, entrada: dict[str, Any] | None = None
) -> list[str]:
    """Problemas de contrato entre a capacidade, a tool ligada e a entrada do passo."""
    definicao = CAPACIDADES.get(capacidade)
    if definicao is None:
        return [f"capacidade desconhecida: {capacidade}"]
    problemas = []
    if definicao.efeito == "read" and comando.efeito == "write":
        problemas.append(
            f"a tool '{comando.nome_tool or comando.nome}' tem efeito write, "
            f"mas a capacidade '{capacidade}' é read"
        )
    aceitas, obrigatorias = esquema_de_entrada(comando)
    fornecidas = set(entrada or {})
    if fornecidas - aceitas:
        problemas.append(f"argumentos desconhecidos para a tool: {sorted(fornecidas - aceitas)}")
    if obrigatorias - fornecidas:
        problemas.append(f"argumentos obrigatórios ausentes: {sorted(obrigatorias - fornecidas)}")
    return problemas


def ligar_capacidade(sessao: Session, capacidade: str, nome_tool: str) -> LigacaoCapacidade:
    """Cria ou troca a ligação; recusa capacidade desconhecida, tool inexistente ou efeito maior."""
    if capacidade not in CAPACIDADES:
        raise LigacaoInvalida(f"capacidade desconhecida: {capacidade}")
    comando = sessao.scalar(select(Comando).where(Comando.nome_tool == nome_tool))
    if comando is None:
        raise LigacaoInvalida(f"tool inexistente: {nome_tool}")
    problemas = [p for p in conferir_contrato(capacidade, comando) if "efeito" in p]
    if problemas:
        raise LigacaoInvalida("; ".join(problemas))
    ligacao = sessao.scalar(
        select(LigacaoCapacidade).where(LigacaoCapacidade.capacidade == capacidade)
    )
    if ligacao is None:
        ligacao = LigacaoCapacidade(capacidade=capacidade, comando_id=comando.id)
        sessao.add(ligacao)
    else:
        ligacao.comando_id = comando.id
    sessao.flush()
    return ligacao
