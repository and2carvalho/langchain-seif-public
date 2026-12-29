"""Exportação do pacote ``seif.view-app.v1`` de um projeto (fatia G).

O pacote é um diretório: ``seif-app.json`` (o índice), ``views/<id>.view.yaml`` e, como *proposta*, as definições dos
source types do langchain-seif em ``source-types/``. O índice **exige** cada source type por ``{id, version, digest}``;
quem importa só confia no que o operador instalou no registro confiável (R24), nunca na proposta.

O que o pacote **não** leva: credencial, endereço de binding, caminho absoluto, personalização local, código nem o
conteúdo do banco. Os arquivos de view são regravados a partir do valor validado (comentários do YAML original ficam de
fora) e cada um sai com o digest ``H(J(valor))``. A exportação recusa (nunca omite) uma view inválida, uma view que
declara exposição de evidências e ainda está pendente de aceite local, views de projetos diferentes e um source type que
não conhece (``definicoes_extras`` o fornece, com a definição inteira).

O pacote é reproduzível: sem relógio e sem caminho da máquina, as mesmas views dão os mesmos bytes.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from langchain_seif import views as V
from langchain_seif import views_source_types as T

LIMITE_PACOTE = 1_048_576
INDICE = "seif-app.json"


class ExportacaoRecusada(ValueError):
    """Não dá para exportar; a mensagem diz por quê (uma linha por motivo)."""


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, indent=2) + "\n"


def id_do_app(nome_do_projeto: str | None, fallback: str = "projeto") -> str:
    base = re.sub(r"[^a-z0-9.-]+", "-", (nome_do_projeto or fallback).lower()).strip("-.") or fallback
    return f"{base[:59].strip('-.') or fallback}.app"


def montar_pacote(
    raiz: Path, nome_do_projeto: str | None, *, versao: int = 1, pendentes: set[str] | frozenset[str] = frozenset(),
    definicoes_extras: dict[str, dict[str, Any]] | None = None,
) -> dict[str, str]:
    """``caminho relativo -> texto`` de cada arquivo do pacote. Levanta ``ExportacaoRecusada``.

    ``pendentes`` são os arquivos de segurança sem aceite local (``arquivos_pendentes``): uma view que declara
    exposição de evidências e está entre eles não é exportada.
    """
    itens, total = V.listar_views(raiz)
    motivos: list[str] = []
    if total == 0:
        raise ExportacaoRecusada("o projeto não tem views em views/ para exportar")
    if total > len(itens):
        motivos.append(f"o projeto tem {total} views e o pacote leva no máximo {V.LIMITE_VIEWS_LISTADAS}")
    validas: list[dict[str, Any]] = []
    for item in itens:
        if not item["valida"]:
            motivos.append(f"{item['arquivo']}: inválida ({', '.join(item['codigos']) or 'ilegível'})")
        elif item["aceite_local"] and item["arquivo"] in pendentes:
            motivos.append(f"{item['arquivo']}: declara exposição de evidências e está pendente de aceite local "
                           "(langchain-seif projeto aceitar)")
        else:
            validas.append(item)
    ids = [i["id"] for i in validas]
    motivos += [f"id de view repetido em arquivos diferentes: {x}" for x, n in Counter(ids).items() if n > 1]
    referencias = {i["manifesto"]["project"]["ref"] for i in validas}
    if len(referencias) > 1:
        motivos.append("as views falam de projetos diferentes (project.ref): " + ", ".join(sorted(referencias)))

    conhecidas = {**T.definicoes(), **(definicoes_extras or {})}
    for identificador, definicao in (definicoes_extras or {}).items():
        achados = V.validar_source_type(definicao)
        if achados or definicao.get("id") != identificador:
            motivos.append(f"source type {identificador}: definição inválida ({', '.join(sorted({a['codigo'] for a in achados})) or 'id'})")
    exigidos: dict[str, dict[str, Any]] = {}
    for item in validas:
        for nome, fonte in item["manifesto"].get("sources", {}).items():
            tipo = fonte["type"]
            if tipo not in conhecidas:
                motivos.append(f"{item['arquivo']}: a fonte {nome} usa o source type {tipo}, que esta exportação não conhece")
            else:
                exigidos[tipo] = conhecidas[tipo]
    if motivos:
        raise ExportacaoRecusada("\n".join(motivos))

    arquivos: dict[str, str] = {}
    entradas_de_view = []
    for item in sorted(validas, key=lambda i: i["id"]):
        caminho = f"views/{item['id']}.view.yaml"
        arquivos[caminho] = V.texto_yaml(item["manifesto"])
        entradas_de_view.append({"path": caminho, "digest": item["digest"]})
    requisitos = []
    for identificador in sorted(exigidos):
        definicao = exigidos[identificador]
        requisito = T.requisito(definicao)
        caminho = f"source-types/{identificador}.source-type.json"
        arquivos[caminho] = _json(definicao)
        requisitos.append({**requisito, "proposal": caminho})
    projeto = next(iter(referencias))
    indice = {
        "schema": "seif.view-app.v1",
        "id": id_do_app(nome_do_projeto),
        "version": versao,
        "title": f"Views de {nome_do_projeto or 'projeto'}"[:120],
        "project": {"ref": projeto},
        "provenance": {"producer": "langchain-seif"},
        "views": entradas_de_view,
        "source_types": requisitos,
    }
    arquivos[INDICE] = _json(indice)
    _conferir_pacote(arquivos)
    return dict(sorted(arquivos.items()))


def _conferir_pacote(arquivos: dict[str, str]) -> None:
    """R2, schema do índice e R23: arquivos listados, digests, propostas, requisitos e project.ref."""
    motivos: list[str] = []
    if sum(len(t.encode("utf-8")) for t in arquivos.values()) > LIMITE_PACOTE:
        raise ExportacaoRecusada(f"o pacote passa de {LIMITE_PACOTE} bytes (R2)")
    indice = json.loads(arquivos[INDICE])
    motivos += [f"{x['codigo']} {x['caminho']}: {x['mensagem']}" for x in V.violacoes_de_schema(indice, "view-app-v1.schema.json")]
    listados = {INDICE} | {v["path"] for v in indice["views"]} | {s["proposal"] for s in indice["source_types"] if "proposal" in s}
    if listados != set(arquivos):
        motivos.append("o diretório teria arquivo fora do índice (R23)")
    exigidos = {s["id"] for s in indice["source_types"]}
    for entrada in indice["views"]:
        manifesto = V.ler_arquivo_de_view(arquivos[entrada["path"]].encode("utf-8"), entrada["path"])
        if V.digest_do_valor(manifesto) != entrada["digest"]:
            motivos.append(f"{entrada['path']}: digest diferente do arquivo (R23)")
        if V.validar_manifesto(manifesto):
            motivos.append(f"{entrada['path']}: inválida (R23)")
        if manifesto["project"]["ref"] != indice["project"]["ref"]:
            motivos.append(f"{entrada['path']}: project.ref diferente do pacote (R23)")
        usados = {f["type"] for f in manifesto.get("sources", {}).values()}
        if usados - exigidos:
            motivos.append(f"{entrada['path']}: usa source type que o pacote não exige (R23)")
    for requisito in indice["source_types"]:
        definicao = json.loads(arquivos[requisito["proposal"]])
        if (definicao["id"], definicao["version"], V.digest_do_valor(definicao)) != (
                requisito["id"], requisito["version"], requisito["digest"]):
            motivos.append(f"{requisito['proposal']}: não bate com o requisito (R23)")
        if V.validar_source_type(definicao):
            motivos.append(f"{requisito['proposal']}: source type inválido (R23)")
    if motivos:
        raise ExportacaoRecusada("\n".join(motivos))


def digest_do_pacote(arquivos: dict[str, str]) -> str:
    """``H(J(seif-app.json))``: o digest do pacote cobre os demais arquivos pelos digests do índice."""
    return V.digest_do_valor(json.loads(arquivos[INDICE]))


def gravar_pacote(arquivos: dict[str, str], saida: Path) -> list[str]:
    """Grava o pacote em ``saida`` (inexistente ou vazia; nunca sobrescreve). Devolve os caminhos gravados."""
    saida = Path(saida)
    if saida.is_symlink():
        raise ExportacaoRecusada("a pasta de saída é um link simbólico")
    if saida.exists() and (not saida.is_dir() or any(saida.iterdir())):
        raise ExportacaoRecusada(f"a pasta de saída já existe e não está vazia: {saida.name}")
    for caminho, texto in arquivos.items():
        destino = saida / caminho
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
    return list(arquivos)
