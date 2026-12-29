"""Varredura de nomes sensíveis por hash (S13a): o público nunca guarda a lista em claro."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

ARQUIVO_HASHES = Path(__file__).resolve().parent / "fixtures" / "nomes-sensiveis.sha256"
_PALAVRA = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_JANELA = 4


def hashes_sensiveis() -> set[str]:
    return {h for h in ARQUIVO_HASHES.read_text().split() if re.fullmatch(r"[0-9a-f]{64}", h)}


def tokens(texto: str) -> list[str]:
    """Tokens alfanuméricos em minúsculas; separa hífen, sublinhado, espaço e camelCase."""
    return [p.lower() for p in _PALAVRA.findall(texto)]


def candidatos(texto: str) -> set[str]:
    """N-gramas de 1 a 4 tokens vizinhos, unidos por hífen e sem separador.

    ``nome_proibido``, ``Nome Proibido``, ``nomeProibido`` e ``nomeproibido`` viram
    ``nome-proibido`` e ``nomeproibido``; o arquivo de hashes guarda as duas formas.
    """
    lista = tokens(texto)
    saida: set[str] = set()
    for i in range(len(lista)):
        for j in range(i + 1, min(len(lista), i + _JANELA) + 1):
            saida.add("-".join(lista[i:j]))
            saida.add("".join(lista[i:j]))
    return saida


def tem_nome_sensivel(texto: str, hashes: set[str] | None = None) -> bool:
    hashes = hashes_sensiveis() if hashes is None else hashes
    return any(hashlib.sha256(c.encode()).hexdigest() in hashes for c in candidatos(texto))
