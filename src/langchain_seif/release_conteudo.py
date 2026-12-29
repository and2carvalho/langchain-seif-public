"""Conteúdo da equipe dentro de um release (``equipe.json``), nos dois sentidos (S9a).

``serializar_equipe`` lê o banco do estúdio e produz um documento canônico, sem ids do
banco, sem segredos e sem caminhos absolutos; ``materializar_equipe`` o recria num banco
efêmero, para o runtime montar o agente com o mesmo código (e o mesmo contrato de
execução) do estúdio. Só entram tools liberadas e classificadas.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.models import (
    AgenteClasse,
    Categoria,
    Comando,
    Equipe,
    Fonte,
    Invariante,
    LigacaoCapacidade,
    Objetivo,
    ObjetivoComando,
    PerfilPapel,
    Relacao,
    equipe_comando,
    equipe_invariante,
)

VERSAO = 1
CAMPOS_COMANDO = (
    "nome", "nome_tool", "executor", "cli_verbo", "liberacao", "efeito_classificado", "obsoleto",
    "aprovacao", "saida_nao_confiavel", "contrato_digest", "input_schema", "annotations", "descricao",
    "flags", "efeito", "max_chamadas", "max_chamadas_thread", "retry_max", "idempotencia",
    "timeout_ms", "pago", "esqueleto", "engine", "local",
)
CAMPOS_FONTE = ("nome", "tipo", "transporte", "binario", "comando", "args", "url", "config", "confianca", "estado", "env_refs")


class ConteudoInvalido(ValueError):
    pass


def _nome(comando: Comando) -> str:
    return comando.nome_tool or comando.nome


def serializar_equipe(
    sessao: Session, equipe: Equipe, comandos: list[Comando], ligacoes: list[LigacaoCapacidade]
) -> dict[str, Any]:
    """Documento canônico da equipe com os ``comandos`` do release (todos liberados)."""
    nomes = {_nome(c) for c in comandos}
    por_id = {c.id: c for c in comandos}
    fontes = sorted({c.fonte.nome: c.fonte for c in comandos if c.fonte is not None}.items())
    relacoes = sessao.scalars(select(Relacao).where(
        Relacao.origem_id.in_(por_id), Relacao.destino_id.in_(por_id),
        Relacao.tipo.in_(("fluxo", "contem", "depende", "complementa", "substitui")),
    ))
    perfis: dict[str, PerfilPapel] = {}
    agentes = []
    for agente in sorted(equipe.agentes, key=lambda a: a.nome):
        objetivos = []
        for objetivo in sorted(agente.objetivos, key=lambda o: o.nome):
            if objetivo.perfil_papel is not None:
                perfis[objetivo.perfil_papel.nome] = objetivo.perfil_papel
            objetivos.append({
                "nome": objetivo.nome, "modo": objetivo.modo, "perfil_contexto": objetivo.perfil_contexto,
                "policy": objetivo.policy,
                "perfil": objetivo.perfil_papel.nome if objetivo.perfil_papel else None,
                "regras": sorted(
                    ({"tool": _nome(r.comando), "participacao": r.participacao, "obrigatorio": r.obrigatorio}
                     for r in objetivo.comandos_regras if _nome(r.comando) in nomes),
                    key=lambda r: (r["tool"], r["participacao"]),
                ),
            })
        agentes.append({
            "nome": agente.nome, "papel": agente.papel, "modelo": agente.modelo,
            "consumer_id": agente.consumer_id, "policy": agente.policy,
            "observabilidade": agente.observabilidade, "objetivos": objetivos,
        })
    invariantes = {i.codigo: i for i in equipe.invariantes}
    for perfil in perfis.values():
        invariantes.update({i.codigo: i for i in perfil.invariantes})
    return {
        "versao": VERSAO,
        "equipe": {"nome": equipe.nome, "descricao": equipe.descricao,
                   "adaptadores": equipe.adaptadores, "vocabulario": equipe.vocabulario},
        "fontes": [{campo: getattr(f, campo) for campo in CAMPOS_FONTE} for _, f in fontes],
        "comandos": sorted(
            ({**{campo: getattr(c, campo) for campo in CAMPOS_COMANDO},
              "fonte": c.fonte.nome if c.fonte else None,
              "categoria": [c.categoria.nome, c.categoria.super_grupo]} for c in comandos),
            key=lambda c: c["nome_tool"] or c["nome"],
        ),
        "relacoes": sorted(
            ({"origem": _nome(r.origem), "destino": _nome(r.destino), "tipo": r.tipo} for r in relacoes),
            key=lambda r: (r["origem"], r["destino"], r["tipo"]),
        ),
        "invariantes": [
            {"codigo": i.codigo, "enunciado": i.enunciado, "status": i.status, "regras": i.regras,
             "da_equipe": codigo in {x.codigo for x in equipe.invariantes}}
            for codigo, i in sorted(invariantes.items())
        ],
        "perfis": [
            {"nome": p.nome, "instrucoes": p.instrucoes, "fluxo_id": p.fluxo_id, "policy": p.policy,
             "invariantes": sorted(i.codigo for i in p.invariantes)}
            for _, p in sorted(perfis.items())
        ],
        "ligacoes": sorted(
            ({"capacidade": lig.capacidade, "tool": _nome(lig.comando)} for lig in ligacoes),
            key=lambda lig: lig["capacidade"],
        ),
        "agentes": agentes,
    }


def materializar_equipe(sessao: Session, documento: dict[str, Any]) -> Equipe:
    """Recria a equipe do release num banco vazio; recusa tool não liberada."""
    if documento.get("versao") != VERSAO:
        raise ConteudoInvalido("equipe.json de versão desconhecida")
    fontes: dict[str, Fonte] = {}
    for dado in documento.get("fontes", []):
        fontes[dado["nome"]] = Fonte(**{c: dado[c] for c in CAMPOS_FONTE})
        sessao.add(fontes[dado["nome"]])
    categorias: dict[tuple[str, str], Categoria] = {}
    comandos: dict[str, Comando] = {}
    for dado in documento.get("comandos", []):
        if dado["liberacao"] != "liberado" or not dado["efeito_classificado"] or dado["obsoleto"]:
            raise ConteudoInvalido(f"tool não liberada no release: {dado['nome_tool'] or dado['nome']}")
        chave = tuple(dado["categoria"])
        if chave not in categorias:
            categorias[chave] = Categoria(nome=chave[0], super_grupo=chave[1])
            sessao.add(categorias[chave])
        sessao.flush()
        comando = Comando(
            **{c: dado[c] for c in CAMPOS_COMANDO}, categoria_id=categorias[chave].id,
            fonte_id=fontes[dado["fonte"]].id if dado.get("fonte") else None,
        )
        sessao.add(comando)
        comandos[dado["nome_tool"] or dado["nome"]] = comando
    info = documento["equipe"]
    equipe = Equipe(nome=info["nome"], descricao=info.get("descricao", ""),
                    adaptadores=info.get("adaptadores") or {}, vocabulario=info.get("vocabulario") or {})
    sessao.add(equipe)
    sessao.flush()
    for comando in comandos.values():
        sessao.execute(equipe_comando.insert().values(equipe_id=equipe.id, comando_id=comando.id))
    for rel in documento.get("relacoes", []):
        sessao.add(Relacao(origem_id=comandos[rel["origem"]].id, destino_id=comandos[rel["destino"]].id,
                           tipo=rel["tipo"]))
    invariantes: dict[str, Invariante] = {}
    for dado in documento.get("invariantes", []):
        invariantes[dado["codigo"]] = Invariante(
            codigo=dado["codigo"], enunciado=dado["enunciado"], status=dado["status"], regras=dado["regras"]
        )
        sessao.add(invariantes[dado["codigo"]])
    sessao.flush()
    for dado in documento.get("invariantes", []):
        if dado.get("da_equipe"):
            sessao.execute(equipe_invariante.insert().values(
                equipe_id=equipe.id, invariante_id=invariantes[dado["codigo"]].id))
    perfis: dict[str, PerfilPapel] = {}
    for dado in documento.get("perfis", []):
        perfil = PerfilPapel(nome=dado["nome"], instrucoes=dado["instrucoes"], fluxo_id=dado["fluxo_id"],
                             policy=dado["policy"])
        perfil.invariantes = [invariantes[c] for c in dado["invariantes"]]
        sessao.add(perfil)
        perfis[dado["nome"]] = perfil
    for dado in documento.get("ligacoes", []):
        if dado["tool"] not in comandos:
            raise ConteudoInvalido(f"ligação para tool fora do release: {dado['tool']}")
        sessao.add(LigacaoCapacidade(capacidade=dado["capacidade"], comando=comandos[dado["tool"]]))
    sessao.flush()
    for dado in documento.get("agentes", []):
        agente = AgenteClasse(
            equipe_id=equipe.id, nome=dado["nome"], papel=dado["papel"], modelo=dado["modelo"],
            consumer_id=dado["consumer_id"], policy=dado["policy"], observabilidade=dado["observabilidade"],
        )
        sessao.add(agente)
        sessao.flush()
        for obj in dado["objetivos"]:
            objetivo = Objetivo(
                agente_id=agente.id, nome=obj["nome"], modo=obj["modo"], perfil_contexto=obj["perfil_contexto"],
                policy=obj["policy"], perfil_papel=perfis.get(obj["perfil"]) if obj["perfil"] else None,
            )
            sessao.add(objetivo)
            sessao.flush()
            for regra in obj["regras"]:
                sessao.add(ObjetivoComando(
                    objetivo_id=objetivo.id, comando_id=comandos[regra["tool"]].id,
                    participacao=regra["participacao"], obrigatorio=regra["obrigatorio"],
                ))
    sessao.commit()
    return equipe
