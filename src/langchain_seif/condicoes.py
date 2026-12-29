"""Condições de fluxo: conjunto fechado e sem execução de código.

Uma condição é um mapa com uma só chave entre ``existe``, ``glob``, ``perfil``,
``papel``, ``capacidade_presente`` e ``membro_presente`` (membro do contêiner do workspace,
lido de ``seif workspace member list``; sem o ``seif``, é falso). ``nao`` nega uma condição; uma lista de condições
vale como E. Sondagens de arquivo ficam confinadas ao workspace informado.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

CHAVES = frozenset({"existe", "glob", "perfil", "papel", "capacidade_presente", "membro_presente"})


class CondicaoInvalida(ValueError):
    pass


@dataclass(frozen=True)
class ContextoCondicao:
    workspace: Path
    perfil: str | None = None  # perfil de contexto do objetivo
    papel: str | None = None  # nome do perfil de papel
    capacidades: frozenset[str] = field(default_factory=frozenset)  # com ligação liberada
    # Membros do contêiner; função para só consultar o seif quando uma condição pede.
    membros: Callable[[], frozenset[str] | None] | None = None


def _caminho_relativo(valor: Any, rotulo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise CondicaoInvalida(f"'{rotulo}' exige texto não vazio")
    puro = PurePosixPath(valor.replace("\\", "/"))
    if puro.is_absolute() or ".." in puro.parts:
        raise CondicaoInvalida(f"'{rotulo}' deve ser relativo ao workspace e sem '..': {valor!r}")
    return puro.as_posix()


def _dentro(workspace: Path, caminho: Path) -> bool:
    """Existe e, depois de resolver symlinks, continua dentro do workspace.

    Symlink para fora do workspace conta como inexistente.
    """
    try:
        base = workspace.resolve(strict=True)
        return caminho.resolve(strict=True).is_relative_to(base)
    except (OSError, RuntimeError):
        return False


def validar_condicao(condicao: Any) -> None:
    if isinstance(condicao, list):
        if not condicao:
            raise CondicaoInvalida("lista de condições vazia")
        for item in condicao:
            validar_condicao(item)
        return
    if not isinstance(condicao, dict) or len(condicao) != 1:
        raise CondicaoInvalida("condição deve ser um mapa com exatamente uma chave")
    (chave, valor), = condicao.items()
    if chave == "nao":
        validar_condicao(valor)
    elif chave in {"existe", "glob"}:
        _caminho_relativo(valor, chave)
    elif chave in {"perfil", "papel", "capacidade_presente", "membro_presente"}:
        if not isinstance(valor, str) or not valor.strip():
            raise CondicaoInvalida(f"'{chave}' exige texto não vazio")
    else:
        raise CondicaoInvalida(
            f"condição desconhecida: {chave!r} (permitidas: {', '.join(sorted(CHAVES | {'nao'}))})"
        )


def avaliar(condicao: Any, contexto: ContextoCondicao) -> bool:
    validar_condicao(condicao)
    if isinstance(condicao, list):
        return all(avaliar(item, contexto) for item in condicao)
    (chave, valor), = condicao.items()
    if chave == "nao":
        return not avaliar(valor, contexto)
    if chave == "existe":
        return _dentro(contexto.workspace, contexto.workspace / _caminho_relativo(valor, chave))
    if chave == "glob":
        padrao = _caminho_relativo(valor, chave)
        # Limite de entradas examinadas, para um padrão como "**/*" não varrer um disco inteiro.
        examinados = itertools.islice(contexto.workspace.glob(padrao), 20_000)
        achados = (c for c in examinados if _dentro(contexto.workspace, c))
        return next(itertools.islice(achados, 1), None) is not None
    if chave == "perfil":
        return contexto.perfil == valor
    if chave == "papel":
        return contexto.papel == valor
    if chave == "membro_presente":
        membros = contexto.membros() if contexto.membros is not None else None
        return membros is not None and valor in membros
    return valor in contexto.capacidades
