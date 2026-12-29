"""Montagem de toolkits por projeto, respeitando liberações do catálogo."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, BaseToolkit
from pydantic import ConfigDict
from sqlalchemy import select

from langchain_seif.langchain_tools import construir_tool
from langchain_seif.models import Comando, Fonte, ToolkitRecord, toolkit_fonte


class Toolkit(BaseToolkit):
    """Visão executável de um toolkit persistido."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    toolkit_id: int
    sessao: Any

    def get_tools(self) -> list[BaseTool]:
        registro = self.sessao.get(ToolkitRecord, self.toolkit_id)
        if registro is None:
            return []
        associacoes = self.sessao.execute(
            select(toolkit_fonte.c.fonte_id, toolkit_fonte.c.filtro_categorias).where(
                toolkit_fonte.c.toolkit_id == registro.id
            )
        ).all()
        tools: list[BaseTool] = []
        for fonte_id, categorias in associacoes:
            fonte = self.sessao.get(Fonte, fonte_id)
            if fonte is None or fonte.estado != "liberado":
                continue
            consulta = select(Comando).where(
                Comando.fonte_id == fonte_id,
                Comando.liberacao == "liberado",
                Comando.efeito_classificado.is_(True),
                Comando.obsoleto.is_(False),
            )
            if categorias:
                consulta = consulta.where(Comando.categoria_id.in_(categorias))
            for comando in self.sessao.scalars(consulta):
                try:
                    tools.append(construir_tool(comando))
                except (PermissionError, ValueError):
                    continue
        return tools


def garantir_toolkit_seif() -> ToolkitRecord:
    """Cria o toolkit padrão e sua fonte própria no banco do projeto."""
    from langchain_seif.database import criar_sessao_local

    with criar_sessao_local()() as sessao:
        fonte = sessao.scalar(select(Fonte).where(Fonte.nome == "seif"))
        if fonte is None:
            fonte = Fonte(
                nome="seif", tipo="mcp-stdio", transporte="stdio",
                binario="seif", comando="seif", args=["mcp", "serve"],
                confianca="proprio", estado="liberado",
                env_refs=["SEIF_NODE", "PATH", "HOME"],
            )
            sessao.add(fonte)
            sessao.flush()
        registro = sessao.scalar(select(ToolkitRecord).where(ToolkitRecord.nome == "seif"))
        if registro is None:
            registro = ToolkitRecord(nome="seif", descricao="Ferramentas do SEIF")
            registro.fontes.append(fonte)
            sessao.add(registro)
        sessao.commit()
        sessao.refresh(registro)
        return registro
