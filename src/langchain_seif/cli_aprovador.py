"""Comandos ``projeto aprovador`` (S22): quem pode decidir escritas pendentes.

Exigem o token de operador configurado, como os demais comandos de segurança. O token do
aprovador é mostrado uma única vez, na criação; o projeto guarda só o SHA-256 dele.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer

from langchain_seif.projects import abrir_projeto

aprovador_app = typer.Typer(no_args_is_help=True, help="Aprovadores de escrita (credencial própria)")


def _contexto(caminho: Path | None, acao: str) -> Path:
    from langchain_seif.cli import _exigir_operador

    try:
        raiz = Path(abrir_projeto(caminho)["caminho"])
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _exigir_operador(acao)
    return raiz


@aprovador_app.command("adicionar")
def aprovador_adicionar(
    aprovador_id: str = typer.Argument(..., metavar="ID", help="Identificador do aprovador"),
    caminho: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Cria o aprovador e mostra o token uma única vez; exige OPERATOR_TOKEN."""
    from langchain_seif.aprovadores import adicionar_aprovador
    from langchain_seif.database import criar_sessao_local

    raiz = _contexto(caminho, "adicionar aprovadores")
    try:
        with criar_sessao_local()() as sessao:
            token = adicionar_aprovador(raiz, sessao, aprovador_id)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps({
        "id": aprovador_id, "token": token,
        "aviso": "Guarde o token agora: ele não será mostrado de novo.",
    }, ensure_ascii=False, indent=2))


@aprovador_app.command("listar")
def aprovador_listar(caminho: Path | None = typer.Option(None, "--projeto")) -> None:
    """Lista os ids dos aprovadores aceitos (nunca o token nem o hash)."""
    from langchain_seif.aprovadores import ler_aprovadores
    from langchain_seif.database import criar_sessao_local

    raiz = _contexto(caminho, "listar aprovadores")
    try:
        with criar_sessao_local()() as sessao:
            ids = [a.id for a in ler_aprovadores(raiz, sessao)]
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps({"aprovadores": ids}, ensure_ascii=False, indent=2))


@aprovador_app.command("remover")
def aprovador_remover(
    aprovador_id: str = typer.Argument(..., metavar="ID"),
    caminho: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Remove o aprovador; o token dele deixa de valer. Exige OPERATOR_TOKEN."""
    from langchain_seif.aprovadores import remover_aprovador
    from langchain_seif.database import criar_sessao_local

    raiz = _contexto(caminho, "remover aprovadores")
    try:
        with criar_sessao_local()() as sessao:
            remover_aprovador(raiz, sessao, aprovador_id)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps({"removido": aprovador_id}, ensure_ascii=False, indent=2))


def decidir_no_terminal(sessao, raiz: Path, pendencia: dict) -> bool:
    """Decide as escritas pendentes do chat no terminal, identificando o aprovador pelo token.

    O token é lido sem eco e conferido com ``aprovadores.yaml``; o de consumidor ou de
    operador não vale. Devolve ``False`` quando ninguém foi identificado (nada é decidido).
    """
    from langchain_seif import aprovacoes
    from langchain_seif.aprovadores import identificar, ler_aprovadores
    from langchain_seif.services import chats

    token = typer.prompt("Token de aprovador", hide_input=True, default="", show_default=False)
    try:
        aprovador = identificar(token, ler_aprovadores(raiz, sessao))
    except ValueError as exc:
        typer.echo(f"erro: {exc}", err=True)
        return False
    if aprovador is None:
        typer.echo("erro: token de aprovador inválido", err=True)
        return False
    for acao in pendencia.get("acoes") or []:
        aprovacao = aprovacoes.obter(sessao, acao["aprovacao_id"])
        if aprovacao.estado != aprovacoes.PENDENTE:
            continue
        typer.echo(f"Escrita '{aprovacao.tool}' (aprovação {aprovacao.id}, {aprovacao.payload_digest}):")
        typer.echo(json.dumps(aprovacao.payload, ensure_ascii=False, indent=2))
        if aprovacao.truncado:
            typer.echo("Argumentos acima de 64 KB: a ação não pode ser aprovada.", err=True)
        aprovar = not aprovacao.truncado and typer.confirm(
            f"Aprovar a escrita ({aprovacao.tool})?", default=False
        )
        try:
            aprovacoes.decidir(
                sessao, aprovacao.id, aprovador=aprovador, decisao="aprovar" if aprovar else "recusar",
                auditoria=chats.auditoria_do_chat(sessao, aprovacao.chat_id),
            )
        except aprovacoes.ErroAprovacao as exc:
            typer.echo(f"erro: {exc}", err=True)
    return True
