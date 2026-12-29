"""Ids estáveis ``lcs:<projeto>/<kind>/<slug>`` do descritor e do grafo (F1, decisão D7).

O id nomeia o recurso pelo que o **arquivo declarativo** diz, nunca pelo número da linha do
banco: o ``nome`` do ``projeto.yaml`` (não o nome da pasta) e, em cada ``kind``, o identificador que
o projeto e o release S17 já usam (``consumer_id`` do agente, nome da equipe, nome da tool, id do
fluxo no arquivo ``fluxos/<id>.yaml``, código do invariante, nome do toolkit, da fonte e do
perfil, nome da pasta da skill). Por isso ``projeto reconstruir`` não muda nenhum id: o banco é
reconstruído a partir dos mesmos arquivos. O id do banco só aparece como ``db_id``, informativo.

Slug: cada segmento é o texto declarado com percent-encoding de tudo que não é
``[A-Za-z0-9._-]`` (UTF-8). A codificação é injetiva (dois nomes diferentes nunca dão o mesmo
slug) e nunca produz ``/`` nem ``:``, então ``/`` separa os segmentos do id e ``:`` separa as
partes de um slug composto (``agente:objetivo``, ``consumer:perfil``). O slug **não** muda a caixa.
"""

from __future__ import annotations

import re
import unicodedata

PREFIXO = "lcs:"
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_SEGURO = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")

# ``tipo`` do grafo (vocabulário do projeto) -> ``kind`` do id (vocabulário de inspeção do seif).
KIND_DO_TIPO = {
    "projeto": "project", "equipe": "team", "agente": "agent", "objetivo": "objective", "principal": "principal",
    "perfil": "profile", "fluxo": "flow", "toolkit": "toolkit", "fonte": "source",
    "invariante": "invariant", "capacidade": "capability", "contexto": "context",
    "skill": "skill", "tool": "tool", "membro": "member", "release": "release", "destino": "destination",
}


def slug(texto: str) -> str:
    """Slug injetivo de um identificador declarado."""
    if not texto:
        raise ValueError("identificador vazio não gera slug")
    saida: list[str] = []
    for caractere in str(texto):
        if caractere in _SEGURO:
            saida.append(caractere)
        else:
            saida.extend(f"%{octeto:02X}" for octeto in caractere.encode("utf-8"))
    return "".join(saida)


def slug_composto(*partes: str) -> str:
    """``a:b`` com cada parte em slug; o ``:`` nunca aparece dentro de uma parte."""
    return ":".join(slug(parte) for parte in partes)


def id_lcs(projeto: str, tipo: str, *partes: str) -> str:
    """``lcs:<projeto>/<kind>/<slug>`` para um ``tipo`` do vocabulário do projeto."""
    return f"{PREFIXO}{slug(projeto)}/{KIND_DO_TIPO[tipo]}/{slug_composto(*partes)}"


def nome_aceito_pelo_seif(texto: object) -> bool:
    """Regra ``lcsName`` do seif-cli: letras, dígitos, ``_`` e, depois do primeiro caractere, espaço ou ``.:-``.

    No máximo 200 caracteres, sem ``..`` e sem espaço no fim.
    """
    if not isinstance(texto, str) or not texto or len(texto) > 200 or ".." in texto or texto.endswith(" "):
        return False
    for posicao, caractere in enumerate(texto):
        categoria = unicodedata.category(caractere)
        if caractere == "_" or categoria.startswith("L") or categoria == "Nd":
            continue
        if posicao > 0 and caractere in " .:-":
            continue
        return False
    return True


def id_release(projeto: object, digest: object, indice: int) -> str:
    """Id de um release, **igual** ao que o ``seif`` lê: ``lcs:<projeto>/<64 hex>``.

    ``projeto`` é o campo do ``release.json`` (não o nome do projeto que o descreve) e vai **sem**
    percent-encoding, como no seif-cli. O hex é o ``digest`` declarado, sem ``sha256:``. Sem
    ``release.json`` legível o seif usa ``lcs:unknown/entry-<N>``; aqui ``N`` é a posição (de zero)
    da pasta na lista ordenada de ``releases/``. Contrato: ``docs/concepts/lcs-release-reading-contract.md``
    do seif-cli.
    """
    nome = projeto if nome_aceito_pelo_seif(projeto) else "unknown"
    hexa = digest[len("sha256:"):] if isinstance(digest, str) and _DIGEST.match(digest) else f"entry-{indice}"
    return f"{PREFIXO}{nome}/{hexa}"


def kind_do_id(identificador: str) -> str | None:
    """``kind`` de um id ``lcs:``, ou ``None`` se o texto não tem a forma."""
    if not identificador.startswith(PREFIXO):
        return None
    pedacos = identificador[len(PREFIXO):].split("/")
    if len(pedacos) == 2 and all(pedacos) and re.fullmatch(r"(?:[0-9a-f]{64}|entry-[0-9]+)(?:~[0-9]+)?", pedacos[1]):
        return "release"  # forma do seif-cli para o release: sem segmento de kind
    return pedacos[1] if len(pedacos) == 3 and all(pedacos) else None
