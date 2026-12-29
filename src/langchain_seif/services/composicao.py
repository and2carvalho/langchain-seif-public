"""Serviço de composição de agentes, objetivos, capacidades, invariantes e regras (S5).

Implementa as regras de serviço do modelo de dados:
- Regra 1: todo comando em ``objetivo_comando`` com ``include`` pertence a ``equipe_comando``.
- Regra 3: ``policy_efetiva`` apenas estreita (``agente ∩ objetivo``).
- Regra 4: ``efeito='write'`` sempre exige aprovação e nenhuma policy remove isso.
- Regra 6: grupo personalizado expande-se em regras deduplicadas.
- Regra 7: dois comandos ligados por ``substitui`` não coexistem como ``include``.
- Regra 8: ``artefato_ref`` com digest diferente do disco é sinalizado como desatualizado.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from langchain_seif.capacidades import validar_verificacao
from langchain_seif.contexto import ID_MOTOR
from langchain_seif.langchain_tools import comando_pode_executar
from langchain_seif.models import (
    AgenteCapacidade,
    AgenteClasse,
    ArtefatoRef,
    BuildRef,
    Capacidade,
    Comando,
    GrupoPersonalizado,
    Invariante,
    Objetivo,
    ObjetivoComando,
    Relacao,
    equipe_comando,
    equipe_invariante,
)
from langchain_seif.policy import (
    Observabilidade,
    Policy,
    validar_regras_invariante,
)
from langchain_seif.services.catalogo import NaoEncontrado, ServicoError, obter_equipe
from langchain_seif.services.perfis import politica_do_objetivo

# ---------------------------------------------------------------------------
# Regra 4: Aprovação de escrita
# ---------------------------------------------------------------------------


def exige_aprovacao(comando: Comando) -> bool:
    """Regra 4: todo comando ``write`` sempre exige aprovação humana/explícita."""
    return comando.efeito == "write"


def validar_policy_aprovacao(
    comando: Comando, *, exigir_aprovacao: bool | None = None
) -> None:
    """Recusa tentativa de desligar aprovação para um comando ``efeito='write'``."""
    if comando.efeito == "write" and exigir_aprovacao is False:
        raise ServicoError(
            f"Regra 4: comando '{comando.nome_tool or comando.nome}' tem efeito='write' "
            "e sempre exige aprovação; nenhuma policy pode removê-la."
        )


# ---------------------------------------------------------------------------
# AgenteClasse
# ---------------------------------------------------------------------------


def criar_agente(
    sessao: Session,
    *,
    equipe_id: int,
    nome: str,
    modelo: str,
    papel: str = "",
    consumer_id: str | None = None,
    policy: dict[str, Any] | None = None,
    observabilidade: dict[str, Any] | None = None,
    build_ref_id: int | None = None,
) -> AgenteClasse:
    if consumer_id is not None and not ID_MOTOR.fullmatch(consumer_id):
        raise ServicoError(f"consumer_id fora do formato do motor: {consumer_id!r}")
    obter_equipe(sessao, equipe_id)
    existente = (
        sessao.query(AgenteClasse).filter_by(equipe_id=equipe_id, nome=nome).first()
    )
    if existente is not None:
        raise ServicoError(f"Agente '{nome}' já existe na equipe id={equipe_id}.")
    if build_ref_id is not None and sessao.get(BuildRef, build_ref_id) is None:
        raise NaoEncontrado(f"BuildRef id={build_ref_id} não existe.")

    pol_validada = Policy.model_validate(policy or {}).model_dump(mode="json")
    obs_validada = Observabilidade.model_validate(observabilidade or {}).model_dump(
        mode="json"
    )

    agente = AgenteClasse(
        equipe_id=equipe_id,
        nome=nome,
        papel=papel,
        modelo=modelo,
        consumer_id=consumer_id,
        policy=pol_validada,
        observabilidade=obs_validada,
        build_ref_id=build_ref_id,
    )
    sessao.add(agente)
    sessao.flush()
    sessao.commit()
    return agente


def listar_agentes(
    sessao: Session,
    *,
    equipe_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AgenteClasse]:
    query = sessao.query(AgenteClasse)
    if equipe_id is not None:
        query = query.filter_by(equipe_id=equipe_id)
    return query.order_by(AgenteClasse.id).offset(offset).limit(limit).all()


def contar_agentes(sessao: Session, *, equipe_id: int | None = None) -> int:
    query = sessao.query(AgenteClasse)
    if equipe_id is not None:
        query = query.filter_by(equipe_id=equipe_id)
    return query.count()


def obter_agente(sessao: Session, agente_id: int) -> AgenteClasse:
    agente = sessao.get(AgenteClasse, agente_id)
    if agente is None:
        raise NaoEncontrado(f"Agente id={agente_id} não existe.")
    return agente


# ---------------------------------------------------------------------------
# Objetivo e ObjetivoComando (Regras 1, 3, 6, 7)
# ---------------------------------------------------------------------------


def criar_objetivo(
    sessao: Session,
    *,
    agente_id: int,
    nome: str,
    perfil_contexto: str | None = None,
    policy: dict[str, Any] | None = None,
    modo: str = "agentico",
    instrucoes_ref_id: int | None = None,
) -> Objetivo:
    if not ID_MOTOR.fullmatch(nome) or (perfil_contexto is not None and not ID_MOTOR.fullmatch(perfil_contexto)):
        raise ServicoError("Objetivo fora do formato do motor")
    agente = obter_agente(sessao, agente_id)
    existente = (
        sessao.query(Objetivo).filter_by(agente_id=agente.id, nome=nome).first()
    )
    if existente is not None:
        raise ServicoError(f"Objetivo '{nome}' já existe no agente id={agente_id}.")
    if instrucoes_ref_id is not None and sessao.get(ArtefatoRef, instrucoes_ref_id) is None:
        raise NaoEncontrado(f"ArtefatoRef id={instrucoes_ref_id} não existe.")

    pol_validada = (
        Policy.model_validate(policy).model_dump(mode="json")
        if policy is not None
        else None
    )
    objetivo = Objetivo(
        agente_id=agente.id,
        nome=nome,
        perfil_contexto=perfil_contexto,
        policy=pol_validada,
        modo=modo,
        instrucoes_ref_id=instrucoes_ref_id,
    )
    sessao.add(objetivo)
    sessao.flush()
    sessao.commit()
    return objetivo


def listar_objetivos(
    sessao: Session,
    *,
    agente_id: int,
    limit: int = 50,
    offset: int = 0,
) -> list[Objetivo]:
    obter_agente(sessao, agente_id)
    return (
        sessao.query(Objetivo)
        .filter_by(agente_id=agente_id)
        .order_by(Objetivo.id)
        .offset(offset)
        .limit(limit)
        .all()
    )


def contar_objetivos(sessao: Session, *, agente_id: int) -> int:
    return sessao.query(Objetivo).filter_by(agente_id=agente_id).count()


def obter_objetivo(sessao: Session, objetivo_id: int) -> Objetivo:
    objetivo = sessao.get(Objetivo, objetivo_id)
    if objetivo is None:
        raise NaoEncontrado(f"Objetivo id={objetivo_id} não existe.")
    return objetivo


def _existe_substitui_entre(sessao: Session, cmd_a_id: int, cmd_b_id: int) -> bool:
    return (
        sessao.query(Relacao)
        .filter(Relacao.tipo == "substitui")
        .filter(
            ((Relacao.origem_id == cmd_a_id) & (Relacao.destino_id == cmd_b_id))
            | ((Relacao.origem_id == cmd_b_id) & (Relacao.destino_id == cmd_a_id))
        )
        .first()
        is not None
    )


def associar_comando_objetivo(
    sessao: Session,
    objetivo_id: int,
    comando_id: int,
    *,
    participacao: str = "include",
    obrigatorio: bool = False,
    exigir_aprovacao: bool | None = None,
) -> ObjetivoComando:
    """Associa ou atualiza uma regra ``objetivo_comando`` aplicando regras 1, 4 e 7."""
    objetivo = obter_objetivo(sessao, objetivo_id)
    comando = sessao.get(Comando, comando_id)
    if comando is None:
        raise NaoEncontrado(f"Comando id={comando_id} não existe.")

    if participacao == "exclude" and obrigatorio:
        raise ServicoError("Uma tool excluída não pode ser obrigatória.")

    validar_policy_aprovacao(comando, exigir_aprovacao=exigir_aprovacao)

    if participacao == "include":
        # Regra 1: comando deve existir em equipe_comando da equipe do agente
        equipe_id = objetivo.agente.equipe_id
        na_equipe = (
            sessao.query(equipe_comando)
            .filter_by(equipe_id=equipe_id, comando_id=comando_id)
            .first()
        )
        if na_equipe is None:
            raise ServicoError(
                f"Regra 1: comando id={comando_id} não pertence à equipe id={equipe_id}."
            )

        # Regra 7: comandos ligados por 'substitui' não podem ambos ter 'include'
        incluidos = (
            sessao.query(ObjetivoComando)
            .filter_by(objetivo_id=objetivo_id, participacao="include")
            .all()
        )
        for item in incluidos:
            if item.comando_id != comando_id and _existe_substitui_entre(
                sessao, comando_id, item.comando_id
            ):
                raise ServicoError(
                    f"Regra 7: comando id={comando_id} e comando id={item.comando_id} "
                    "são ligados por relação 'substitui' e não podem coexistir no objetivo."
                )

    regra = (
        sessao.query(ObjetivoComando)
        .filter_by(objetivo_id=objetivo_id, comando_id=comando_id)
        .first()
    )
    if regra is None:
        regra = ObjetivoComando(
            objetivo_id=objetivo_id,
            comando_id=comando_id,
            participacao=participacao,
            obrigatorio=obrigatorio,
        )
        sessao.add(regra)
    else:
        regra.participacao = participacao
        regra.obrigatorio = obrigatorio

    sessao.flush()
    sessao.commit()
    return regra


def listar_comandos_objetivo(sessao: Session, objetivo_id: int) -> list[ObjetivoComando]:
    obter_objetivo(sessao, objetivo_id)
    return (
        sessao.query(ObjetivoComando)
        .filter_by(objetivo_id=objetivo_id)
        .order_by(ObjetivoComando.comando_id)
        .all()
    )


def expandir_grupos_equipe(
    sessao: Session, equipe_id: int, grupo_ids: list[int] | None = None
) -> list[Comando]:
    """Regra 6: expande grupos personalizados da equipe em comandos únicos."""
    obter_equipe(sessao, equipe_id)
    query = sessao.query(GrupoPersonalizado).filter_by(equipe_id=equipe_id)
    if grupo_ids is not None:
        if not grupo_ids:
            return []
        query = query.filter(GrupoPersonalizado.id.in_(grupo_ids))
    grupos = query.order_by(GrupoPersonalizado.id).all()

    vistos: set[int] = set()
    comandos: list[Comando] = []
    for grupo in grupos:
        for cmd in sorted(grupo.comandos, key=lambda c: c.id):
            if cmd.id not in vistos:
                vistos.add(cmd.id)
                comandos.append(cmd)
    return comandos


def resolver_comandos_do_objetivo(
    sessao: Session,
    objetivo_id: int,
    *,
    grupo_ids: list[int] | None = None,
    apenas_liberadas: bool = False,
) -> list[Comando]:
    """Resolve a lista efetiva de comandos de um objetivo (regras 3, 6 e 10)."""
    objetivo = obter_objetivo(sessao, objetivo_id)
    pol = politica_do_objetivo(objetivo.agente, objetivo)

    excluidos = {
        r.comando_id for r in objetivo.comandos_regras if r.participacao == "exclude"
    }
    candidatos: dict[int, Comando] = {}
    for r in objetivo.comandos_regras:
        if r.participacao == "include":
            candidatos[r.comando_id] = r.comando

    if grupo_ids:
        equipe_cmds = {c.id for c in objetivo.agente.equipe.comandos}
        for cmd in expandir_grupos_equipe(
            sessao, objetivo.agente.equipe_id, grupo_ids=grupo_ids
        ):
            if cmd.id in equipe_cmds and cmd.id not in excluidos:
                candidatos.setdefault(cmd.id, cmd)

    resultado: list[Comando] = []
    for cmd_id in sorted(candidatos):
        if cmd_id in excluidos:
            continue
        cmd = candidatos[cmd_id]
        if cmd.pago and not pol.ferramentas.permitir_pago:
            continue
        if cmd.esqueleto and not pol.ferramentas.permitir_esqueleto:
            continue
        if apenas_liberadas and not comando_pode_executar(cmd):
            continue
        resultado.append(cmd)
    return resultado


# ---------------------------------------------------------------------------
# Capacidades
# ---------------------------------------------------------------------------


def criar_capacidade(
    sessao: Session,
    *,
    nome: str,
    tipo: str,
    verificacao: dict[str, Any],
    descricao: str = "",
) -> Capacidade:
    existente = sessao.query(Capacidade).filter_by(nome=nome).first()
    if existente is not None:
        raise ServicoError(f"Capacidade '{nome}' já existe.")
    verif_validada = validar_verificacao(verificacao)
    if verif_validada.tipo != tipo:
        raise ServicoError(
            f"tipo='{tipo}' diverge de verificacao.tipo='{verif_validada.tipo}'."
        )
    cap = Capacidade(
        nome=nome,
        tipo=tipo,
        verificacao=verif_validada.model_dump(mode="json"),
        descricao=descricao,
    )
    sessao.add(cap)
    sessao.flush()
    sessao.commit()
    return cap


def listar_capacidades(
    sessao: Session, *, limit: int = 50, offset: int = 0
) -> list[Capacidade]:
    return (
        sessao.query(Capacidade)
        .order_by(Capacidade.id)
        .offset(offset)
        .limit(limit)
        .all()
    )


def contar_capacidades(sessao: Session) -> int:
    return sessao.query(Capacidade).count()


def associar_capacidade_agente(
    sessao: Session,
    agente_id: int,
    capacidade_id: int,
    *,
    obrigatorio: bool = True,
) -> AgenteCapacidade:
    obter_agente(sessao, agente_id)
    cap = sessao.get(Capacidade, capacidade_id)
    if cap is None:
        raise NaoEncontrado(f"Capacidade id={capacidade_id} não existe.")

    assoc = (
        sessao.query(AgenteCapacidade)
        .filter_by(agente_id=agente_id, capacidade_id=capacidade_id)
        .first()
    )
    if assoc is None:
        assoc = AgenteCapacidade(
            agente_id=agente_id,
            capacidade_id=capacidade_id,
            obrigatorio=obrigatorio,
        )
        sessao.add(assoc)
    else:
        assoc.obrigatorio = obrigatorio
    sessao.flush()
    sessao.commit()
    return assoc


def listar_capacidades_agente(
    sessao: Session, agente_id: int
) -> list[AgenteCapacidade]:
    obter_agente(sessao, agente_id)
    return (
        sessao.query(AgenteCapacidade)
        .filter_by(agente_id=agente_id)
        .order_by(AgenteCapacidade.capacidade_id)
        .all()
    )


# ---------------------------------------------------------------------------
# Invariantes
# ---------------------------------------------------------------------------


def criar_invariante(
    sessao: Session,
    *,
    codigo: str,
    enunciado: str,
    tier: str | None = None,
    status: str = "RATIFIED",
    forbids_patterns: list[str] | None = None,
    regras: list[dict[str, Any]] | None = None,
    origem: str | None = None,
) -> Invariante:
    existente = sessao.query(Invariante).filter_by(codigo=codigo).first()
    if existente is not None:
        raise ServicoError(f"Invariante '{codigo}' já existe.")
    regras_validadas = validar_regras_invariante(regras)
    inv = Invariante(
        codigo=codigo,
        enunciado=enunciado,
        tier=tier,
        status=status,
        forbids_patterns=list(forbids_patterns or []),
        regras=regras_validadas,
        origem=origem,
    )
    sessao.add(inv)
    sessao.flush()
    sessao.commit()
    return inv


def listar_invariantes(
    sessao: Session, *, limit: int = 50, offset: int = 0
) -> list[Invariante]:
    return (
        sessao.query(Invariante)
        .order_by(Invariante.id)
        .offset(offset)
        .limit(limit)
        .all()
    )


def contar_invariantes(sessao: Session) -> int:
    return sessao.query(Invariante).count()


def associar_invariante_equipe(
    sessao: Session, equipe_id: int, invariante_id: int
) -> None:
    obter_equipe(sessao, equipe_id)
    inv = sessao.get(Invariante, invariante_id)
    if inv is None:
        raise NaoEncontrado(f"Invariante id={invariante_id} não existe.")
    ja = (
        sessao.query(equipe_invariante)
        .filter_by(equipe_id=equipe_id, invariante_id=invariante_id)
        .first()
    )
    if ja is not None:
        raise ServicoError(
            f"Invariante id={invariante_id} já está associada à equipe id={equipe_id}."
        )
    sessao.execute(
        equipe_invariante.insert().values(
            equipe_id=equipe_id, invariante_id=invariante_id
        )
    )
    sessao.flush()
    sessao.commit()


def listar_invariantes_equipe(
    sessao: Session, equipe_id: int
) -> list[Invariante]:
    equipe = obter_equipe(sessao, equipe_id)
    return sorted(equipe.invariantes, key=lambda i: i.id)


# ---------------------------------------------------------------------------
# Regra 8: Detecção de artefatos desatualizados
# ---------------------------------------------------------------------------


def verificar_artefatos_desatualizados(
    sessao: Session, *, raiz: Path | None = None
) -> list[dict[str, Any]]:
    """Regra 8: compara ``artefato_ref.digest`` com o sha256 do arquivo no disco."""
    base = raiz or Path.cwd()
    desatualizados: list[dict[str, Any]] = []
    for ref in sessao.query(ArtefatoRef).order_by(ArtefatoRef.id).all():
        caminho = Path(ref.caminho)
        alvo = caminho if caminho.is_absolute() else base / caminho
        if not alvo.exists():
            desatualizados.append(
                {
                    "id": ref.id,
                    "tipo": ref.tipo,
                    "caminho": ref.caminho,
                    "esperado": ref.digest,
                    "atual": None,
                    "motivo": "ausente",
                }
            )
            continue
        atual = "sha256:" + hashlib.sha256(alvo.read_bytes()).hexdigest()
        if atual != ref.digest:
            desatualizados.append(
                {
                    "id": ref.id,
                    "tipo": ref.tipo,
                    "caminho": ref.caminho,
                    "esperado": ref.digest,
                    "atual": atual,
                    "motivo": "digest_divergente",
                }
            )
    return desatualizados
