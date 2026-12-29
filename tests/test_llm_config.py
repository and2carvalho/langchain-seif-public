"""Tests for OpenAI-compatible model configuration (LLM_BASE_URL, LLM_MODEL, loopback Ollama)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from langchain_seif.config import api_key_para_modelo, get_settings, is_loopback_http_url
from langchain_seif.graph import _modelo_padrao
from langchain_seif.persistencia import embeddings_configuradas


def test_is_loopback_http_url():
    assert is_loopback_http_url("http://127.0.0.1:11434/v1") is True
    assert is_loopback_http_url("http://localhost:11434/v1") is True
    assert is_loopback_http_url("http://[::1]:11434/v1") is True
    assert is_loopback_http_url("http://127.0.0.1:8080/v1") is True
    assert is_loopback_http_url("https://api.openai.com/v1") is False
    assert is_loopback_http_url("https://127.0.0.1:11434/v1") is False
    assert is_loopback_http_url("http://example.com/v1") is False
    assert is_loopback_http_url("http://contato@seifprotocol.com/v1") is False
    assert is_loopback_http_url("http://localhost.evil.com/v1") is False
    assert is_loopback_http_url("") is False


def test_api_key_para_modelo_fail_closed_for_remote():
    assert api_key_para_modelo("http://127.0.0.1:11434/v1", "") == "local-ollama"
    assert api_key_para_modelo("http://127.0.0.1:11434/v1", "   ") == "local-ollama"
    assert api_key_para_modelo("http://127.0.0.1:11434/v1", "custom") == "custom"
    assert api_key_para_modelo("https://api.example.com/v1", "") is None
    assert api_key_para_modelo("https://api.example.com/v1", "   ") is None
    assert api_key_para_modelo("", "") is None
    assert api_key_para_modelo("https://api.example.com/v1", "sk-test") == "sk-test"


def test_modelo_padrao_ollama_local_sem_chave(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        agente = SimpleNamespace(modelo="gpt-4o-mini")
        modelo = _modelo_padrao(agente)
        assert modelo.model_name == "qwen2.5"
        assert str(modelo.openai_api_base).rstrip("/") == "http://127.0.0.1:11434/v1"
        assert modelo.openai_api_key.get_secret_value() == "local-ollama"
    finally:
        get_settings.cache_clear()


def test_modelo_padrao_remoto_sem_chave_falha_com_orientacao(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "some-model")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        agente = SimpleNamespace(modelo="gpt-4o-mini")
        with pytest.raises(RuntimeError, match="LLM_API_KEY") as exc_info:
            _modelo_padrao(agente)
        assert "LLM_BASE_URL=http://127.0.0.1:11434/v1" in str(exc_info.value)
        assert "qwen2.5" in str(exc_info.value)
    finally:
        get_settings.cache_clear()


def test_embeddings_configuradas_usa_loopback_sem_chave(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
    monkeypatch.setenv("EMBEDDING_DIMS", "768")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        resultado = embeddings_configuradas()
        assert resultado is not None
        _, dims = resultado
        assert dims == 768
    finally:
        get_settings.cache_clear()
