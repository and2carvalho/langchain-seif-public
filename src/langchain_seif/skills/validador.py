"""Validação Agent Skills e cálculo estável do digest do pacote de arquivos."""

from __future__ import annotations

import re
import warnings
from pathlib import Path
from typing import Any

import yaml

from langchain_seif.canonico import digest_manifesto_pasta, registros_pasta
from langchain_seif.skills.modelos import SkillArquivo, SkillManifesto

_NOME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_CAMPOS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


class ErroSkill(ValueError):
    """Manifesto ou diretório de skill inválido."""


class SkillAdulterada(ErroSkill):
    """O digest fixado não corresponde aos arquivos atuais."""


def _separar_frontmatter(conteudo: str) -> tuple[dict[str, Any], str]:
    linhas = conteudo.splitlines()
    if not linhas or linhas[0].strip() != "---":
        raise ErroSkill("SKILL.md deve começar com frontmatter YAML delimitado por ---")
    try:
        fim = next(i for i in range(1, len(linhas)) if linhas[i].strip() == "---")
    except StopIteration as exc:
        raise ErroSkill("Frontmatter YAML sem delimitador de fechamento") from exc
    try:
        metadata = yaml.safe_load("\n".join(linhas[1:fim])) or {}
    except yaml.YAMLError as exc:
        raise ErroSkill(f"Frontmatter YAML inválido: {exc}") from exc
    if not isinstance(metadata, dict):
        raise ErroSkill("Frontmatter deve ser um mapa YAML")
    desconhecidos = set(metadata) - _CAMPOS
    if desconhecidos:
        raise ErroSkill(f"Campos de frontmatter não suportados: {sorted(desconhecidos)}")
    return metadata, "\n".join(linhas[fim + 1 :]).lstrip("\n")


def _digest_registros(arquivos: list[SkillArquivo]) -> str:
    return digest_manifesto_pasta(arquivo.model_dump(mode="json") for arquivo in arquivos)


def validar_skill(diretorio: str | Path) -> SkillManifesto:
    raiz = Path(diretorio).absolute()
    if raiz.is_symlink() or (raiz / "SKILL.md").is_symlink():
        raise ErroSkill(f"Symlink na skill: {raiz}")
    skill_md = raiz / "SKILL.md"
    if not skill_md.is_file():
        raise ErroSkill(f"Skill sem SKILL.md: {raiz}")
    conteudo = skill_md.read_text(encoding="utf-8")
    meta, _ = _separar_frontmatter(conteudo)
    nome = meta.get("name")
    descricao = meta.get("description")
    if not isinstance(nome, str) or not 1 <= len(nome) <= 64 or not _NOME.fullmatch(nome) or "--" in nome:
        raise ErroSkill("name deve ter 1-64 caracteres minúsculos, números ou hífen simples")
    if nome != raiz.name:
        raise ErroSkill("name deve coincidir com o nome da pasta da skill")
    if not isinstance(descricao, str) or not 1 <= len(descricao) <= 1024:
        raise ErroSkill("description deve conter de 1 a 1024 caracteres")
    compat = meta.get("compatibility")
    if compat is not None and (not isinstance(compat, str) or not 1 <= len(compat) <= 500):
        raise ErroSkill("compatibility deve conter de 1 a 500 caracteres")
    meta_extra = meta.get("metadata", {})
    if not isinstance(meta_extra, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in meta_extra.items()
    ):
        raise ErroSkill("metadata deve mapear textos para textos")
    allowed_tools = meta.get("allowed-tools")
    if allowed_tools is not None and not isinstance(allowed_tools, str):
        raise ErroSkill("allowed-tools deve ser uma string separada por espaços")
    license_value = meta.get("license")
    if license_value is not None and not isinstance(license_value, str):
        raise ErroSkill("license deve ser texto")

    try:
        itens = registros_pasta(raiz, sorted(raiz.rglob("*")))
    except ValueError as exc:
        raise ErroSkill(str(exc)) from exc
    registros = [SkillArquivo(**item) for item in itens]
    for registro in registros:
        relativo = registro.caminho
        if relativo == "SKILL.md" and len(conteudo.splitlines()) > 500:
            warnings.warn("SKILL.md ultrapassa 500 linhas", stacklevel=2)
        partes = Path(relativo).parts
        if len(partes) > 2 and partes[0] in {"references", "scripts", "assets"}:
            warnings.warn(f"referência aninhada em mais de um nível: {relativo}", stacklevel=2)
    digest = _digest_registros(registros)
    return SkillManifesto(
        nome=nome,
        descricao=descricao,
        licenca=license_value,
        compatibilidade=compat,
        metadata=meta_extra,
        allowed_tools=allowed_tools,
        arquivos=tuple(registros),
        digest=digest,
    )


def corpo_skill(conteudo: str) -> str:
    return _separar_frontmatter(conteudo)[1]
