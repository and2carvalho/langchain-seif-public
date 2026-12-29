"""Modelos imutáveis do manifesto e da referência versionada de skill."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SkillArquivo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    caminho: str
    sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    tamanho: int = Field(ge=0)


ALLOWED_TOOLS_DECISION_ID = "c20-decision-2026-12-28-sweep-lote-2#27"


class SkillManifesto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str
    descricao: str
    licenca: str | None = None
    compatibilidade: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
    # Dica não autoritativa: uma skill nunca concede nem estreita tools (ALLOWED_TOOLS_DECISION_ID).
    allowed_tools: str | None = None
    arquivos: tuple[SkillArquivo, ...]
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class SelecaoSkill(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    modo: Literal["fixo", "rotulo"]
    versao: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    rotulo: str | None = None

    @model_validator(mode="after")
    def validar_referencia(self) -> SelecaoSkill:
        if self.modo == "fixo" and self.sha256 is None:
            raise ValueError("Seleção fixo exige sha256")
        if self.modo == "rotulo" and not self.rotulo:
            raise ValueError("Seleção rotulo exige rotulo")
        return self
