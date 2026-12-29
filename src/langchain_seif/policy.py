"""Policies de execução, observabilidade, adaptadores e regras de invariante (S5)."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from langchain_seif.canonico import digest_json

_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_ADAPTADOR_REF_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.]*:[a-zA-Z_][a-zA-Z0-9_]*$")
_PREFIXOS_SEGREDO = ("sk-", "pk-", "lf-", "ghp_", "gho_", "xox", "eyj", "bearer ")


class _Estrito(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# Policy de ferramentas e execução
# ---------------------------------------------------------------------------


class PolicyFerramentas(_Estrito):
    permitir_pago: bool = False
    permitir_esqueleto: bool = False
    max_chamadas_por_tool: int = Field(default=3, ge=1, le=20)
    max_chamadas_thread: int | None = Field(default=None, ge=1, le=20)
    retry_max: int = Field(default=2, ge=0, le=2)


class PolicyExecucao(_Estrito):
    max_passos: int = Field(default=10, ge=1, le=100)
    ao_bloquear: Literal["encerrar", "escalar"] = "encerrar"


class Policy(_Estrito):
    schema_version: Literal[1] = 1
    ferramentas: PolicyFerramentas = PolicyFerramentas()
    execucao: PolicyExecucao = PolicyExecucao()


def _normalizar_policy(valor: Policy | dict[str, Any] | None) -> Policy:
    if valor is None:
        return Policy()
    if isinstance(valor, Policy):
        return valor
    return Policy.model_validate(valor)


def policy_efetiva(
    agente: Policy | dict[str, Any] | None,
    objetivo: Policy | dict[str, Any] | None = None,
) -> Policy:
    """Combina a policy do agente e a do objetivo, sempre apenas estreitando.

    ``efetiva = agente ∩ objetivo`` (a composição só estreita).
    """
    p_agente = _normalizar_policy(agente)
    if objetivo is None or (isinstance(objetivo, dict) and not objetivo):
        return p_agente
    p_obj = _normalizar_policy(objetivo)

    ao_bloquear: Literal["encerrar", "escalar"] = (
        "encerrar"
        if "encerrar" in (p_agente.execucao.ao_bloquear, p_obj.execucao.ao_bloquear)
        else "escalar"
    )
    return Policy(
        schema_version=1,
        ferramentas=PolicyFerramentas(
            permitir_pago=(
                p_agente.ferramentas.permitir_pago and p_obj.ferramentas.permitir_pago
            ),
            permitir_esqueleto=(
                p_agente.ferramentas.permitir_esqueleto
                and p_obj.ferramentas.permitir_esqueleto
            ),
            max_chamadas_por_tool=min(
                p_agente.ferramentas.max_chamadas_por_tool,
                p_obj.ferramentas.max_chamadas_por_tool,
            ),
            max_chamadas_thread=(
                min(
                    p_agente.ferramentas.max_chamadas_thread,
                    p_obj.ferramentas.max_chamadas_thread,
                )
                if p_agente.ferramentas.max_chamadas_thread is not None
                and p_obj.ferramentas.max_chamadas_thread is not None
                else p_agente.ferramentas.max_chamadas_thread
                or p_obj.ferramentas.max_chamadas_thread
            ),
            retry_max=min(
                p_agente.ferramentas.retry_max, p_obj.ferramentas.retry_max
            ),
        ),
        execucao=PolicyExecucao(
            max_passos=min(
                p_agente.execucao.max_passos, p_obj.execucao.max_passos
            ),
            ao_bloquear=ao_bloquear,
        ),
    )


def digest_policy(policy: Policy | dict[str, Any]) -> str:
    """Calcula sha256 estável do JSON canônico da policy."""
    normalizada = _normalizar_policy(policy)
    return digest_json(normalizada.model_dump(mode="json"))


# ---------------------------------------------------------------------------
# Observabilidade por agente
# ---------------------------------------------------------------------------


class Observabilidade(_Estrito):
    provedor: Literal["nenhum", "langfuse"] = "nenhum"
    projeto: str | None = None
    chaves_env: tuple[str, ...] = ()
    registrar_conteudo: bool = False

    @field_validator("chaves_env")
    @classmethod
    def _validar_nomes_env(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for item in v:
            limpo = item.strip()
            if limpo.lower().startswith(_PREFIXOS_SEGREDO) or not _ENV_NAME_RE.fullmatch(limpo):
                raise ValueError(
                    f"chaves_env deve conter apenas nomes de variáveis de ambiente "
                    f"(ex.: LANGFUSE_PUBLIC_KEY), não valores/segredos: {item!r}"
                )
        return tuple(item.strip() for item in v)


# ---------------------------------------------------------------------------
# Adaptadores substituíveis por equipe
# ---------------------------------------------------------------------------


class AdaptadorCustom(_Estrito):
    ref: str
    # Opções do adaptador (texto curto, sem segredo); ex.: {"raiz": "kits/meu-kit"}.
    opcoes: dict[str, str] = Field(default_factory=dict)

    @field_validator("opcoes")
    @classmethod
    def _validar_opcoes(cls, v: dict[str, str]) -> dict[str, str]:
        for chave, valor in v.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", chave) or len(valor) > 300:
                raise ValueError(f"opção de adaptador inválida: {chave!r}")
            if valor.lower().startswith(_PREFIXOS_SEGREDO):
                raise ValueError("opções de adaptador não guardam segredos")
        return v

    @field_validator("ref")
    @classmethod
    def _validar_ref(cls, v: str) -> str:
        if not _ADAPTADOR_REF_RE.fullmatch(v):
            raise ValueError(
                "Referência de adaptador próprio deve seguir o formato 'modulo:Classe'."
            )
        return v


class Adaptadores(_Estrito):
    contexto: Literal["seif-ctx", "seif-espacial", "pasta", "desligado"] | AdaptadorCustom = "pasta"
    auditoria: Literal["seif-journal", "arquivo", "desligado"] | AdaptadorCustom = "arquivo"
    transporte: Literal["seif-room", "memoria"] | AdaptadorCustom = "memoria"
    # Porta de skills (S8c): "langfuse" lê as seleções de skills/fontes.yaml (com aceite).
    skills: Literal["pasta", "langfuse"] = "pasta"


def validar_adaptadores_api(dados: Adaptadores | dict[str, Any] | None) -> Adaptadores:
    """Valida adaptadores vindos da API, rejeitando qualquer adaptador próprio."""
    adaptadores = (
        dados if isinstance(dados, Adaptadores) else Adaptadores.model_validate(dados or {})
    )
    for porta in ("contexto", "auditoria", "transporte"):
        valor = getattr(adaptadores, porta)
        if getattr(valor, "ref", None) is not None:
            raise ValueError(
                f"Adaptador próprio não é aceito pela API na porta '{porta}'; "
                "configure via lista permitida do operador."
            )
    return adaptadores


def verificar_adaptadores_permitidos(
    adaptadores: Adaptadores,
    permitidos: set[str] | list[str] | None = None,
) -> None:
    """Garante que adaptadores próprios estejam na lista permitida do operador."""
    if permitidos is None:
        from langchain_seif.config import get_settings

        permitidos_set = set(get_settings().ADAPTADORES_PERMITIDOS)
    else:
        permitidos_set = set(permitidos)

    for porta in ("contexto", "auditoria", "transporte"):
        valor = getattr(adaptadores, porta)
        if isinstance(valor, AdaptadorCustom) and valor.ref not in permitidos_set:
            raise ValueError(
                f"Adaptador próprio '{valor.ref}' na porta '{porta}' não está na lista permitida do operador."
            )


# ---------------------------------------------------------------------------
# Regras tipadas de Invariante
# ---------------------------------------------------------------------------


class EfeitoMaximo(_Estrito):
    tipo: Literal["efeito_maximo"] = "efeito_maximo"
    efeito: Literal["read", "write"]


class FerramentasProibidas(_Estrito):
    tipo: Literal["ferramentas_proibidas"] = "ferramentas_proibidas"
    nomes_tool: tuple[str, ...] = Field(min_length=1)


class ExigirAprovacao(_Estrito):
    tipo: Literal["exigir_aprovacao"] = "exigir_aprovacao"
    nomes_tool: tuple[str, ...] = Field(min_length=1)


class EscritaExigeAprovacao(_Estrito):
    tipo: Literal["escrita_exige_aprovacao"] = "escrita_exige_aprovacao"


class SomenteLiberadas(_Estrito):
    tipo: Literal["somente_liberadas"] = "somente_liberadas"


RegraInvariante = Annotated[
    EfeitoMaximo
    | FerramentasProibidas
    | ExigirAprovacao
    | EscritaExigeAprovacao
    | SomenteLiberadas,
    Field(discriminator="tipo"),
]


class _ListaRegrasAdapter(_Estrito):
    regras: list[RegraInvariante]


def validar_regras_invariante(regras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Valida a lista de regras tipadas e retorna em formato serializável para JSON."""
    if not regras:
        return []
    validado = _ListaRegrasAdapter.model_validate({"regras": regras})
    return [r.model_dump(mode="json") for r in validado.regras]
