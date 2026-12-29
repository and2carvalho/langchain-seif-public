"""Sessão executável de um principal coordenador, sem equipe fictícia."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from sqlalchemy.orm import Session

from langchain_seif.canonico import digest_json
from langchain_seif.execucao import gravar_registro, montar_registro
from langchain_seif.graph import AgenteSeif, construir_agente_principal
from langchain_seif.models import Principal
from langchain_seif.principais import (
    principal_da_configuracao,
    resolver_escopo,
)
from langchain_seif.projects import get_project_root
from langchain_seif.security import emitir_token_coordenador


@dataclass
class SessaoCoordenador:
    sessao_id: str
    principal_id: str
    token: str
    raiz: Path
    modelo_efetivo: str
    tools_efetivas: list[str]
    configuracao_digest: str
    provedores: Any = None
    grafo: AgenteSeif | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def metadata(self) -> dict[str, Any]:
        return {
            "sessao_id": self.sessao_id,
            "principal_id": self.principal_id,
            "modelo_efetivo": self.modelo_efetivo,
            "tools_efetivas": list(self.tools_efetivas),
            "configuracao_digest": self.configuracao_digest,
        }


_SESSOES: dict[str, SessaoCoordenador] = {}
_SESSOES_LOCK = threading.RLock()


def _configuracao(principal: Principal, escopo: dict[str, Any]) -> dict[str, Any]:
    return {
        "principal": {
            "id": principal.id, "tipo": principal.tipo, "nome": principal.nome,
            "objetivo": principal.objetivo, "modelo": principal.modelo,
            "perfil_papel_id": principal.perfil_papel_id, "policy": principal.policy,
            "skills": principal.skills,
        },
        "escopo": {
            "autorizado": escopo.get("autorizado", []),
            "indisponivel": escopo.get("indisponivel", []),
            "negado": escopo.get("negado", []),
        },
    }


def descrever_principal(sessao: Session, principal_id: str, *, raiz: Path | None = None) -> dict[str, Any]:
    raiz = (raiz or get_project_root())
    if raiz is None:
        raise RuntimeError("Nenhum projeto aberto")
    principal = principal_da_configuracao(raiz, principal_id)
    escopo = resolver_escopo(sessao, principal_id, raiz=raiz)
    descricao = _configuracao(principal, escopo)
    # A listagem de ferramentas é derivada somente do escopo autorizado e da policy.
    # O grafo efetivo confirma a lista quando a sessão recebe a primeira mensagem.
    ferramentas: set[str] = set()
    from langchain_seif.principais import recursos_do_catalogo

    catalogo = recursos_do_catalogo(sessao, raiz)
    for item in escopo["autorizado"]:
        recurso = catalogo.get(item["id"])
        if not recurso:
            continue
        if recurso["tipo"] == "team":
            equipe = sessao.get(__import__("langchain_seif.models", fromlist=["Equipe"]).Equipe, recurso["db_id"])
            comandos = equipe.comandos if equipe else []
        else:
            agente = sessao.get(__import__("langchain_seif.models", fromlist=["AgenteClasse"]).AgenteClasse, recurso["db_id"])
            comandos = agente.equipe.comandos if agente else []
        ferramentas.update(
            c.nome_tool or c.nome for c in comandos
            if c.liberacao == "liberado" and c.efeito_classificado and not c.obsoleto
        )
    descricao["tools_efetivas"] = sorted(ferramentas)
    descricao["modelo_efetivo"] = principal.modelo
    descricao["configuracao_digest"] = digest_json(descricao)
    return descricao


def abrir_sessao_coordenador(
    sessao: Session, principal_id: str, *, raiz: Path | None = None,
    model_factory: Callable[[Any], Any] | None = None,
    provedores: Any = None,
) -> SessaoCoordenador:
    raiz = (raiz or get_project_root())
    if raiz is None:
        raise RuntimeError("Nenhum projeto aberto")
    descricao = descrever_principal(sessao, principal_id, raiz=raiz)
    sessao_id, token = emitir_token_coordenador(principal_id)
    estado = SessaoCoordenador(
        sessao_id=sessao_id, principal_id=principal_id, token=token, raiz=raiz,
        modelo_efetivo=descricao["modelo_efetivo"], tools_efetivas=descricao["tools_efetivas"],
        configuracao_digest=descricao["configuracao_digest"],
        provedores=provedores,
        lock=threading.Lock(),
    )
    # A compilação pode depender de credenciais do modelo. A configuração descoberta
    # permanece disponível e o cold start será compilado antes da primeira mensagem.
    if model_factory is not None:
        estado.grafo = construir_agente_principal(
            principal_id, sessao=sessao, raiz=raiz, model_factory=model_factory,
            provedores=provedores,
        )
        estado.modelo_efetivo = estado.grafo.modelo_efetivo or estado.modelo_efetivo
        estado.tools_efetivas = list(estado.grafo.tools)
    with _SESSOES_LOCK:
        _SESSOES[sessao_id] = estado
    return estado


def _obter(sessao_id: str, principal_id: str, token: str | None = None) -> SessaoCoordenador:
    with _SESSOES_LOCK:
        estado = _SESSOES.get(sessao_id)
    if estado is None or estado.principal_id != principal_id or (token is not None and estado.token != token):
        raise PermissionError("Sessão do coordenador inexistente ou fora do escopo")
    return estado


def enviar_mensagem_coordenador(
    sessao: Session, sessao_id: str, principal_id: str, texto: str, *, token: str | None = None,
    model_factory: Callable[[Any], Any] | None = None,
    provedores: Any = None,
) -> dict[str, Any]:
    if not texto.strip():
        raise ValueError("Mensagem vazia")
    estado = _obter(sessao_id, principal_id, token)
    raiz = estado.raiz
    with estado.lock:
        if estado.grafo is None:
            estado.grafo = construir_agente_principal(
                principal_id, sessao=sessao, raiz=raiz, model_factory=model_factory,
                provedores=provedores if provedores is not None else estado.provedores,
            )
            estado.modelo_efetivo = estado.grafo.modelo_efetivo or estado.modelo_efetivo
            estado.tools_efetivas = list(estado.grafo.tools)
        resultado = estado.grafo.invoke(
            {"inputs": {"input": texto}},
            config=RunnableConfig(configurable={"thread_id": estado.sessao_id}),
        )
        mensagens = resultado.get("messages") or []
        resposta = next((str(getattr(m, "content", "")) for m in reversed(mensagens)
                         if getattr(m, "type", "") == "ai"), "")
        ref = resultado.get("context_ref") or {}
        extensao = {
            "principal_id": principal_id,
            "sessao_id": estado.sessao_id,
            "modelo_efetivo": estado.modelo_efetivo,
            "tools_efetivas": list(estado.tools_efetivas),
            "contexto": {
                "status": ref.get("status"),
                "digest": (ref.get("espacial") or {}).get("delivery_digest"),
                "unknowns": resultadounknowns(resultado),
                "fontes": [f.get("caminho") for f in ref.get("fontes", []) if f.get("caminho")],
            },
        }
        registro = montar_registro(
            execucao_id=estado.sessao_id,
            mensagens=mensagens,
            tools={nome: {"contrato_digest": None, "pin": None} for nome in estado.tools_efetivas},
            policy_digest=estado.grafo.policy_digest,
            snapshot_digest=estado.configuracao_digest,
            resultado=resposta or None,
            extensoes={"x-coordenador": extensao},
        )
        try:
            gravar_registro(registro, raiz)
        except OSError:
            pass
        return {
            "sessao_id": estado.sessao_id, "principal_id": principal_id, "resposta": resposta,
            "modelo_efetivo": estado.modelo_efetivo, "tools_efetivas": list(estado.tools_efetivas),
            "context_ref": ref, "unknowns": resultadounknowns(resultado),
            "execucao_id": estado.sessao_id,
        }


def resultadounknowns(resultado: dict[str, Any]) -> list[str]:
    return [str(item) for item in (resultado.get("unknowns") or [])]


def encerrar_sessao_coordenador(sessao_id: str) -> None:
    with _SESSOES_LOCK:
        _SESSOES.pop(sessao_id, None)
