"""Modo ``rotina``: um nó por tool, na ordem das relações ``fluxo`` (S7b)."""

from __future__ import annotations

import re

from langchain_seif.fluxo import Fluxo, Passo
from langchain_seif.models import Comando, Relacao, TipoRelacao


class RotinaInvalida(ValueError):
    pass


def _nome(comando: Comando) -> str:
    return comando.nome_tool or comando.nome


def ordenar_rotina(comandos: list[Comando], relacoes: list[Relacao]) -> list[Comando]:
    """Ordem topológica pelas relações ``fluxo`` entre os comandos do objetivo.

    ``origem`` é seguido por ``destino``. Falha se houver ciclo ou mais de uma raiz
    (comando sem antecessor), o que inclui comandos soltos.
    """
    por_id = {c.id: c for c in comandos}
    destinos: dict[int, list[int]] = {c.id: [] for c in comandos}
    entradas: dict[int, int] = {c.id: 0 for c in comandos}
    for rel in relacoes:
        if rel.tipo != TipoRelacao.FLUXO.value:
            continue
        if rel.origem_id in por_id and rel.destino_id in por_id:
            destinos[rel.origem_id].append(rel.destino_id)
            entradas[rel.destino_id] += 1
    if not comandos:
        raise RotinaInvalida("a rotina não tem tools")
    raizes = sorted(i for i, n in entradas.items() if n == 0)
    if len(raizes) > 1:
        nomes = ", ".join(_nome(por_id[i]) for i in raizes)
        raise RotinaInvalida(f"a rotina precisa de uma única raiz; encontradas: {nomes}")
    if not raizes:
        raise RotinaInvalida("a rotina tem ciclo nas relações 'fluxo'")
    ordem: list[Comando] = []
    pendentes = dict(entradas)
    fila = list(raizes)
    while fila:
        atual = fila.pop(0)
        ordem.append(por_id[atual])
        for destino in sorted(destinos[atual]):
            pendentes[destino] -= 1
            if pendentes[destino] == 0:
                fila.append(destino)
    if len(ordem) != len(comandos):
        raise RotinaInvalida("a rotina tem ciclo nas relações 'fluxo'")
    return ordem


def fluxo_da_rotina(objetivo_nome: str, ordem: list[Comando]) -> Fluxo:
    """Fluxo linear: cada passo chama a tool pelo nome; falha encerra a rotina."""
    passos = []
    for n, comando in enumerate(ordem, 1):
        slug = re.sub(r"[^a-z0-9_-]", "-", _nome(comando).lower())[:50]
        passos.append(Passo(id=f"{n:02d}-{slug}", tool=_nome(comando), grava_em=_nome(comando)))
    return Fluxo(id="rotina", passos=passos)
