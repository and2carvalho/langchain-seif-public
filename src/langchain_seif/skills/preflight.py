"""Preflight somente leitura para referências de skill em um release."""

from __future__ import annotations

from langchain_seif.skills.fontes import FonteDeSkills
from langchain_seif.skills.modelos import SelecaoSkill


def skill_valida(nome: str, selecao: SelecaoSkill, fonte: FonteDeSkills) -> dict[str, str | bool]:
    try:
        manifesto = fonte.manifesto(nome, selecao)
    except (OSError, ValueError) as exc:
        return {"ok": False, "nome": nome, "erro": str(exc)}
    return {"ok": True, "nome": manifesto.nome, "digest": manifesto.digest}
