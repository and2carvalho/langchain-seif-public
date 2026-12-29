"""Referências aceitas a releases que integram um projeto composto."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from sqlalchemy.orm import Session

from langchain_seif.aceites import (
    ARQUIVO_MEMBROS,
    DIGEST_ARQUIVO_AUSENTE,
    digest_aceito,
    verificar_sessao_do_projeto,
)


class MembroProjeto(BaseModel):
    """Âncora declarada para o diretório de um release."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    caminho: str
    digest_esperado: Annotated[str, StringConstraints(pattern=r"^sha256:[a-f0-9]{64}$")]
    papel: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

    @field_validator("caminho")
    @classmethod
    def caminho_relativo(cls, valor: str) -> str:
        caminho = PurePosixPath(valor)
        if (not caminho.parts or caminho.is_absolute() or caminho.name == ".."
                or caminho.as_posix() != valor or any(c in valor for c in "\\:\0")):
            raise ValueError("caminho deve ser relativo, em formato POSIX, e apontar para um release")
        partes = caminho.parts
        primeira_pasta = next(i for i, parte in enumerate(partes) if parte != "..")
        if ".." in partes[primeira_pasta:]:
            raise ValueError("use '..' somente no início de um caminho de membro")
        return valor


def ler_membros(raiz: Path, sessao: Session) -> list[MembroProjeto]:
    """Lê `membros.yaml` após conferir sua versão no registro de aceites do projeto."""
    verificar_sessao_do_projeto(raiz, sessao)
    arquivo = raiz / ARQUIVO_MEMBROS
    aceito = digest_aceito(sessao, ARQUIVO_MEMBROS)
    if arquivo.is_symlink() or (arquivo.exists() and not arquivo.is_file()):
        raise ValueError("membros.yaml deve ser um arquivo regular do projeto")
    try:
        conteudo = arquivo.read_bytes()
    except FileNotFoundError:
        if aceito not in {None, DIGEST_ARQUIVO_AUSENTE}:
            raise ValueError("membros.yaml ausente: remoção pendente de aceite local")
        return []
    if aceito != "sha256:" + hashlib.sha256(conteudo).hexdigest():
        raise ValueError("membros.yaml pendente de aceite local")

    try:
        dados = yaml.safe_load(conteudo)
    except yaml.YAMLError as exc:
        raise ValueError("membros.yaml inválido") from exc
    if isinstance(dados, dict) and set(dados) == {"membros"}:
        dados = dados["membros"]
    if not isinstance(dados, list) or not dados:
        raise ValueError("membros.yaml deve declarar uma lista não vazia de membros")
    membros = [MembroProjeto.model_validate(item) for item in dados]
    if len({membro.caminho for membro in membros}) != len(membros):
        raise ValueError("membros.yaml repete o caminho de um release")
    return membros
