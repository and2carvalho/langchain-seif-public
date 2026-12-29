"""Grafo de recursos neutro ``langchain-seif.project-graph.v2`` (S14b, ids estáveis na F1).

Nós são recursos do projeto (equipe, agente, objetivo, perfil, fluxo, toolkit, fonte, tool,
invariante, capacidade, contexto, skill) e cada aresta diz **quem a afirma** (``origin``): a
tabela do banco do projeto (``db:<tabela>``) ou o arquivo declarativo. Relação sem registro
não é desenhada; o que não pôde ser resolvido vai para ``unknowns`` (``{code, detail}``). O grafo
não cita nenhum consumidor externo: quem desenha (um desktop, um editor) mapeia do lado dele.

**v2 (padrão):** o ``id`` de cada nó é ``lcs:<projeto>/<kind>/<slug>`` (ver ``identidade``), estável
entre ``projeto reconstruir`` e independente do nome da pasta. O id do banco, quando existe, vai
em ``db_id`` (informativo). ``kind`` é o vocabulário de inspeção; ``tipo`` segue o do projeto.
**v1** (``formato="v1"``, ``projeto grafo --formato v1``, mantido por uma versão): ids do banco
(``equipe:1``), nome da pasta no nó raiz e ``unknowns`` como texto.

Com mais nós que ``max_nos``, o grafo é cortado por prioridade de tipo e ``truncated`` fica
verdadeiro; arestas que perdem uma ponta saem junto.

A leitura não tem efeito colateral: sem banco (``sessao=None``), o grafo traz o que vem dos
arquivos (nó do projeto e skills) e ``unknowns`` com ``BANCO_AUSENTE``.
"""

from __future__ import annotations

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
from langchain_seif.identidade import KIND_DO_TIPO, id_lcs

FORMATO_V1 = "langchain-seif.project-graph.v1"
FORMATO_V2 = "langchain-seif.project-graph.v2"
FORMATO = FORMATO_V2
FORMATOS = {"v1": FORMATO_V1, "v2": FORMATO_V2}
MAX_NOS_PADRAO = 500
PRIORIDADE = ("projeto", "equipe", "agente", "objetivo", "perfil", "fluxo", "toolkit", "fonte", "invariante",
              "capacidade", "contexto", "skill", "tool")


def nome_do_projeto(raiz: Path | None) -> str:
    """``nome`` do ``projeto.yaml`` (não o da pasta); sem arquivo legível, ``projeto``."""
    if raiz is not None:
        import yaml

        try:
            dados = yaml.safe_load((Path(raiz) / "projeto.yaml").read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            dados = None
        if isinstance(dados, dict) and isinstance(dados.get("nome"), str) and dados["nome"].strip():
            return dados["nome"]
    return "projeto"


def grafo_de_recursos(
    sessao: Session | None, raiz: Path | None, *, equipe_id: int | None = None,
    max_nos: int = MAX_NOS_PADRAO, formato: str = "v2", projeto: str | None = None,
) -> dict[str, Any]:
    """Monta o grafo (nada é gravado). ``sessao=None`` é o projeto sem banco (só arquivos)."""
    from langchain_seif.models import (
        Equipe,
        Fonte,
        LigacaoCapacidade,
        Relacao,
        ToolkitRecord,
    )

    if formato not in FORMATOS:
        raise ValueError(f"formato do grafo desconhecido: {formato!r} (use v1 ou v2)")
    v2 = formato == "v2"
    nome_projeto = projeto or nome_do_projeto(raiz)
    nos: dict[str, dict[str, Any]] = {}
    arestas: list[dict[str, Any]] = []
    unknowns = Desconhecidos()

    def no(tipo: str, partes: tuple[str, ...], v1: str, rotulo: str, db_id: int | None = None,
           **atributos: Any) -> str:
        """``partes`` formam o slug do id v2; ``v1`` é a chave do id antigo (``tipo:chave``)."""
        if v2:
            ident = id_lcs(nome_projeto, tipo, *partes)
            item = {"id": ident, "kind": KIND_DO_TIPO[tipo], "tipo": tipo, "rotulo": rotulo,
                    **({"db_id": db_id} if db_id is not None else {})}
        else:
            ident = f"{tipo}:{v1}"
            item = {"id": ident, "tipo": tipo, "rotulo": rotulo}
        item.update({k: v for k, v in atributos.items() if v is not None})
        existente = nos.setdefault(ident, item)
        if v2 and existente is not item and db_id is not None and existente.get("db_id") not in (None, db_id):
            unknowns.add("ID_DUPLICADO", f"{ident} é de mais de um recurso (db_id {existente['db_id']} e {db_id})")
        return ident

    def aresta(origem: str, destino: str, relacao: str, origin: str, **atributos: Any) -> None:
        arestas.append({"de": origem, "para": destino, "relacao": relacao, "origin": origin,
                        **{k: v for k, v in atributos.items() if v is not None}})

    def tool(comando: Any) -> str:
        nome = comando.nome_tool or comando.nome
        return no("tool", (nome,), nome, nome, comando.id, executor=comando.executor, efeito=comando.efeito,
                  liberacao=comando.liberacao, contrato_digest=comando.contrato_digest)

    def toolkit_no(toolkit: Any) -> str:
        return no("toolkit", (toolkit.nome,), toolkit.nome, toolkit.nome, toolkit.id)

    def invariante_no(invariante: Any, **atributos: Any) -> str:
        return no("invariante", (invariante.codigo,), invariante.codigo, invariante.codigo, invariante.id,
                  **atributos)

    pasta_raiz = raiz.name if raiz else "projeto"  # v1: o id e o rótulo do nó raiz eram o nome da pasta
    projeto_no = no("projeto", (nome_projeto,), pasta_raiz, nome_projeto if v2 else pasta_raiz)

    def do_banco() -> None:
        equipes = list(sessao.scalars(select(Equipe).order_by(Equipe.id)))
        if equipe_id is not None:
            equipes = [e for e in equipes if e.id == equipe_id]
            if not equipes:
                raise LookupError(f"Equipe id={equipe_id} inexistente")
        toolkits_vistos: set[int] = set()
        comandos_vistos: dict[int, Any] = {}
        for equipe in equipes:
            id_equipe = no("equipe", (equipe.nome,), str(equipe.id), equipe.nome, equipe.id)
            aresta(projeto_no, id_equipe, "contem", "db:equipe")
            for comando in equipe.comandos:
                comandos_vistos[comando.id] = comando
                aresta(id_equipe, tool(comando), "inclui", "db:equipe_comando")
            for toolkit in equipe.toolkits:
                toolkits_vistos.add(toolkit.id)
                aresta(id_equipe, toolkit_no(toolkit), "usa", "db:equipe_toolkit")
            for invariante in equipe.invariantes:
                aresta(id_equipe, invariante_no(invariante, status=invariante.status),
                       "sujeita_a", "db:equipe_invariante")
            for agente in sorted(equipe.agentes, key=lambda a: a.id):
                dono = agente.consumer_id or agente.nome
                id_agente = no("agente", (equipe.nome, dono), str(agente.id), agente.nome, agente.id,
                               consumer=agente.consumer_id)
                aresta(id_equipe, id_agente, "tem", "db:agente_classe")
                for objetivo in sorted(agente.objetivos, key=lambda o: o.id):
                    id_objetivo = no("objetivo", (equipe.nome, dono, objetivo.nome), str(objetivo.id),
                                     objetivo.nome, objetivo.id, modo=objetivo.modo)
                    aresta(id_agente, id_objetivo, "persegue", "db:objetivo")
                    for regra in objetivo.comandos_regras:
                        comandos_vistos[regra.comando.id] = regra.comando
                        aresta(id_objetivo, tool(regra.comando), regra.participacao, "db:objetivo_comando",
                               obrigatorio=bool(getattr(regra, "obrigatorio", False)) or None)
                    perfil_pasta = objetivo.perfil_contexto or objetivo.nome
                    pasta = f"{agente.consumer_id}/{perfil_pasta}"
                    if agente.consumer_id and raiz is not None:
                        if (raiz / "context" / pasta).is_dir():
                            aresta(id_objetivo, no("contexto", (agente.consumer_id, perfil_pasta), pasta, pasta),
                                   "le_contexto", f"context/{pasta}/")
                        else:
                            unknowns.add("CONTEXTO_AUSENTE",
                                         f"contexto de {pasta} não está em context/ (outro adaptador ou ausente)")
                    perfil = objetivo.perfil_papel
                    if perfil is not None:
                        id_perfil = no("perfil", (perfil.nome,), perfil.nome, perfil.nome, perfil.id)
                        aresta(id_objetivo, id_perfil, "segue_papel", "db:objetivo.perfil_papel_id")
                        for toolkit in perfil.toolkits:
                            aresta(id_perfil, toolkit_no(toolkit), "usa", "db:perfil_papel_toolkit")
                        for invariante in perfil.invariantes:
                            aresta(id_perfil, invariante_no(invariante), "sujeita_a", "db:perfil_papel_invariante")
                        if perfil.fluxo_id:
                            arquivo = f"fluxos/{perfil.fluxo_id}.yaml"
                            if raiz is not None and (raiz / arquivo).is_file():
                                aresta(id_perfil, no("fluxo", (perfil.fluxo_id,), perfil.fluxo_id, perfil.fluxo_id),
                                       "ancora_por", "db:perfil_papel.fluxo_id")
                            else:
                                unknowns.add("FLUXO_AUSENTE",
                                             f"fluxo {perfil.fluxo_id} citado pelo perfil {perfil.nome} sem {arquivo}")

        for toolkit in sessao.scalars(select(ToolkitRecord).order_by(ToolkitRecord.nome)):
            if equipe_id is not None and toolkit.id not in toolkits_vistos:
                continue
            id_toolkit = toolkit_no(toolkit)
            for fonte in toolkit.fontes:
                aresta(id_toolkit, no("fonte", (fonte.nome,), fonte.nome, fonte.nome, fonte.id,
                                      tipo_fonte=fonte.tipo, estado=fonte.estado), "agrupa", "db:toolkit_fonte")
            for invariante in toolkit.invariantes:
                aresta(id_toolkit, invariante_no(invariante), "sujeita_a", "db:toolkit_invariante")
        fontes = {f.id: f for f in sessao.scalars(select(Fonte))}
        for comando in comandos_vistos.values():
            if comando.fonte_id in fontes:
                fonte = fontes[comando.fonte_id]
                aresta(no("fonte", (fonte.nome,), fonte.nome, fonte.nome, fonte.id, tipo_fonte=fonte.tipo,
                          estado=fonte.estado), tool(comando), "fornece", "db:comando.fonte_id")
        for ligacao in sessao.scalars(select(LigacaoCapacidade).order_by(LigacaoCapacidade.capacidade)):
            if equipe_id is not None and ligacao.comando_id not in comandos_vistos:
                continue
            aresta(no("capacidade", (ligacao.capacidade,), ligacao.capacidade, ligacao.capacidade, ligacao.id),
                   tool(ligacao.comando), "cumprida_por", "db:ligacao_capacidade")
        ids = set(comandos_vistos)
        for relacao in sessao.scalars(select(Relacao).order_by(Relacao.id)):
            if relacao.origem_id in ids and relacao.destino_id in ids:
                aresta(tool(relacao.origem), tool(relacao.destino), str(relacao.tipo), "db:relacao")

    if sessao is None:
        if equipe_id is not None:
            raise LookupError(f"Equipe id={equipe_id} inexistente (o projeto não tem banco local)")
        unknowns.add("BANCO_AUSENTE", DETALHE_BANCO_AUSENTE)
    else:
        antes = (dict(nos), list(arestas))
        try:
            do_banco()
        except SQLAlchemyError:
            nos.clear()
            arestas.clear()
            nos.update(antes[0])
            arestas.extend(antes[1])
            unknowns.add("BANCO_ILEGIVEL", DETALHE_BANCO_ILEGIVEL)
    if raiz is not None and (raiz / "skills").is_dir():
        for pasta in sorted(p for p in (raiz / "skills").iterdir() if (p / "SKILL.md").is_file()):
            no("skill", (pasta.name,), pasta.name, pasta.name)  # sem registro de uso: nó sem aresta

    ordem = sorted(nos.values(), key=lambda n: (PRIORIDADE.index(n["tipo"]), n["id"]))
    truncado = len(ordem) > max_nos
    mantidos = {n["id"] for n in ordem[:max_nos]}
    vistas: set[tuple] = set()
    finais = []
    for item in arestas:
        chave = (item["de"], item["para"], item["relacao"], item["origin"])
        if item["de"] in mantidos and item["para"] in mantidos and chave not in vistas:
            vistas.add(chave)
            finais.append(item)
    return {
        "formato": FORMATOS[formato], "nodes": [n for n in ordem if n["id"] in mantidos],
        "edges": sorted(finais, key=lambda a: (a["de"], a["para"], a["relacao"])),
        "unknowns": unknowns.v2() if v2 else unknowns.v1(), "maxNodes": max_nos, "truncated": truncado,
    }
