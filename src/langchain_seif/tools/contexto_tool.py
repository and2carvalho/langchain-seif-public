"""Tool ``escrever_contexto``: escrita confinada a ``context/``, com aprovação humana."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.contexto import escrever_arquivo
from langchain_seif.models import Categoria, Comando, Fonte

NOME_TOOL = "escrever_contexto"
_CATEGORIA = "Contexto local"
FONTE_NUCLEO = "nucleo"
_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "caminho": {"type": "string", "description": "Caminho relativo a context/."},
        "texto": {"type": "string", "description": "Conteúdo completo do arquivo."},
        "digest_esperado": {
            "type": "string",
            "description": "sha256 do arquivo lido antes; vazio para criar arquivo novo.",
        },
    },
    "required": ["caminho", "texto"],
}


def escrever_contexto(caminho: str, texto: str, digest_esperado: str | None = None) -> dict[str, str]:
    """Grava um arquivo em ``context/`` e atualiza o índice de artefatos."""
    from langchain_seif.database import criar_sessao_local

    with criar_sessao_local()() as sessao:
        resultado = escrever_arquivo(caminho, texto, digest_esperado or None, sessao=sessao)
        sessao.commit()
    return resultado


def funcoes_python_padrao() -> dict[str, Callable[..., Any]]:
    return {NOME_TOOL: escrever_contexto}


def garantir_fonte_nucleo(sessao: Session) -> Fonte:
    """Fonte interna das tools do próprio framework (``tipo=python``, ``confianca=proprio``)."""
    fonte = sessao.scalar(select(Fonte).where(Fonte.nome == FONTE_NUCLEO))
    if fonte is None:
        fonte = Fonte(
            nome=FONTE_NUCLEO, tipo="python", transporte="stdio",
            confianca="proprio", estado="liberado",
        )
        sessao.add(fonte)
        sessao.flush()
    return fonte


def registrar_escrever_contexto(sessao: Session) -> Comando:
    """Registra (idempotente) o comando na fonte ``nucleo``.

    Nasce em ``quarentena``; uma nova chamada nunca altera a liberação do operador.
    """
    fonte = garantir_fonte_nucleo(sessao)
    comando = sessao.scalar(select(Comando).where(Comando.nome_tool == NOME_TOOL))
    if comando is None:
        categoria = sessao.scalar(
            select(Categoria).where(Categoria.super_grupo == "cli", Categoria.nome == _CATEGORIA)
        )
        if categoria is None:
            categoria = Categoria(nome=_CATEGORIA, super_grupo="cli")
            sessao.add(categoria)
            sessao.flush()
        comando = Comando(
            nome=NOME_TOOL, nome_tool=NOME_TOOL, executor="python",
            categoria_id=categoria.id, liberacao="quarentena", max_chamadas=1,
        )
        sessao.add(comando)
    # Contrato fixo do framework: restaurado se alguém o alterou, sem tocar na liberação.
    comando.fonte_id = fonte.id
    comando.efeito = "write"
    comando.efeito_classificado = True
    comando.aprovacao = "humana"
    comando.idempotencia = "registro"
    comando.descricao = "Grava um arquivo de texto em context/ (exige aprovação humana)."
    comando.input_schema = _INPUT_SCHEMA
    sessao.flush()
    return comando
