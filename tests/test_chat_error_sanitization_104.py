"""Regression tests for langchain-seif#104: sanitized chat errors without host paths and --debug."""

from __future__ import annotations

from helpers_agente import Cenario
from typer.testing import CliRunner

from langchain_seif import cli
from langchain_seif.config import get_settings


def _preparar_equipe(projeto_isolado, sessao):
    c = Cenario(sessao, consumer="assistant")
    c.objetivo.nome = "answer"
    (projeto_isolado / "context" / "assistant" / "answer").mkdir(parents=True, exist_ok=True)
    (projeto_isolado / "context" / "assistant" / "answer" / "welcome.md").write_text("ok", encoding="utf-8")
    sessao.commit()
    return c


def test_sanitizar_erro_cli_remove_caminhos_absolutos():
    p_vol = "/" + "Volumes/ExampleHost/secret/project/file.py"
    p_usr = "/" + "Users/example/venv/lib/python3.12/site-packages/pkg.py"
    p_root = "/" + "root/.env"
    p_file = "file://" + "/" + "Users/a/b.py"
    p_home = "~" + "/proj/.env"
    p_win = "C:\\" + "Users\\bob\\secret.txt"
    p_space = "'/" + "Users/a/my file.py'"
    exc = RuntimeError(
        f"Falha ao abrir {p_vol}, {p_usr}, {p_root}, {p_file}, '{p_home}', {p_win} e {p_space}"
    )
    msg = cli._sanitizar_erro_cli(exc)
    for vazamento in (
        "ExampleHost",
        "example/venv",
        "root/.env",
        "file://",
        "proj/.env",
        "bob\\secret.txt",
        "my file.py",
    ):
        assert vazamento not in msg, f"vazou {vazamento!r} em {msg!r}"
    assert "<caminho>" in msg
    assert cli._sanitizar_erro_cli(RuntimeError("")) == "RuntimeError"
    assert len(cli._sanitizar_erro_cli(RuntimeError("x" * 500))) == 300


def test_chat_loop_erro_inesperado_sanitizado_sem_traceback(projeto_isolado, sessao, monkeypatch):
    c = _preparar_equipe(projeto_isolado, sessao)
    from helpers_agente import FakeChat

    monkeypatch.setattr(cli, "_FABRICA_MODELO", lambda _a: FakeChat(messages=iter([])))
    p_cred = "/" + "root/privado/credenciais.json"

    def _falhar_envio(*_args, **_kwargs):
        raise OSError(f"falha em {p_cred}")

    monkeypatch.setattr(cli.chats if hasattr(cli, "chats") else __import__("langchain_seif.services.chats", fromlist=["enviar_mensagem"]), "enviar_mensagem", _falhar_envio)
    res = CliRunner().invoke(
        cli.app,
        ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado)],
        input="oi\n\n",
    )
    assert res.exit_code == 0, res.output
    assert "privado" not in res.output
    assert "Traceback" not in res.output
    assert "<caminho>" in res.output
    assert "--debug" in res.output


def test_chat_sem_llm_api_key_nao_vaza_traceback_nem_caminho(projeto_isolado, sessao, monkeypatch):
    c = _preparar_equipe(projeto_isolado, sessao)
    monkeypatch.setattr(cli, "_FABRICA_MODELO", None)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "")
    get_settings.cache_clear()
    try:
        res = CliRunner().invoke(
            cli.app,
            ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado)],
            input="oi\n\n",
        )
        assert res.exit_code == 1
        assert "Traceback" not in res.output
        assert "Nenhum modelo configurado" in res.output
        assert "LLM_BASE_URL=http://127.0.0.1:11434/v1" in res.output
        assert "LLM_MODEL=qwen2.5" in res.output
        assert "LLM_API_KEY=ollama" in res.output
        assert "docs/publico/instalacao.md" in res.output
        assert ("/" + "Volumes/") not in res.output
        assert ("/" + "Users/") not in res.output
        assert "site-packages" not in res.output
        assert "--debug" in res.output
    finally:
        get_settings.cache_clear()


def test_chat_openai_auth_error_sem_chave_mostra_guia(projeto_isolado, sessao, monkeypatch):
    import httpx
    from openai import AuthenticationError

    c = _preparar_equipe(projeto_isolado, sessao)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "")
    get_settings.cache_clear()

    def _falhar(_agente):
        req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
        resp = httpx.Response(401, request=req)
        raise AuthenticationError("", response=resp, body=None)

    monkeypatch.setattr(cli, "_FABRICA_MODELO", _falhar)
    try:
        res = CliRunner().invoke(
            cli.app,
            ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado)],
            input="oi\n\n",
        )
        assert res.exit_code == 1
        assert "Nenhum modelo configurado" in res.output
        assert "http://127.0.0.1:11434/v1" in res.output
        assert "qwen2.5" in res.output
        assert "ollama" in res.output
        assert "docs/publico/instalacao.md" in res.output
        assert "AuthenticationError" not in res.output
    finally:
        get_settings.cache_clear()


def test_chat_openai_auth_error_com_chave_mostra_falha_autenticacao(projeto_isolado, sessao, monkeypatch):
    import httpx
    from openai import AuthenticationError

    c = _preparar_equipe(projeto_isolado, sessao)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-invalid")
    monkeypatch.setenv("LLM_BASE_URL", "")
    get_settings.cache_clear()

    def _falhar(_agente):
        req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
        resp = httpx.Response(401, request=req)
        raise AuthenticationError("bad key", response=resp, body=None)

    monkeypatch.setattr(cli, "_FABRICA_MODELO", _falhar)
    try:
        res = CliRunner().invoke(
            cli.app,
            ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado)],
            input="oi\n\n",
        )
        assert res.exit_code == 1
        assert "Falha de autenticação no modelo" in res.output
        assert "LLM_BASE_URL" in res.output
        assert "docs/publico/instalacao.md" in res.output
        assert "sk-invalid" not in res.output
    finally:
        get_settings.cache_clear()


def test_graph_modelo_padrao_preserva_tipo_quando_chave_presente(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from langchain_seif import graph

    monkeypatch.setenv("LLM_BASE_URL", "not-a-valid-url")
    monkeypatch.setenv("LLM_MODEL", "custom-model")
    monkeypatch.setenv("LLM_API_KEY", "sk-present")
    get_settings.cache_clear()
    try:
        import langchain_openai

        def _boom(**_kwargs):
            raise ValueError("bad config")

        monkeypatch.setattr(langchain_openai, "ChatOpenAI", _boom)
        with pytest.raises(RuntimeError, match=r"Erro ao inicializar modelo \(ValueError\)"):
            graph._modelo_padrao(SimpleNamespace(modelo=""))
    finally:
        get_settings.cache_clear()


def test_chat_erro_com_caminho_do_host_sanitizado_por_padrao(projeto_isolado, sessao, monkeypatch):
    c = _preparar_equipe(projeto_isolado, sessao)
    p_cfg = "/" + "Volumes/HostPrivado/segredo/config.yaml"

    def _falhar(_agente):
        raise RuntimeError(f"boom em {p_cfg}")

    monkeypatch.setattr(cli, "_FABRICA_MODELO", _falhar)
    res = CliRunner().invoke(
        cli.app,
        ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado)],
        input="oi\n\n",
    )
    assert res.exit_code == 1
    assert "HostPrivado" not in res.output
    assert "Traceback" not in res.output
    assert "<caminho>" in res.output


def test_chat_debug_propaga_excecao(projeto_isolado, sessao, monkeypatch):
    c = _preparar_equipe(projeto_isolado, sessao)

    def _falhar(_agente):
        raise RuntimeError("boom-debug-only")

    monkeypatch.setattr(cli, "_FABRICA_MODELO", _falhar)
    res = CliRunner().invoke(
        cli.app,
        ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado), "--debug"],
        input="oi\n\n",
    )
    assert res.exit_code != 0
    assert isinstance(res.exception, RuntimeError)
    assert "boom-debug-only" in str(res.exception)
