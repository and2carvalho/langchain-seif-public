"""Schemas Pydantic v2 para a API REST.

Todos usam ``model_config = ConfigDict(from_attributes=True, extra="forbid")``,
de modo que objetos SQLAlchemy podem ser serializados diretamente e campos
desconhecidos no corpo da requisição são rejeitados.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from langchain_seif.capacidades import validar_verificacao
from langchain_seif.config import variaveis_sistema_proibidas
from langchain_seif.contexto import ID_MOTOR
from langchain_seif.policy import (
    Observabilidade,
    Policy,
    validar_adaptadores_api,
    validar_regras_invariante,
)

# ---------------------------------------------------------------------------
# Configuração comum
# ---------------------------------------------------------------------------

_COMMON = ConfigDict(from_attributes=True, extra="forbid")


class ListaPaginada[T](BaseModel):
    """Envelope padrão de listagem paginada com total."""

    model_config = ConfigDict(extra="forbid")

    itens: list[T]
    total: int
    limit: int
    offset: int
    paginas: int


# ---------------------------------------------------------------------------
# Categoria
# ---------------------------------------------------------------------------


class CategoriaBase(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=300)
    super_grupo: str = Field(min_length=1, max_length=10)
    cor: str | None = Field(default=None, max_length=7)

    @field_validator("super_grupo")
    @classmethod
    def _valida_super_grupo(cls, v: str) -> str:
        if v not in ("cli", "mcp"):
            raise ValueError("super_grupo deve ser 'cli' ou 'mcp'")
        return v


class CategoriaCreate(CategoriaBase):
    pass


class CategoriaUpdate(CategoriaBase):
    nome: str | None = None
    super_grupo: str | None = None
    cor: str | None = None


class CategoriaRead(CategoriaBase):
    id: int


# ---------------------------------------------------------------------------
# SubGrupo
# ---------------------------------------------------------------------------


class SubGrupoBase(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=300)
    categoria_id: int


class SubGrupoCreate(SubGrupoBase):
    pass


class SubGrupoUpdate(SubGrupoBase):
    nome: str | None = None
    categoria_id: int | None = None


class SubGrupoRead(SubGrupoBase):
    id: int


# ---------------------------------------------------------------------------
# Comando
# ---------------------------------------------------------------------------


class ComandoBase(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=300)
    nome_tool: str | None = Field(default=None, max_length=64)
    executor: str = Field(default="cli", min_length=1, max_length=10)
    cli_verbo: str | None = Field(default=None, max_length=100)
    fonte_id: int | None = None
    liberacao: str = Field(default="quarentena", min_length=1, max_length=15)
    efeito_classificado: bool = False
    aprovacao: str = Field(default="humana", min_length=1, max_length=8)
    saida_nao_confiavel: bool = False
    contrato_digest: str | None = Field(default=None, max_length=80)
    input_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] | None = None
    descricao: str = Field(default="", max_length=300)
    flags: str = Field(default="")
    subfuncionalidades: list[dict[str, Any]] = Field(default_factory=list)
    efeito: str = Field(default="read", min_length=1, max_length=5)
    max_chamadas: int = Field(ge=1, le=20)
    max_chamadas_thread: int | None = Field(default=None, ge=1, le=20)
    retry_max: int = Field(default=0, ge=0, le=2)
    idempotencia: str = Field(min_length=1, max_length=10)
    timeout_ms: int = Field(default=5000, ge=100, le=30000)
    pago: bool = False
    esqueleto: bool = False
    engine: bool = False
    local: bool = False
    categoria_id: int
    sub_grupo_id: int | None = None

    @model_validator(mode="before")
    @classmethod
    def _defaults_execucao_por_efeito(cls, valor: Any) -> Any:
        if isinstance(valor, dict):
            valor = dict(valor)
            efeito = valor.get("efeito", "read")
            valor.setdefault("max_chamadas", 1 if efeito == "write" else 3)
            valor.setdefault("idempotencia", "registro" if efeito == "write" else "nenhuma")
        return valor

    @model_validator(mode="after")
    def _validar_contrato_execucao(self):
        if self.max_chamadas_thread is not None and self.max_chamadas > self.max_chamadas_thread:
            raise ValueError("max_chamadas não pode exceder max_chamadas_thread")
        if self.efeito == "write" and self.retry_max > 0:
            raise ValueError("retry_max deve ser 0 para efeito write")
        if self.idempotencia not in ("registro", "nenhuma"):
            raise ValueError("idempotencia deve ser 'registro' ou 'nenhuma'")
        return self

    @field_validator("executor")
    @classmethod
    def _valida_executor(cls, v: str) -> str:
        if v not in ("cli", "mcp", "python"):
            raise ValueError("executor deve ser 'cli', 'mcp' ou 'python'")
        return v

    @field_validator("liberacao")
    @classmethod
    def _valida_liberacao(cls, v: str) -> str:
        if v not in ("quarentena", "liberado", "bloqueado"):
            raise ValueError("liberacao deve ser 'quarentena', 'liberado' ou 'bloqueado'")
        return v

    @field_validator("efeito")
    @classmethod
    def _valida_efeito(cls, v: str) -> str:
        if v not in ("read", "write"):
            raise ValueError("efeito deve ser 'read' ou 'write'")
        return v

    @field_validator("aprovacao")
    @classmethod
    def _valida_aprovacao(cls, v: str) -> str:
        if v not in ("humana", "nenhuma"):
            raise ValueError("aprovacao deve ser 'humana' ou 'nenhuma'")
        return v


class ComandoCreate(ComandoBase):
    pass


class ComandoUpdate(BaseModel):
    """Update parcial para Comando (não herda para evitar forward ref issues).
    
    Não inclui liberacao/efeito_classificado - use PATCH /comandos/{id} para isso.
    Campos extras são ignorados (extra=ignore) para permitir que clientes
    enviem apenas os campos que desejam atualizar.
    """
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    nome: str | None = Field(default=None, min_length=1, max_length=300)
    executor: str | None = Field(default=None, min_length=1, max_length=10)
    efeito: str | None = Field(default=None, min_length=1, max_length=5)
    saida_nao_confiavel: bool | None = None
    max_chamadas: int | None = Field(default=None, ge=1, le=20)
    max_chamadas_thread: int | None = Field(default=None, ge=1, le=20)
    retry_max: int | None = Field(default=None, ge=0, le=2)
    idempotencia: str | None = None

    @field_validator("executor")
    @classmethod
    def _valida_executor(cls, v: str | None) -> str | None:
        if v is not None and v not in ("cli", "mcp", "python"):
            raise ValueError("executor deve ser 'cli', 'mcp' ou 'python'")
        return v

    @field_validator("efeito")
    @classmethod
    def _valida_efeito(cls, v: str | None) -> str | None:
        if v is not None and v not in ("read", "write"):
            raise ValueError("efeito deve ser 'read' ou 'write'")
        return v

    @field_validator("idempotencia")
    @classmethod
    def _valida_idempotencia(cls, v: str | None) -> str | None:
        if v is not None and v not in ("registro", "nenhuma"):
            raise ValueError("idempotencia deve ser 'registro' ou 'nenhuma'")
        return v

ComandoUpdate.model_rebuild()


class ComandoRead(ComandoBase):
    id: int
    obsoleto: bool = False


# ---------------------------------------------------------------------------
# Relacao
# ---------------------------------------------------------------------------


class RelacaoBase(BaseModel):
    model_config = _COMMON

    origem_id: int
    destino_id: int
    tipo: str = Field(min_length=1, max_length=20)
    label: str | None = Field(default=None, max_length=100)

    @field_validator("tipo")
    @classmethod
    def _valida_tipo(cls, v: str) -> str:
        validos = {"fluxo", "contem", "depende", "complementa", "substitui"}
        if v not in validos:
            raise ValueError(f"tipo deve ser um de {sorted(validos)}")
        return v


class RelacaoCreate(RelacaoBase):
    pass


class RelacaoUpdate(RelacaoBase):
    origem_id: int | None = None
    destino_id: int | None = None
    tipo: str | None = None


class RelacaoRead(RelacaoBase):
    id: int


# ---------------------------------------------------------------------------
# Equipe
# ---------------------------------------------------------------------------


# Vocabulário por vertical (S9b): só rótulos de exibição, nunca regra nem permissão.
TERMOS_VOCABULARIO = frozenset({
    "equipe", "agente", "objetivo", "tool", "chat", "consumer", "perfil", "fluxo", "skill", "aprovacao",
})


def validar_vocabulario(valor: dict[str, Any] | None) -> dict[str, str] | None:
    if valor is None:
        return None
    if not isinstance(valor, dict):
        raise ValueError("vocabulario deve mapear termo para rótulo")  # noqa: TRY004 - pydantic só converte ValueError
    desconhecidos = sorted(set(valor) - TERMOS_VOCABULARIO)
    if desconhecidos:
        raise ValueError(f"termos fora do vocabulário: {desconhecidos} (válidos: {sorted(TERMOS_VOCABULARIO)})")
    for termo, rotulo in valor.items():
        if not isinstance(rotulo, str) or not 1 <= len(rotulo.strip()) <= 40 or any(
            c in rotulo for c in "<>\n\r{}"
        ):
            raise ValueError(f"rótulo inválido para '{termo}': texto curto, sem '<', '>', chaves ou quebra")
    return {k: v.strip() for k, v in valor.items()}


class VocabularioUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vocabulario: dict[str, str]

    @field_validator("vocabulario")
    @classmethod
    def _valida(cls, v: dict[str, str]) -> dict[str, str]:
        return validar_vocabulario(v) or {}


class EquipeBase(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=300)
    descricao: str = Field(default="")
    ctx_caminho: str | None = Field(default=None)
    adaptadores: dict[str, Any] = Field(default_factory=dict)
    vocabulario: dict = Field(default_factory=dict)
    # Referências de engine (Demanda 7, S3.1 item 3)
    engine_url: str | None = Field(default=None, max_length=500)
    workspace_id: str | None = Field(default=None, max_length=100)
    token_ref: str | None = Field(default=None, max_length=500)

    @field_validator("adaptadores")
    @classmethod
    def _valida_adaptadores(cls, v: dict[str, Any]) -> dict[str, Any]:
        if not v:
            return {}
        return validar_adaptadores_api(v).model_dump(mode="json")

    @field_validator("vocabulario")
    @classmethod
    def _valida_vocabulario(cls, v: dict[str, Any]) -> dict[str, str]:
        return validar_vocabulario(v) or {}

    @field_validator("token_ref")
    @classmethod
    def _valida_token_ref(cls, v: str | None) -> str | None:
        """Rejeita valores que pareçam tokens reais (não referências env:/file:)."""
        if v is not None and v.strip() and not v.startswith(("env:", "file:")):
            raise ValueError(
                "token_ref deve ser uma referência (env:VAR ou file:path), não um token direto"
            )
        return v


def validar_token_ref_na_allowlist(v: str | None) -> str | None:
    """``env:<VAR>`` só com ``VAR`` na allowlist (F1): a API não lê variável de ambiente qualquer."""
    from langchain_seif.config import token_ref_env_permitidas

    if v is not None and v.startswith("env:"):
        nome = v[4:]
        if nome not in token_ref_env_permitidas():
            raise ValueError(
                f"token_ref env:{nome} fora da lista permitida; use um destes nomes: "
                + ", ".join(sorted(token_ref_env_permitidas()))
            )
    return v


class EquipeCreate(EquipeBase):
    @field_validator("token_ref")
    @classmethod
    def _valida_token_ref_allowlist(cls, v: str | None) -> str | None:
        return validar_token_ref_na_allowlist(v)


class EquipeUpdate(BaseModel):
    """Update parcial para Equipe (não herda para evitar forward ref issues)."""
    model_config = _COMMON

    nome: str | None = Field(default=None, min_length=1, max_length=300)
    descricao: str | None = Field(default=None)
    ctx_caminho: str | None = Field(default=None)
    adaptadores: dict[str, Any] | None = Field(default=None)
    vocabulario: dict | None = Field(default=None)
    engine_url: str | None = Field(default=None, max_length=500)
    workspace_id: str | None = Field(default=None, max_length=100)
    token_ref: str | None = Field(default=None, max_length=500)

    @field_validator("vocabulario")
    @classmethod
    def _valida_vocabulario(cls, v: dict[str, Any] | None) -> dict[str, str] | None:
        return validar_vocabulario(v)

    @field_validator("adaptadores")
    @classmethod
    def _valida_adaptadores(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is None:
            return None
        return validar_adaptadores_api(v).model_dump(mode="json")

    @field_validator("token_ref")
    @classmethod
    def _valida_token_ref(cls, v: str | None) -> str | None:
        if v is not None and v.strip() and not v.startswith(("env:", "file:")):
            raise ValueError(
                "token_ref deve ser uma referência (env:VAR ou file:path), não um token direto"
            )
        return v

    @field_validator("token_ref")
    @classmethod
    def _valida_token_ref_allowlist(cls, v: str | None) -> str | None:
        return validar_token_ref_na_allowlist(v)


class EquipeRead(EquipeBase):
    id: int
    comando_ids: list[int] = Field(default_factory=list)


EquipeCreate.model_rebuild()
EquipeUpdate.model_rebuild()
EquipeRead.model_rebuild()


# ---------------------------------------------------------------------------
# Fonte (S5.1: generaliza servidor_mcp para mcp-stdio, mcp-http, cli, python)
# ---------------------------------------------------------------------------

TIPOS_FONTE_VALIDOS = ("mcp-stdio", "mcp-http", "cli", "python")


class FonteBase(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=100)
    tipo: str = Field(default="mcp-stdio", min_length=1, max_length=15)
    transporte: str = Field(default="stdio", min_length=1, max_length=10)
    binario: str | None = Field(default=None, max_length=300)
    comando: str | None = Field(default=None, max_length=300)
    args: list[str] = Field(default_factory=list)
    url: str | None = Field(default=None, max_length=300)
    config: dict[str, Any] = Field(default_factory=dict)
    confianca: str = Field(default="terceiro", min_length=1, max_length=10)
    estado: str = Field(default="quarentena", min_length=1, max_length=15)
    env_refs: list[str] = Field(default_factory=list)

    @field_validator("tipo")
    @classmethod
    def _valida_tipo(cls, v: str) -> str:
        if v not in TIPOS_FONTE_VALIDOS:
            raise ValueError(f"tipo deve ser um de {TIPOS_FONTE_VALIDOS}")
        return v

    @field_validator("transporte")
    @classmethod
    def _valida_transporte(cls, v: str) -> str:
        if v not in ("stdio", "http"):
            raise ValueError("transporte deve ser 'stdio' ou 'http'")
        return v

    @field_validator("confianca")
    @classmethod
    def _valida_confianca(cls, v: str) -> str:
        if v not in ("proprio", "terceiro"):
            raise ValueError("confianca deve ser 'proprio' ou 'terceiro'")
        return v

    @field_validator("estado")
    @classmethod
    def _valida_estado(cls, v: str) -> str:
        if v not in ("quarentena", "liberado", "bloqueado"):
            raise ValueError("estado deve ser 'quarentena', 'liberado' ou 'bloqueado'")
        return v

    @field_validator("env_refs")
    @classmethod
    def _valida_env_refs(cls, v: list[str], info: ValidationInfo) -> list[str]:
        if info.data.get("confianca") != "proprio":
            proibidas = variaveis_sistema_proibidas()
            for nome in v:
                if nome in proibidas:
                    raise ValueError(
                        f"Variável do sistema '{nome}' não é permitida em env_refs de fonte terceira"
                    )
        return v

    @model_validator(mode="after")
    def _sincronizar_campos(self) -> FonteBase:
        if "tipo" not in self.model_fields_set and "transporte" in self.model_fields_set:
            self.tipo = "mcp-http" if self.transporte == "http" else "mcp-stdio"
        if self.tipo == "mcp-http":
            self.transporte = "http"
        elif "transporte" not in self.model_fields_set:
            self.transporte = "stdio"
        if self.binario is None and self.comando is not None:
            self.binario = self.comando
        if self.comando is None and self.binario is not None:
            self.comando = self.binario
        return self


class FonteCreate(FonteBase):
    pass


class FonteUpdate(BaseModel):
    model_config = _COMMON

    tipo: str | None = Field(default=None, min_length=1, max_length=15)
    transporte: str | None = Field(default=None, min_length=1, max_length=10)
    binario: str | None = Field(default=None, max_length=300)
    comando: str | None = Field(default=None, max_length=300)
    args: list[str] | None = None
    url: str | None = Field(default=None, max_length=300)
    config: dict[str, Any] | None = None
    confianca: str | None = Field(default=None, min_length=1, max_length=10)
    estado: str | None = Field(default=None, min_length=1, max_length=15)
    env_refs: list[str] | None = None

    @field_validator("tipo")
    @classmethod
    def _valida_tipo(cls, v: str | None) -> str | None:
        if v is not None and v not in TIPOS_FONTE_VALIDOS:
            raise ValueError(f"tipo deve ser um de {TIPOS_FONTE_VALIDOS}")
        return v

    @field_validator("transporte")
    @classmethod
    def _valida_transporte(cls, v: str | None) -> str | None:
        if v is not None and v not in ("stdio", "http"):
            raise ValueError("transporte deve ser 'stdio' ou 'http'")
        return v

    @field_validator("confianca")
    @classmethod
    def _valida_confianca(cls, v: str | None) -> str | None:
        if v is not None and v not in ("proprio", "terceiro"):
            raise ValueError("confianca deve ser 'proprio' ou 'terceiro'")
        return v

    @field_validator("estado")
    @classmethod
    def _valida_estado(cls, v: str | None) -> str | None:
        if v is not None and v not in ("quarentena", "liberado", "bloqueado"):
            raise ValueError("estado deve ser 'quarentena', 'liberado' ou 'bloqueado'")
        return v

    @model_validator(mode="after")
    def _valida_env_refs_update(self) -> FonteUpdate:
        if self.binario is None and self.comando is not None:
            self.binario = self.comando
        if self.comando is None and self.binario is not None:
            self.comando = self.binario
        # A confiança efetiva pode vir da fonte já persistida; o serviço valida após carregá-la.
        return self


class FonteRead(FonteBase):
    id: int


class ToolkitFonteIn(BaseModel):
    model_config = _COMMON

    fonte_id: int
    filtro_categorias: list[int] | None = None


class ToolkitCreate(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=100)
    descricao: str = Field(default="")
    fontes: list[ToolkitFonteIn] = Field(default_factory=list)
    policy_padrao: dict[str, Any] = Field(default_factory=dict)
    adaptadores_exigidos: list[str] = Field(default_factory=list)

    @field_validator("policy_padrao")
    @classmethod
    def _validar_policy_toolkit(cls, valor: dict[str, Any]) -> dict[str, Any]:
        return Policy.model_validate(valor).model_dump(mode="json")

    @field_validator("adaptadores_exigidos")
    @classmethod
    def _validar_adaptadores_toolkit(cls, valor: list[str]) -> list[str]:
        if any(not item.strip() for item in valor) or len(set(valor)) != len(valor):
            raise ValueError("adaptadores_exigidos deve conter valores não vazios e únicos")
        return valor

    @field_validator("nome")
    @classmethod
    def _limpar_nome(cls, valor: str) -> str:
        valor = valor.strip()
        if not valor:
            raise ValueError("nome não pode ficar vazio")
        return valor


class ToolkitUpdate(BaseModel):
    model_config = _COMMON

    nome: str | None = Field(default=None, min_length=1, max_length=100)
    descricao: str | None = None
    fontes: list[ToolkitFonteIn] | None = None
    policy_padrao: dict[str, Any] | None = None
    adaptadores_exigidos: list[str] | None = None

    @field_validator("nome")
    @classmethod
    def _limpar_nome(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        valor = valor.strip()
        if not valor:
            raise ValueError("nome não pode ficar vazio")
        return valor

    @field_validator("policy_padrao")
    @classmethod
    def _validar_policy_toolkit(cls, valor: dict[str, Any] | None) -> dict[str, Any] | None:
        if valor is None:
            return valor
        return Policy.model_validate(valor).model_dump(mode="json")

    @field_validator("adaptadores_exigidos")
    @classmethod
    def _validar_adaptadores_toolkit(cls, valor: list[str] | None) -> list[str] | None:
        if valor is not None and (
            any(not item.strip() for item in valor) or len(set(valor)) != len(valor)
        ):
            raise ValueError("adaptadores_exigidos deve conter valores não vazios e únicos")
        return valor


class EquipeToolkitsUpdate(BaseModel):
    model_config = _COMMON

    toolkit_ids: list[int]

    @field_validator("toolkit_ids")
    @classmethod
    def _ids_unicos(cls, valor: list[int]) -> list[int]:
        if len(valor) != len(set(valor)):
            raise ValueError("toolkit_ids não pode conter duplicados")
        return valor


# ---------------------------------------------------------------------------
# Comando (Update parcial para classificação de efeito/liberação)
# ---------------------------------------------------------------------------


class ComandoClassificacaoUpdate(BaseModel):
    """Update parcial para classificar efeito e mudar liberação (Regra 9)."""
    model_config = _COMMON

    efeito: str | None = Field(default=None, min_length=1, max_length=5)
    efeito_classificado: bool | None = None
    liberacao: str | None = Field(default=None, min_length=1, max_length=15)
    aprovacao: str | None = Field(default=None, min_length=1, max_length=8)
    saida_nao_confiavel: bool | None = None
    motivo: str | None = Field(default=None, max_length=500)
    revisor: str | None = Field(default=None, max_length=100)

    @field_validator("efeito")
    @classmethod
    def _valida_efeito(cls, v: str | None) -> str | None:
        if v is not None and v not in ("read", "write"):
            raise ValueError("efeito deve ser 'read' ou 'write'")
        return v

    @field_validator("liberacao")
    @classmethod
    def _valida_liberacao(cls, v: str | None) -> str | None:
        if v is not None and v not in ("quarentena", "liberado", "bloqueado"):
            raise ValueError("liberacao deve ser 'quarentena', 'liberado' ou 'bloqueado'")
        return v

    @field_validator("aprovacao")
    @classmethod
    def _valida_aprovacao(cls, v: str | None) -> str | None:
        if v is not None and v not in ("humana", "nenhuma"):
            raise ValueError("aprovacao deve ser 'humana' ou 'nenhuma'")
        return v

    @model_validator(mode="after")
    def _valida_regras(self) -> ComandoClassificacaoUpdate:
        """Regra 9: só vai a 'liberado' com efeito_classificado=True.
        Aprovação 'nenhuma' exige motivo explícito."""
        if self.liberacao == "liberado" and not self.efeito_classificado:
            raise ValueError("Regra 9: liberacao='liberado' exige efeito_classificado=true")
        if self.aprovacao == "nenhuma" and not (self.motivo and self.motivo.strip()):
            raise ValueError("aprovacao='nenhuma' exige motivo explícito")
        return self


class LangChainToolSchemaRead(BaseModel):
    """Schema tipado LangChain para um comando do catálogo."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    args_schema: dict[str, Any]


class ImportacaoFonteResult(BaseModel):
    """Resultado da importação de tools de uma fonte (MCP ou CLI declarativa)."""

    model_config = ConfigDict(extra="forbid")

    fonte_id: int
    fonte_nome: str
    importadas: int
    atualizadas: int
    em_deriva: list[str]
    manifesto_dir: str


# ---------------------------------------------------------------------------
# GrupoPersonalizado
# ---------------------------------------------------------------------------


class GrupoPersonalizadoBase(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=300)
    cor: str | None = Field(default=None, max_length=7)
    equipe_id: int


class GrupoPersonalizadoCreate(GrupoPersonalizadoBase):
    pass


class GrupoPersonalizadoUpdate(GrupoPersonalizadoBase):
    nome: str | None = None
    cor: str | None = None
    equipe_id: int | None = None


class GrupoPersonalizadoRead(GrupoPersonalizadoBase):
    id: int


# ---------------------------------------------------------------------------
# Erro padronizado
# ---------------------------------------------------------------------------


class ErroDetalhe(BaseModel):
    codigo: str
    mensagem: str


class ErroResposta(BaseModel):
    erro: ErroDetalhe


# ---------------------------------------------------------------------------
# S5: Agentes, Objetivos, Capacidades, Invariantes e Projeções
# ---------------------------------------------------------------------------


class AgenteCreate(BaseModel):
    model_config = _COMMON

    equipe_id: int
    nome: str = Field(min_length=1, max_length=100)
    papel: str = ""
    modelo: str = Field(min_length=1, max_length=100)
    consumer_id: str | None = Field(default=None, pattern=ID_MOTOR.pattern)
    policy: dict[str, Any] = Field(default_factory=dict)
    observabilidade: dict[str, Any] = Field(default_factory=dict)
    build_ref_id: int | None = None

    @field_validator("policy")
    @classmethod
    def _valida_policy(cls, v: dict[str, Any]) -> dict[str, Any]:
        return Policy.model_validate(v).model_dump(mode="json")

    @field_validator("observabilidade")
    @classmethod
    def _valida_obs(cls, v: dict[str, Any]) -> dict[str, Any]:
        return Observabilidade.model_validate(v).model_dump(mode="json")


class AgenteRead(BaseModel):
    model_config = _COMMON

    id: int
    equipe_id: int
    nome: str
    papel: str
    modelo: str
    consumer_id: str | None = None
    policy: dict[str, Any]
    observabilidade: dict[str, Any]
    build_ref_id: int | None = None


class PrincipalGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=4, pattern=r"^lcs:")
    efeitos: list[Literal["leitura", "delegacao", "read", "delegate"]] = Field(min_length=1)


class PrincipalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str = Field(min_length=1, max_length=100)
    modelo: str = Field(min_length=1, max_length=100)
    objetivo: str = Field(default="", max_length=300)
    perfil_papel_id: int | None = None
    policy: dict[str, Any] = Field(default_factory=dict)
    skills: list[str] = Field(default_factory=list)
    equipes: list[PrincipalGrant] = Field(default_factory=list)
    agentes: list[PrincipalGrant] = Field(default_factory=list)

    @field_validator("policy")
    @classmethod
    def _valida_policy(cls, valor: dict[str, Any]) -> dict[str, Any]:
        return Policy.model_validate(valor).model_dump(mode="json")


class PrincipalUpdate(PrincipalCreate):
    pass


class PrincipalRead(BaseModel):
    model_config = _COMMON

    id: str
    nome: str
    tipo: Literal["coordenador"]
    modelo: str
    objetivo: str
    perfil_papel_id: int | None = None
    policy: dict[str, Any]
    skills: list[str]
    aceite_pendente: bool = False


class EscopoItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tipo: Literal["team", "agent"]
    efeitos: list[str]
    status: Literal["allowed", "denied", "unavailable"] | None = None
    origem: str | None = None
    motivo: str | None = None


class PrincipalEscopoRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    principal_id: str
    solicitado: list[EscopoItem]
    autorizado: list[EscopoItem]
    indisponivel: list[EscopoItem]
    negado: list[EscopoItem] = Field(default_factory=list)
    decisoes: list[EscopoItem] = Field(default_factory=list)
    aceite_pendente: bool
    comando_de_aceite: str | None = None


class PrincipalSessaoRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sessao_id: str
    principal_id: str
    papel: Literal["coordenador"]
    token: str
    escopo: PrincipalEscopoRead
    modelo_efetivo: str
    tools_efetivas: list[str]
    configuracao_digest: str


class PrincipalMensagemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texto: str = Field(min_length=1, max_length=20_000)


class PrincipalMensagemRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sessao_id: str
    principal_id: str
    resposta: str
    modelo_efetivo: str
    tools_efetivas: list[str]
    context_ref: dict[str, Any]
    unknowns: list[str]
    execucao_id: str


class PrincipalDelegacaoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destino_id: str = Field(min_length=4, pattern=r"^lcs:")
    referencias: list[str] = Field(min_length=1, max_length=50)


class PrincipalDelegacaoRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destino_id: str
    referencias: list[str]
    autorizacao: EscopoItem


class ChatCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equipe_id: int
    objetivo: str = Field(min_length=1, max_length=100)


class ChatRead(BaseModel):
    model_config = _COMMON

    id: int
    equipe_id: int
    objetivo: str
    thread_id: str
    snapshot_digest: str
    estado: str
    agentes: list[int]


class MensagemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texto: str = Field(min_length=1, max_length=8000)


class RetomadaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisao: Literal["approve", "reject"] | None = None
    mensagem: str | None = Field(default=None, max_length=500)
    resposta: str | None = Field(default=None, max_length=4000)


class ChatEventoRead(BaseModel):
    model_config = _COMMON

    id: int
    tipo: str
    dados: dict[str, Any]


class EventosRead(BaseModel):
    eventos: list[ChatEventoRead]


class ObjetivoCreate(BaseModel):
    model_config = _COMMON

    nome: str = Field(pattern=ID_MOTOR.pattern)
    perfil_contexto: str | None = Field(default=None, pattern=ID_MOTOR.pattern)
    policy: dict[str, Any] | None = None
    modo: str = Field(default="agentico", min_length=1, max_length=10)
    instrucoes_ref_id: int | None = None

    @field_validator("modo")
    @classmethod
    def _valida_modo(cls, v: str) -> str:
        if v not in ("agentico", "rotina"):
            raise ValueError("modo deve ser 'agentico' ou 'rotina'")
        return v

    @field_validator("policy")
    @classmethod
    def _valida_policy(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is None:
            return None
        return Policy.model_validate(v).model_dump(mode="json")


class ObjetivoRead(BaseModel):
    model_config = _COMMON

    id: int
    agente_id: int
    nome: str
    perfil_contexto: str | None = None
    policy: dict[str, Any] | None = None
    modo: str
    instrucoes_ref_id: int | None = None


class ObjetivoComandoCreate(BaseModel):
    model_config = _COMMON

    comando_id: int
    participacao: str = Field(default="include", min_length=1, max_length=7)
    obrigatorio: bool = False

    @field_validator("participacao")
    @classmethod
    def _valida_participacao(cls, v: str) -> str:
        if v not in ("include", "exclude"):
            raise ValueError("participacao deve ser 'include' ou 'exclude'")
        return v

    @model_validator(mode="after")
    def _valida_exclude(self) -> ObjetivoComandoCreate:
        if self.participacao == "exclude" and self.obrigatorio:
            raise ValueError("Uma tool excluída não pode ser obrigatória")
        return self


class ObjetivoComandoRead(BaseModel):
    model_config = _COMMON

    objetivo_id: int
    comando_id: int
    participacao: str
    obrigatorio: bool


class CapacidadeCreate(BaseModel):
    model_config = _COMMON

    nome: str = Field(min_length=1, max_length=120)
    tipo: str = Field(min_length=1, max_length=30)
    verificacao: dict[str, Any]
    descricao: str = ""

    @model_validator(mode="after")
    def _valida_verificacao(self) -> CapacidadeCreate:
        verif = validar_verificacao(self.verificacao)
        if verif.tipo != self.tipo:
            raise ValueError(
                f"tipo='{self.tipo}' diverge de verificacao.tipo='{verif.tipo}'"
            )
        return self


class CapacidadeRead(BaseModel):
    model_config = _COMMON

    id: int
    nome: str
    tipo: str
    verificacao: dict[str, Any]
    descricao: str


class AgenteCapacidadeCreate(BaseModel):
    model_config = _COMMON

    capacidade_id: int
    obrigatorio: bool = True


class AgenteCapacidadeRead(BaseModel):
    model_config = _COMMON

    agente_id: int
    capacidade_id: int
    obrigatorio: bool


class InvarianteCreate(BaseModel):
    model_config = _COMMON

    codigo: str = Field(min_length=1, max_length=100)
    enunciado: str = Field(min_length=1)
    tier: str | None = Field(default=None, max_length=30)
    status: str = Field(default="RATIFIED", min_length=1, max_length=30)
    forbids_patterns: list[str] = Field(default_factory=list)
    regras: list[dict[str, Any]] = Field(default_factory=list)
    origem: str | None = None

    @field_validator("regras")
    @classmethod
    def _valida_regras(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return validar_regras_invariante(v)


class InvarianteRead(BaseModel):
    model_config = _COMMON

    id: int
    codigo: str
    enunciado: str
    tier: str | None = None
    status: str
    forbids_patterns: list[str]
    regras: list[dict[str, Any]]
    origem: str | None = None
    executavel: bool


class EquipeInvarianteCreate(BaseModel):
    model_config = _COMMON

    invariante_id: int


class EquipeInvarianteRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equipe_id: int
    invariante_id: int


class ProjecaoRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo: str
    gerada_em: str
    digest: str
    itens: list[dict[str, Any]]
    total: int


# Resolve forward references para geração de OpenAPI
CategoriaCreate.model_rebuild()
CategoriaUpdate.model_rebuild()
CategoriaRead.model_rebuild()
SubGrupoCreate.model_rebuild()
SubGrupoUpdate.model_rebuild()
SubGrupoRead.model_rebuild()
ComandoCreate.model_rebuild()
ComandoUpdate.model_rebuild()
ComandoRead.model_rebuild()
ComandoClassificacaoUpdate.model_rebuild()
RelacaoCreate.model_rebuild()
RelacaoUpdate.model_rebuild()
RelacaoRead.model_rebuild()
EquipeCreate.model_rebuild()
EquipeUpdate.model_rebuild()
EquipeRead.model_rebuild()
FonteCreate.model_rebuild()
FonteUpdate.model_rebuild()
FonteRead.model_rebuild()
GrupoPersonalizadoCreate.model_rebuild()
GrupoPersonalizadoUpdate.model_rebuild()
GrupoPersonalizadoRead.model_rebuild()
ErroDetalhe.model_rebuild()
ErroResposta.model_rebuild()
