"""Snapshot congelado de um chat: digests por componente e um digest geral (S8a)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.ancoragem import relacoes_fluxo
from langchain_seif.canonico import digest_json as _sha
from langchain_seif.canonico import digest_pasta as _digest_pasta
from langchain_seif.models import AgenteClasse, Equipe, LigacaoCapacidade
from langchain_seif.policy import digest_policy
from langchain_seif.services import composicao
from langchain_seif.services.perfis import politica_do_objetivo


def digest_pasta(raiz: Path, nome: str) -> str:
    return _digest_pasta(Path(raiz) / nome)


def digest_arquivo_opcional(arquivo: Path) -> str:
    if arquivo.is_file():
        return "sha256:" + hashlib.sha256(arquivo.read_bytes()).hexdigest()
    return _sha(None)


def _linhas_do_banco(
    sessao: Session,
    equipe: Equipe,
    agentes: list[AgenteClasse],
    objetivo: str,
    adaptadores: dict[str, Any],
) -> Any:
    equipe_linha: list[Any] = [equipe.id, equipe.nome, adaptadores]
    if equipe.ctx_caminho:
        equipe_linha.append(equipe.ctx_caminho)
    linhas: list[Any] = [{
        "equipe": equipe_linha,
        "invariantes": sorted((i.codigo, i.regras) for i in equipe.invariantes),
        "ligacoes": sorted(
            (lig.capacidade, lig.comando.nome_tool or lig.comando.nome)
            for lig in sessao.scalars(select(LigacaoCapacidade))
        ),
    }]
    for agente in agentes:
        alvo = next(o for o in agente.objetivos if o.nome == objetivo)
        comandos = composicao.resolver_comandos_do_objetivo(sessao, alvo.id)
        perfil = alvo.perfil_papel
        linhas.append({
            "agente": [agente.id, agente.nome, agente.papel, agente.modelo, agente.consumer_id,
                       agente.policy, agente.observabilidade],
            "objetivo": [alvo.nome, alvo.modo, alvo.perfil_contexto, alvo.policy],
            "perfil": None if perfil is None else [
                perfil.nome, perfil.instrucoes, perfil.fluxo_id, perfil.policy,
                sorted(t.nome for t in perfil.toolkits), sorted(i.codigo for i in perfil.invariantes),
            ],
            "comandos": sorted(
                (c.nome_tool or c.nome, c.executor, c.cli_verbo, c.liberacao, c.efeito,
                 c.efeito_classificado, c.contrato_digest, c.max_chamadas, c.aprovacao, c.obsoleto)
                for c in comandos
            ),
            "fluxo": sorted(
                (r.origem_id, r.destino_id) for r in relacoes_fluxo(sessao, comandos)
            ),
        })
    return linhas


def calcular_snapshot(
    sessao: Session, equipe: Equipe, agentes: list[AgenteClasse], objetivo: str, raiz: Path | None
) -> dict[str, Any]:
    """Digests por componente mais o digest geral (``digest``)."""
    from langchain_seif.projects import adaptadores_da_equipe

    adaptadores = adaptadores_da_equipe(raiz, equipe.adaptadores)
    componentes: dict[str, Any] = {
        "banco": _sha(_linhas_do_banco(sessao, equipe, agentes, objetivo, adaptadores)),
        "policy": {
            a.nome: digest_policy(politica_do_objetivo(
                a, next(o for o in a.objetivos if o.nome == objetivo)
            ))
            for a in agentes
        },
    }
    if raiz is not None:
        adaptador_ctx = adaptadores.get("contexto")
        ctx_externo = (equipe.ctx_caminho or "").strip() if adaptador_ctx == "seif-ctx" else ""
        ctx_config_invalido = False
        if adaptador_ctx == "seif-ctx" and not ctx_externo:
            from langchain_seif.projects import contexto_seif_ctx_configurado

            try:
                configurado = contexto_seif_ctx_configurado(raiz)
            except FileNotFoundError:
                configurado = None
            except (OSError, TypeError, ValueError):
                configurado = None
                ctx_config_invalido = True
            ctx_externo = str(configurado) if configurado is not None else ""
        if ctx_config_invalido:
            digest_ctx = _sha(None)
        elif ctx_externo:
            from langchain_seif.contexto import resolver_caminho_ctx

            try:
                alvo_ctx, _ = resolver_caminho_ctx(Path(raiz), ctx_externo, permitir_externo=True)
            except ValueError:
                digest_ctx = _sha(None)
            else:
                if alvo_ctx.is_dir() and not alvo_ctx.is_symlink():
                    visiveis = [
                        p for p in alvo_ctx.rglob("*")
                        if not any(part.startswith(".") for part in p.relative_to(alvo_ctx).parts)
                    ]
                    digest_ctx = _digest_pasta(alvo_ctx, visiveis)
                else:
                    digest_ctx = _sha(None)
                # Bind the snapshot to the selected project as well as its current bytes.
                # Two tenants can have identical files; switching the confirmed root still
                # invalidates a chat built against the previous tenant's context.
                digest_ctx = _sha([str(alvo_ctx), digest_ctx])
        else:
            digest_ctx = digest_pasta(raiz, "context")
        componentes.update({
            "context": digest_ctx,
            "fluxos": digest_pasta(raiz, "fluxos"),
            "skills": digest_pasta(raiz, "skills"),
            "liberacoes": digest_arquivo_opcional(Path(raiz) / "liberacoes.yaml"),
        })
    return {"componentes": componentes, "digest": _sha(componentes)}


def componentes_divergentes(congelado: dict[str, Any], atual: dict[str, Any]) -> list[str]:
    antes, depois = congelado.get("componentes", {}), atual.get("componentes", {})
    return sorted(k for k in {*antes, *depois} if antes.get(k) != depois.get(k))

