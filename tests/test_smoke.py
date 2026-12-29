"""Teste de fumaça: configurações carregam e o ambiente de teste funciona.

Não lê valores fixos do `.env` local, para não quebrar se alguém alterar
esse arquivo. Apenas confere que as configurações existem e que
``require_seif_node`` falha com mensagem clara quando ausente.
"""

import pytest

from langchain_seif.config import get_settings, require_seif_node


def test_settings_carregam():
    settings = get_settings()
    assert settings.SEIF_BIN == "seif"
    assert isinstance(settings.SEIF_WORKSPACE, str) and settings.SEIF_WORKSPACE  # o .env local pode mudar
    from langchain_seif.config import Settings

    assert Settings(_env_file=None).SEIF_WORKSPACE == "."  # padrão: o diretório atual
    assert settings.SEIF_CTX_PROJECT == "context"
    assert settings.DATABASE_URL.endswith("/.langchain-seif/projeto.sqlite")


def test_require_seif_node_falha_sem_node(monkeypatch):
    monkeypatch.delenv("SEIF_NODE", raising=False)
    # Força recriação das settings sem SEIF_NODE.
    from langchain_seif import config as config_module

    config_module.get_settings.cache_clear()
    settings = config_module.Settings(_env_file=None)
    settings.SEIF_NODE = None
    with pytest.raises(RuntimeError, match="SEIF_NODE"):
        require_seif_node()
