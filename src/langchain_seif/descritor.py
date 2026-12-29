"""Descritor de projeto neutro ``langchain-seif.project-descriptor.v2`` (``projeto descrever``, rota ``/api/projeto/descritor``).

Resume, só para leitura, o que um renderizador precisa saber de um projeto sem conhecer o
framework por dentro: o tipo e os membros com aceite local, as equipes com seus consumers
e objetivos, o estado do preflight, os arquivos de segurança pendentes de aceite, a contagem
de tools por liberação, os releases locais íntegros, a lista do que está pendente e as
``operations[]`` declaradas (o que existe, com efeito, portão e superfície). O que não pôde ser
apurado vai para ``unknowns`` (``{code, detail}``). Junto com o grafo de recursos é a superfície de
inspeção; o descritor não cita nenhum consumidor externo.

**v2 (padrão):** equipes, agentes (``consumers[]``), objetivos, membros, destinos e releases têm ``id``
``lcs:<projeto>/<kind>/<slug>`` (ver ``identidade``), estável entre ``projeto reconstruir``; o id do
banco vai em ``db_id``. O id de um **release** é a exceção: é o que o seif-cli usa para o kind
``release``, ``lcs:<projeto do release.json>/<64 hex do digest>`` (ver ``identidade.id_release``). **v1** (``formato="v1"``, ``projeto descrever --formato v1``, mantido por
uma versão): ``equipes[].id`` é o inteiro do banco, ``objetivos`` é a lista de nomes, ``unknowns``
é texto e não há ``operations``.

**Views (v2):** ``views[]`` lista os ``views/*.view.yaml|json`` do projeto (``seif.view.v1``) com o manifesto, o digest
``H(J(valor))``, se passam na validação do servidor e se declaram exposição de evidências (então são arquivos de segurança
e dependem de ``projeto aceitar``). A escrita é ``PUT /api/projeto/views/{id}``. O descritor não resolve fontes nem
componentes: isso é do player.

A leitura não tem efeito colateral: sem banco local (``sessao=None``) o descritor sai do que vem dos
arquivos, com ``unknowns`` ``BANCO_AUSENTE``.

O digest de um release listado aqui é o que o próprio release declara, conferido só quanto à
integridade. A âncora de confiança continua vindo de fora (``carregar(..., digest_esperado=)``).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from langchain_seif.desconhecidos import (
    DETALHE_BANCO_AUSENTE,
    DETALHE_BANCO_ILEGIVEL,
    Desconhecidos,
)
from langchain_seif.identidade import id_lcs, id_release

FORMATO_V1 = "langchain-seif.project-descriptor.v1"
FORMATO_V2 = "langchain-seif.project-descriptor.v2"
FORMATO = FORMATO_V2
FORMATOS = {"v1": FORMATO_V1, "v2": FORMATO_V2}
LIMITE_RELEASES = 50
_BANCO_ILEGIVEL = DETALHE_BANCO_ILEGIVEL


def _identidade_do_release(pasta: Path) -> tuple[object, object]:
    """``(projeto, digest)`` declarados no ``release.json``, sem exigir que o release confira.

    É o que o seif-cli usa para o id quando não há âncora; um release adulterado ainda tem id.
    """
    arquivo = pasta / "release.json"
    try:
        if not arquivo.is_file() or arquivo.is_symlink() or arquivo.stat().st_size > 2_000_000:
            return None, None
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    if not isinstance(dados, dict):
        return None, None
    return dados.get("projeto"), dados.get("digest")


def _releases(raiz: Path, unknowns: Desconhecidos, v2: bool) -> list[dict[str, Any]]:
    from langchain_seif.runtime import ReleaseAdulterado, verificar_release

    pasta = raiz / "releases"
    if not pasta.is_dir():
        return []
    itens: list[dict[str, Any]] = []
    candidatas = sorted(p for p in pasta.iterdir() if p.is_dir() and not p.is_symlink())
    if len(candidatas) > LIMITE_RELEASES:
        unknowns.add("RELEASES_ALEM_DO_LIMITE",
                     f"{len(candidatas) - LIMITE_RELEASES} releases além do limite de {LIMITE_RELEASES} não listados")
    for indice, release in enumerate(candidatas[:LIMITE_RELEASES]):
        ident = id_release(*_identidade_do_release(release), indice) if v2 else None
        try:
            manifesto = verificar_release(release)
        except (ReleaseAdulterado, OSError) as exc:
            item = {"pasta": f"releases/{release.name}", "integridade_interna": False, "motivo": str(exc)[:200]}
        else:
            item = {"pasta": f"releases/{release.name}", "integridade_interna": True,
                    "digest_declarado": manifesto.digest, "policy_digest": manifesto.policy_digest}
        itens.append({"id": ident, **item} if ident else item)
    if v2:
        _desambiguar_ids_de_release(itens, unknowns)
    return itens


def _desambiguar_ids_de_release(itens: list[dict[str, Any]], unknowns: Desconhecidos) -> None:
    """Dois releases com o mesmo id: todos ganham ``~<n>`` na ordem de descoberta (regra do seif-cli)."""
    contagem = Counter(item["id"] for item in itens)
    visto: Counter[str] = Counter()
    for item in itens:
        base = item["id"]
        if contagem[base] > 1:
            visto[base] += 1
            item["id"] = f"{base}~{visto[base]}"
            if visto[base] == 1:
                unknowns.add("ID_DUPLICADO", f"{base} é de {contagem[base]} releases; cada um ganhou o sufixo ~n")


def _tools(sessao: Session | None) -> dict[str, int]:
    from langchain_seif.models import Comando

    contagem: Counter[str] = Counter()
    for comando in sessao.scalars(select(Comando)) if sessao is not None else ():
        contagem["total"] += 1
        if comando.obsoleto:
            contagem["obsoletas"] += 1
            continue
        contagem[comando.liberacao] += 1
        if not comando.efeito_classificado:
            contagem["nao_classificadas"] += 1
    return {chave: contagem.get(chave, 0)
            for chave in ("total", "liberado", "quarentena", "bloqueado", "obsoletas", "nao_classificadas")}


def _aceites_pendentes(raiz: Path, sessao: Session | None) -> list[dict[str, str | None]]:
    """Arquivos de segurança sem aceite local; sem banco, nenhum tem aceite."""
    from langchain_seif.aceites import arquivos_de_seguranca, arquivos_pendentes, digest_arquivo

    if sessao is not None:
        return arquivos_pendentes(raiz, sessao)
    return [{"arquivo": nome, "digest_aceito": None, "digest_atual": digest_arquivo(raiz / nome)}
            for nome in arquivos_de_seguranca(raiz) if (raiz / nome).is_file()]


def descrever_projeto(
    sessao: Session | None, raiz: Path, manifesto: dict[str, Any], *, com_preflight: bool = True,
    formato: str = "v2",
) -> dict[str, Any]:
    """Monta o descritor (nada é gravado). ``com_preflight=False`` pula o preflight; ``sessao=None`` é sem banco."""
    from langchain_seif.aceites import ARQUIVO_MEMBROS
    from langchain_seif.membros import ler_membros
    from langchain_seif.models import Equipe
    from langchain_seif.services.preflight import preflight_da_equipe

    if formato not in FORMATOS:
        raise ValueError(f"formato do descritor desconhecido: {formato!r} (use v1 ou v2)")
    v2 = formato == "v2"
    raiz = Path(raiz).resolve()
    nome = manifesto.get("nome")
    projeto = str(nome) if nome else raiz.name
    unknowns = Desconhecidos()
    pendente: list[dict[str, str]] = []

    def com_id(tipo: str, *partes: str) -> dict[str, str]:
        return {"id": id_lcs(projeto, tipo, *partes)} if v2 else {}

    if sessao is None:
        unknowns.add("BANCO_AUSENTE", DETALHE_BANCO_AUSENTE)

    try:
        aceites = _aceites_pendentes(raiz, sessao)
    except SQLAlchemyError:
        unknowns.add("BANCO_ILEGIVEL", _BANCO_ILEGIVEL)
        sessao = None  # o banco não serve: o resto sai só dos arquivos
        aceites = _aceites_pendentes(raiz, None)
    for item in aceites:
        pendente.append({"tipo": "aceite", "ref": str(item["arquivo"]),
                         "motivo": "arquivo de segurança sem aceite local" if item["digest_aceito"] is None
                         else "arquivo de segurança mudou desde o aceite"})
    membros: list[dict[str, Any]] = []
    try:
        if sessao is None:
            if (raiz / ARQUIVO_MEMBROS).exists():
                raise ValueError("sem banco local não há aceite para conferir")
        else:
            for membro in ler_membros(raiz, sessao):
                membros.append({**com_id("membro", membro.caminho), **membro.model_dump(mode="json")})
    except (OSError, ValueError):
        unknowns.add("MEMBROS_INDISPONIVEIS", "membros.yaml indisponível, inválido ou pendente de aceite")
    except SQLAlchemyError:
        unknowns.add("BANCO_ILEGIVEL", _BANCO_ILEGIVEL)

    equipes: list[dict[str, Any]] = []
    try:
        for equipe in sessao.scalars(select(Equipe).order_by(Equipe.id)) if sessao is not None else ():
            consumers = []
            for agente in sorted(equipe.agentes, key=lambda a: a.id):
                dono = agente.consumer_id or agente.nome
                if v2:
                    objetivos = [{"id": id_lcs(projeto, "objetivo", equipe.nome, dono, o.nome), "db_id": o.id,
                                  "nome": o.nome} for o in sorted(agente.objetivos, key=lambda o: o.nome)]
                    consumers.append({"id": id_lcs(projeto, "agente", equipe.nome, dono), "db_id": agente.id,
                                      "agente": agente.nome, "consumer_id": agente.consumer_id,
                                      "objetivos": objetivos})
                else:
                    consumers.append({"agente": agente.nome, "consumer_id": agente.consumer_id,
                                      "objetivos": sorted(o.nome for o in agente.objetivos)})
            item: dict[str, Any] = (
                {"id": id_lcs(projeto, "equipe", equipe.nome), "db_id": equipe.id, "nome": equipe.nome,
                 "consumers": consumers} if v2 else {"id": equipe.id, "nome": equipe.nome, "consumers": consumers}
            )
            if com_preflight:
                resultado = preflight_da_equipe(equipe.id, sessao=sessao)
                item["preflight"] = {"status": resultado["status"],
                                     "agentes": [{"agente": a["agente"], "status": a["status"]}
                                                 for a in resultado["agentes"]]}
                for agente in resultado["agentes"]:
                    if agente["status"] != "READY":
                        pendente.append({"tipo": "preflight", "ref": f"{equipe.nome}/{agente['agente']}",
                                         "motivo": agente["status"]})
                if not resultado["agentes"]:
                    pendente.append({"tipo": "preflight", "ref": equipe.nome, "motivo": "equipe sem agentes"})
            equipes.append(item)
    except SQLAlchemyError:
        equipes = []
        pendente = [p for p in pendente if p["tipo"] != "preflight"]
        unknowns.add("BANCO_ILEGIVEL", _BANCO_ILEGIVEL)
    if not com_preflight:
        unknowns.add("PREFLIGHT_NAO_EXECUTADO", "preflight não executado (--sem-preflight)")

    from langchain_seif.destinos import DestinosInvalidos, destinos_do_manifesto

    try:
        destinos = []
        for destino in destinos_do_manifesto(manifesto):
            destinos.append({**com_id("destino", destino.tipo, destino.modo), **destino.model_dump(mode="json")})
    except DestinosInvalidos:
        destinos = []
        unknowns.add("DESTINOS_INVALIDOS", "execucao.destinos inválido")

    try:
        tools = _tools(sessao)
    except SQLAlchemyError:
        tools = _tools(None)
        unknowns.add("BANCO_ILEGIVEL", _BANCO_ILEGIVEL)
    if tools["quarentena"]:
        pendente.append({"tipo": "liberacao", "ref": "tools",
                         "motivo": f"{tools['quarentena']} tools em quarentena"})
    if tools["nao_classificadas"]:
        pendente.append({"tipo": "classificacao", "ref": "tools",
                         "motivo": f"{tools['nao_classificadas']} tools sem efeito classificado"})

    descritor: dict[str, Any] = {
        "formato": FORMATOS[formato],
        "projeto": {**com_id("projeto", projeto), "nome": manifesto.get("nome"),
                    "formato_versao": manifesto.get("formato_versao"),
                    "seif_habilitado": bool(manifesto.get("seif_habilitado", True))},
        "tipo": "composto" if (raiz / ARQUIVO_MEMBROS).is_file() else "unitario",
        "membros": membros,
        "destinos": destinos,
        "equipes": equipes,
        "aceites": {"pendentes": [str(item["arquivo"]) for item in aceites]},
        "tools": tools,
        "releases": _releases(raiz, unknowns, v2),
        "pendente": pendente,
        "unknowns": unknowns.v2() if v2 else unknowns.v1(),
    }
    if v2:
        from langchain_seif.operacoes import operacoes_declaradas
        from langchain_seif.views import listar_views, ref_do_projeto

        descritor["projeto"]["ref"] = ref_do_projeto(nome if nome else None, raiz)

        itens_de_view, total_de_views = listar_views(raiz)
        descritor["views"] = itens_de_view
        if total_de_views > len(itens_de_view):
            unknowns.add("VIEWS_ALEM_DO_LIMITE",
                         f"{total_de_views - len(itens_de_view)} views além do limite de {len(itens_de_view)} não listadas")
            descritor["unknowns"] = unknowns.v2()
        descritor["operations"] = operacoes_declaradas()
    return descritor
