"""Escolha da fonte de skills da equipe e seleções do Langfuse (S8c).

``skills/fontes.yaml`` escolhe quais skills vêm do Langfuse e como (``fixo`` com versão e
``sha256``, ou ``rotulo``). Ele muda o que entra no prompt, então é arquivo de segurança:
só vale com aceite local do mesmo conteúdo lido.

    versao: 1
    langfuse:
      ancoragem: {modo: rotulo, rotulo: production}
      revisao: {modo: fixo, versao: "3", sha256: "sha256:<64 hex>"}
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.orm import Session

from langchain_seif.policy import Adaptadores
from langchain_seif.skills.fontes import FonteDeSkills, PastaSkills
from langchain_seif.skills.modelos import SelecaoSkill
from langchain_seif.skills.validador import ErroSkill

ARQUIVO = "skills/fontes.yaml"


class SelecoesSemAceite(ErroSkill):
    """``skills/fontes.yaml`` sem aceite local do conteúdo atual."""


def carregar_selecoes(raiz: Path, sessao: Session | None) -> dict[str, SelecaoSkill]:
    arquivo = Path(raiz) / ARQUIVO
    if not arquivo.is_file() or arquivo.is_symlink():
        return {}
    conteudo = arquivo.read_bytes()
    if sessao is not None:
        from langchain_seif.aceites import digest_aceito

        if digest_aceito(sessao, ARQUIVO) != "sha256:" + hashlib.sha256(conteudo).hexdigest():
            raise SelecoesSemAceite(f"{ARQUIVO} sem aceite local para o conteúdo atual")
    try:
        dados = yaml.safe_load(conteudo.decode("utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise ErroSkill(f"{ARQUIVO}: YAML inválido") from exc
    if not isinstance(dados, dict) or dados.get("versao") != 1:
        raise ErroSkill(f"{ARQUIVO} deve ser um mapa com versao: 1")
    bruto = dados.get("langfuse") or {}
    if not isinstance(bruto, dict):
        raise ErroSkill(f"{ARQUIVO}: 'langfuse' deve mapear nome → seleção")
    from langchain_seif.skills.langfuse import validar_nome_skill

    for nome in bruto:
        validar_nome_skill(str(nome))
    try:
        return {str(nome): SelecaoSkill.model_validate(sel) for nome, sel in bruto.items()}
    except ValueError as exc:
        raise ErroSkill(f"{ARQUIVO}: seleção inválida ({exc})") from exc


class RotuloEmProducao(ErroSkill):
    """C1: produção só aceita skill ``fixo``."""


def em_producao() -> bool:
    from langchain_seif.config import get_settings

    return get_settings().AMBIENTE == "producao"


def exigir_fixo_em_producao(selecoes: dict[str, SelecaoSkill]) -> None:
    if not em_producao():
        return
    por_rotulo = sorted(n for n, s in selecoes.items() if s.modo == "rotulo")
    if por_rotulo:
        raise RotuloEmProducao(
            f"Em produção as skills precisam ser 'fixo' (versão e sha256): {', '.join(por_rotulo)}"
        )


def fonte_de_skills(
    raiz: Path | None,
    adaptadores: Adaptadores | dict[str, Any] | None,
    sessao: Session | None,
    *,
    observador: Any = None,
) -> FonteDeSkills | None:
    if raiz is None:
        return None
    config = (
        adaptadores if isinstance(adaptadores, Adaptadores)
        else Adaptadores.model_validate(adaptadores or {})
    )
    if config.skills == "langfuse":
        from langchain_seif.skills.langfuse import LangfuseSkills

        selecoes = carregar_selecoes(raiz, sessao)
        exigir_fixo_em_producao(selecoes)
        return LangfuseSkills(selecoes, observador=observador)
    return PastaSkills(Path(raiz) / "skills")


def selecoes_do_release(manifesto: Any) -> dict[str, SelecaoSkill]:
    """Seleções do Langfuse fixadas num ``ReleaseManifest`` (modo ``fixo`` verifica o sha256)."""
    return {ref.id: ref.selecao for ref in manifesto.skills if ref.fonte == "langfuse"}
