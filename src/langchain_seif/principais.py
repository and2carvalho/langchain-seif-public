"""Modelo declarativo e autorização de principais coordenadores.

A lista de grants deste módulo é deliberadamente separada de ``policy.py``. Policy
limita a execução de tools; este arquivo decide quais recursos um principal pode
ler ou coordenar. A configuração declarativa é a única fonte de grants, e a sua
aceitação local é um gate obrigatório.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.aceites import arquivos_sem_aceite
from langchain_seif.identidade import id_lcs, kind_do_id
from langchain_seif.models import Equipe, Principal
from langchain_seif.projects import get_project_root

ARQUIVO_PRINCIPAIS = "principais.yaml"
VERSAO_PRINCIPAIS = 1
_EFEITOS = {"leitura", "delegacao"}
_ALIASES_EFEITO = {"read": "leitura", "delegate": "delegacao", "delegar": "delegacao"}
_SEGREDOS = re.compile(r"(?:secret|senha|password|token|api[_-]?key|credential)", re.IGNORECASE)


class PrincipaisInvalido(ValueError):
    """Arquivo de principais inválido ou contendo material secreto."""


def _nome_projeto(raiz: Path) -> str:
    manifesto = raiz / "projeto.yaml"
    try:
        dados = yaml.safe_load(manifesto.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise PrincipaisInvalido(f"Não foi possível ler projeto.yaml: {exc}") from exc
    nome = dados.get("nome")
    if not isinstance(nome, str) or not nome.strip():
        raise PrincipaisInvalido("projeto.yaml precisa declarar um nome")
    return nome


def id_do_principal(nome: str, *, raiz: Path | None = None) -> str:
    raiz = raiz or get_project_root()
    if raiz is None:
        raise RuntimeError("Nenhum projeto aberto")
    if not isinstance(nome, str) or not nome.strip():
        raise ValueError("O nome do principal não pode ficar vazio")
    return id_lcs(_nome_projeto(raiz), "principal", nome.strip())


def _verificar_sem_segredos(valor: Any, caminho: str = "") -> None:
    if isinstance(valor, dict):
        for chave, item in valor.items():
            if _SEGREDOS.search(str(chave)):
                raise PrincipaisInvalido(f"principais.yaml não pode conter segredo em {caminho}{chave}")
            _verificar_sem_segredos(item, f"{caminho}{chave}.")
    elif isinstance(valor, list):
        for indice, item in enumerate(valor):
            _verificar_sem_segredos(item, f"{caminho}{indice}.")


def _efeitos(valor: Any) -> list[str]:
    if not isinstance(valor, list) or not valor:
        raise PrincipaisInvalido("Cada grant precisa de pelo menos um efeito")
    resultado: list[str] = []
    for efeito in valor:
        normalizado = _ALIASES_EFEITO.get(str(efeito), str(efeito))
        if normalizado not in _EFEITOS:
            raise PrincipaisInvalido(f"Efeito de grant inválido: {efeito!r}")
        if normalizado not in resultado:
            resultado.append(normalizado)
    return sorted(resultado)


def _grant(item: Any, tipo: str | None = None) -> dict[str, Any]:
    if isinstance(item, str):
        item = {"id": item, "efeitos": ["leitura"]}
    if not isinstance(item, dict):
        raise PrincipaisInvalido("Grant deve ser um objeto")
    recurso = item.get("id", item.get("recurso"))
    if not isinstance(recurso, str) or not recurso.startswith("lcs:"):
        raise PrincipaisInvalido("Grant precisa de um id lcs:")
    grant_tipo = tipo or kind_do_id(recurso)
    tipo_id = kind_do_id(recurso)
    if grant_tipo not in {"team", "agent"} or tipo_id != grant_tipo:
        raise PrincipaisInvalido(f"Grant de principal só pode apontar para equipe ou agente do tipo declarado: {recurso}")
    return {"id": recurso, "tipo": grant_tipo, "efeitos": _efeitos(item.get("efeitos", item.get("effects")))}


def _grants(item: dict[str, Any]) -> list[dict[str, Any]]:
    declarados = item.get("grants") or item.get("escopo") or {}
    resultado: list[dict[str, Any]] = []
    if isinstance(declarados, dict):
        for tipo, itens in (("team", declarados.get("equipes", declarados.get("teams", []))),
                            ("agent", declarados.get("agentes", declarados.get("agents", [])))):
            if not isinstance(itens, list):
                raise PrincipaisInvalido(f"{tipo}: grants deve ser uma lista")
            resultado.extend(_grant(grant, tipo) for grant in itens)
    elif isinstance(declarados, list):
        resultado.extend(_grant(grant) for grant in declarados)
    else:
        raise PrincipaisInvalido("grants deve ser objeto ou lista")
    # Aceita também a forma curta por principal, mantendo a distinção explícita.
    for tipo, chave in (("team", "equipes"), ("agent", "agentes")):
        if chave in item:
            itens = item[chave]
            if not isinstance(itens, list):
                raise PrincipaisInvalido(f"{chave} deve ser uma lista")
            resultado.extend(_grant(grant, tipo) for grant in itens)
    vistos: set[str] = set()
    unicos: list[dict[str, Any]] = []
    for grant in resultado:
        if grant["id"] in vistos:
            raise PrincipaisInvalido(f"Grant duplicado: {grant['id']}")
        vistos.add(grant["id"])
        unicos.append(grant)
    return unicos


def ler_configuracao(raiz: Path | None = None) -> dict[str, Any]:
    raiz = (raiz or get_project_root())
    if raiz is None:
        raise RuntimeError("Nenhum projeto aberto")
    arquivo = raiz / ARQUIVO_PRINCIPAIS
    if not arquivo.is_file():
        return {"versao": VERSAO_PRINCIPAIS, "principais": []}
    try:
        bruto = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise PrincipaisInvalido(f"Não foi possível ler {ARQUIVO_PRINCIPAIS}: {exc}") from exc
    if not isinstance(bruto, dict) or bruto.get("versao", VERSAO_PRINCIPAIS) != VERSAO_PRINCIPAIS:
        raise PrincipaisInvalido(f"{ARQUIVO_PRINCIPAIS} deve declarar versao: {VERSAO_PRINCIPAIS}")
    _verificar_sem_segredos(bruto)
    itens = bruto.get("principais", [])
    if isinstance(itens, dict):
        itens = [{"id": chave, **(valor or {})} for chave, valor in itens.items()]
    if not isinstance(itens, list):
        raise PrincipaisInvalido("principais deve ser uma lista")
    normalizados: list[dict[str, Any]] = []
    vistos: set[str] = set()
    projeto = _nome_projeto(raiz)
    for item in itens:
        if not isinstance(item, dict):
            raise PrincipaisInvalido("Cada principal deve ser um objeto")
        nome = item.get("nome")
        identificador = item.get("id") or (id_lcs(projeto, "principal", nome) if isinstance(nome, str) else None)
        if not isinstance(nome, str) or not nome.strip() or not isinstance(identificador, str):
            raise PrincipaisInvalido("Principal precisa de nome e id")
        esperado = id_lcs(projeto, "principal", nome.strip())
        if identificador != esperado:
            raise PrincipaisInvalido(f"id do principal não corresponde ao nome: esperado {esperado}")
        if identificador in vistos:
            raise PrincipaisInvalido(f"Principal duplicado: {identificador}")
        vistos.add(identificador)
        grants = _grants(item)
        normalizados.append({
            "id": identificador, "nome": nome.strip(), "tipo": "coordenador",
            "objetivo": str(item.get("objetivo", "")), "modelo": str(item.get("modelo", "")),
            "perfil_papel_id": item.get("perfil_papel_id"),
            "policy": item.get("policy") or {}, "skills": item.get("skills") or [], "grants": grants,
        })
    return {"versao": VERSAO_PRINCIPAIS, "principais": normalizados}


def escrever_configuracao(raiz: Path, configuracao: dict[str, Any]) -> None:
    _verificar_sem_segredos(configuracao)
    destino = raiz / ARQUIVO_PRINCIPAIS
    destino.write_text(yaml.safe_dump(configuracao, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _entrada(principal: Principal, grants: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": principal.id, "nome": principal.nome, "tipo": "coordenador",
        "objetivo": principal.objetivo, "modelo": principal.modelo,
        "perfil_papel_id": principal.perfil_papel_id,
        "policy": principal.policy or {}, "skills": principal.skills or [],
        "grants": {"equipes": [g for g in grants if g["tipo"] == "team"],
                    "agentes": [g for g in grants if g["tipo"] == "agent"]},
    }


def criar_principal(sessao: Session, *, raiz: Path, nome: str, modelo: str,
                    objetivo: str = "", perfil_papel_id: int | None = None,
                    policy: dict[str, Any] | None = None, skills: list[str] | None = None,
                    grants: list[dict[str, Any]] | None = None) -> Principal:
    identificador = id_do_principal(nome, raiz=raiz)
    existentes = ler_configuracao(raiz)
    if any(item["id"] == identificador for item in existentes["principais"]):
        raise ValueError(f"Principal '{nome}' já existe")
    principal = Principal(id=identificador, nome=nome.strip(), objetivo=objetivo, modelo=modelo,
                          perfil_papel_id=perfil_papel_id, policy=policy or {}, skills=skills or [])
    novos = _entrada(principal, [_grant(g) for g in (grants or [])])
    existentes["principais"].append(novos)
    escrever_configuracao(raiz, existentes)
    return Principal(id=identificador, nome=nome.strip(), objetivo=objetivo, modelo=modelo,
                     perfil_papel_id=perfil_papel_id, policy=policy or {}, skills=skills or [])


def _config_principal(raiz: Path, principal_id: str) -> dict[str, Any]:
    configuracao = ler_configuracao(raiz)
    try:
        return next(item for item in configuracao["principais"] if item["id"] == principal_id)
    except StopIteration as exc:
        raise LookupError(f"Principal '{principal_id}' inexistente na configuração") from exc


def principal_da_configuracao(raiz: Path, principal_id: str) -> Principal:
    item = _config_principal(raiz, principal_id)
    return Principal(id=item["id"], nome=item["nome"], tipo="coordenador",
                     objetivo=item.get("objetivo", ""), modelo=item.get("modelo", ""),
                     perfil_papel_id=item.get("perfil_papel_id"), policy=item.get("policy") or {},
                     skills=item.get("skills") or [])


def grants_do_principal(raiz: Path, principal_id: str) -> list[dict[str, Any]]:
    return list(_config_principal(raiz, principal_id).get("grants", []))


def recursos_do_catalogo(sessao: Session, raiz: Path) -> dict[str, dict[str, Any]]:
    projeto = _nome_projeto(raiz)
    recursos: dict[str, dict[str, Any]] = {}
    for equipe in sessao.scalars(select(Equipe).order_by(Equipe.id)):
        equipe_id = id_lcs(projeto, "equipe", equipe.nome)
        recursos[equipe_id] = {"id": equipe_id, "tipo": "team", "db_id": equipe.id, "nome": equipe.nome}
        for agente in equipe.agentes:
            dono = agente.consumer_id or agente.nome
            agente_id = id_lcs(projeto, "agente", equipe.nome, dono)
            recursos[agente_id] = {"id": agente_id, "tipo": "agent", "db_id": agente.id,
                                   "nome": agente.nome, "equipe_id": equipe.id}
    return recursos


def resolver_escopo(sessao: Session, principal_id: str, *, solicitados: list[dict[str, Any]] | None = None,
                    raiz: Path | None = None) -> dict[str, Any]:
    raiz = raiz or get_project_root()
    if raiz is None:
        raise RuntimeError("Nenhum projeto aberto")
    configuracao = ler_configuracao(raiz)
    principal = next((p for p in configuracao["principais"] if p["id"] == principal_id), None)
    if principal is None:
        raise LookupError(f"Principal '{principal_id}' inexistente")
    grants = grants_do_principal(raiz, principal_id)
    solicitado = [_grant(item) for item in solicitados] if solicitados is not None else grants
    por_id = {grant["id"]: grant for grant in grants}
    recursos = recursos_do_catalogo(sessao, raiz)
    pendente = ARQUIVO_PRINCIPAIS in arquivos_sem_aceite(raiz, sessao)
    decisoes: list[dict[str, Any]] = []
    for pedido in solicitado:
        grant = por_id.get(pedido["id"])
        if grant is None:
            decisoes.append({**pedido, "status": "denied", "origem": "principais.yaml:grant_ausente",
                             "motivo": "O recurso não está explicitamente concedido."})
        elif pendente:
            decisoes.append({**grant, "status": "unavailable", "origem": "principais.yaml:aceite_pendente",
                             "motivo": "O aceite local de principais.yaml está pendente."})
        elif set(pedido["efeitos"]) - set(grant["efeitos"]):
            decisoes.append({**grant, "status": "denied", "origem": "principais.yaml:efeito_ausente",
                             "motivo": "O grant existe, mas não autoriza todos os efeitos solicitados."})
        elif grant["id"] not in recursos:
            decisoes.append({**grant, "status": "unavailable", "origem": "catalogo:recurso_indisponivel",
                             "motivo": "O recurso não está disponível no catálogo deste projeto."})
        else:
            decisoes.append({**grant, "status": "allowed", "origem": "principais.yaml:grant_explicito"})
    return {
        "principal_id": principal_id, "solicitado": solicitado,
        "autorizado": [d for d in decisoes if d["status"] == "allowed"],
        "indisponivel": [d for d in decisoes if d["status"] == "unavailable"],
        "negado": [d for d in decisoes if d["status"] == "denied"],
        "decisoes": decisoes, "aceite_pendente": pendente,
        "comando_de_aceite": (f'langchain-seif projeto aceitar --arquivo {ARQUIVO_PRINCIPAIS} --motivo "<motivo>"'
                               if pendente else None),
    }


def autorizar(sessao: Session, principal_id: str, recurso_id: str, efeito: str, *, raiz: Path | None = None) -> dict[str, Any]:
    efeito = _ALIASES_EFEITO.get(efeito, efeito)
    if efeito not in _EFEITOS:
        raise ValueError(f"Efeito inválido: {efeito}")
    escopo = resolver_escopo(sessao, principal_id, solicitados=[{"id": recurso_id, "efeitos": [efeito]}], raiz=raiz)
    decisao = escopo["decisoes"][0]
    if decisao["status"] == "allowed" and efeito not in decisao["efeitos"]:
        decisao = {**decisao, "status": "denied", "origem": "principais.yaml:efeito_ausente",
                   "motivo": "O grant existe, mas não autoriza este efeito."}
    return decisao
