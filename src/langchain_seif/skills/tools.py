"""Tools de leitura progressiva; frontmatter não concede ferramentas."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from langchain_seif.skills.fontes import FonteDeSkills
from langchain_seif.skills.modelos import SelecaoSkill


def skills_tools(
    fonte: FonteDeSkills,
    *,
    selecoes: dict[str, SelecaoSkill] | None = None,
    limite_retorno: int = 20_000,
) -> list[BaseTool]:
    selecoes = selecoes or {}

    @tool("listar_skills")
    def listar_skills() -> str:
        """Lista nomes e descrições das skills disponíveis no projeto."""
        manifestos = fonte.listar()
        return "\n".join(f"- {item.nome}: {item.descricao}" for item in manifestos)

    @tool("ler_skill")
    def ler_skill(nome: str, caminho: str = "SKILL.md") -> str:
        """Lê o corpo de uma skill ou um arquivo de referência sob demanda."""
        texto = fonte.ler(nome, caminho, selecoes.get(nome))
        texto = texto[:limite_retorno]
        return f"<skill-content name={nome!r} path={caminho!r}>\n{texto}\n</skill-content>"

    return [listar_skills, ler_skill]
