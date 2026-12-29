"""Importadores de formato estrangeiro (S21): só leitura da origem, só proposta.

``propor_de_context_project``: projeto de contexto do workstation
(``seif-context-workstation.project.v1``, arquivo ``context-project.json``).
``propor_de_openbot_pack``: pacote ``seif.openbot-pack.v1`` (pasta, ZIP ou JSON).

Nenhum importador aplica nada: a proposta (``langchain-seif.proposta-importacao.v1``) é um
documento que o operador revisa e copia. Não nasce liberação, tool, fonte ativa nem aceite.
"""

from langchain_seif.adaptadores.estrangeiros.comum import (
    FORMATO_PROPOSTA,
    FormatoEstrangeiroInvalido,
)
from langchain_seif.adaptadores.estrangeiros.context_project import propor_de_context_project
from langchain_seif.adaptadores.estrangeiros.openbot_pack import propor_de_openbot_pack

__all__ = [
    "FORMATO_PROPOSTA",
    "FormatoEstrangeiroInvalido",
    "propor_de_context_project",
    "propor_de_openbot_pack",
]
