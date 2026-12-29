"""Runtime de grafo montado a partir da composição persistida no projeto."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from langchain_seif.config import MSG_MODELO_NAO_CONFIGURADO, api_key_para_modelo, get_settings
from langchain_seif.projects import abrir_projeto
from langchain_seif.seif_context_delivery import (
    GovernedContextModel,
    governed_ollama_model,
    is_local_ollama_endpoint,
)
from langchain_seif.skills import PastaSkills, SkillsPromptMiddleware, skills_tools


def criar_grafo(equipe_id: int, *, projeto_dir: str | Path | None = None, model: Any = None):
    raiz = Path(abrir_projeto(projeto_dir)["caminho"])
    settings = get_settings()
    if model is None:
        if not settings.LLM_MODEL:
            raise RuntimeError(MSG_MODELO_NAO_CONFIGURADO)
        if is_local_ollama_endpoint(settings.LLM_BASE_URL):
            model = governed_ollama_model(settings)
        else:
            api_key = api_key_para_modelo(settings.LLM_BASE_URL, settings.LLM_API_KEY)
            try:
                model = ChatOpenAI(
                    model=settings.LLM_MODEL,
                    base_url=settings.LLM_BASE_URL.strip() or None,
                    api_key=api_key,
                )
            except Exception as exc:
                if api_key is None and not os.environ.get("OPENAI_API_KEY", "").strip():
                    raise RuntimeError(MSG_MODELO_NAO_CONFIGURADO) from exc
                raise RuntimeError(
                    f"Erro ao inicializar modelo ({type(exc).__name__}). "
                    "Verifique LLM_BASE_URL, LLM_MODEL e LLM_API_KEY."
                ) from exc
    if isinstance(model, GovernedContextModel):
        model = model.for_agent()
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.services.composicao_toolkits import ferramentas_composicao

    with criar_sessao_local()() as sessao:
        tools = ferramentas_composicao(sessao, equipe_id)
    fonte_skills = PastaSkills(raiz / "skills")
    tools.extend(skills_tools(fonte_skills))
    return create_agent(
        model=model,
        tools=tools,
        middleware=[SkillsPromptMiddleware(fonte_skills)],
    )
