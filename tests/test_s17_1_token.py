"""Token de operador: permissão do arquivo e `projeto token gerar` (S17.1)."""

import os
import stat

import pytest
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.token_operador import (
    ARQUIVO_TOKEN_OPERADOR,
    gerar_token_operador,
    token_operador_do_projeto,
)


@pytest.fixture
def raiz(tmp_path, monkeypatch):
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    from langchain_seif.config import get_settings
    get_settings.cache_clear()
    (tmp_path / ".langchain-seif").mkdir()
    yield tmp_path
    get_settings.cache_clear()


@pytest.mark.parametrize("modo", [0o640, 0o604, 0o660, 0o644, 0o666, 0o607])
def test_recusa_token_com_bits_de_grupo_ou_outros(raiz, modo):
    arquivo = raiz / ".langchain-seif" / ARQUIVO_TOKEN_OPERADOR
    arquivo.write_text("segredo\n")
    arquivo.chmod(modo)
    with pytest.raises(ValueError, match="grupo ou outros"):
        token_operador_do_projeto(raiz)


@pytest.mark.parametrize("modo", [0o600, 0o400])
def test_aceita_token_restrito_ao_dono(raiz, modo):
    arquivo = raiz / ".langchain-seif" / ARQUIVO_TOKEN_OPERADOR
    arquivo.write_text("segredo\n")
    arquivo.chmod(modo)
    assert token_operador_do_projeto(raiz) == "segredo"


def test_symlink_continua_recusado(raiz):
    alvo = raiz / "alvo"
    alvo.write_text("segredo\n")
    alvo.chmod(0o600)
    (raiz / ".langchain-seif" / ARQUIVO_TOKEN_OPERADOR).symlink_to(alvo)
    with pytest.raises(ValueError, match="arquivo regular"):
        token_operador_do_projeto(raiz)


def test_gerar_grava_0600_e_o_token_e_lido_de_volta(raiz):
    token = gerar_token_operador(raiz)
    arquivo = raiz / ".langchain-seif" / ARQUIVO_TOKEN_OPERADOR
    assert len(token) >= 43
    assert stat.S_IMODE(arquivo.stat().st_mode) == 0o600
    assert token_operador_do_projeto(raiz) == token


def test_gerar_recusa_se_existe_e_rotacionar_troca(raiz):
    primeiro = gerar_token_operador(raiz)
    with pytest.raises(ValueError, match="rotacionar"):
        gerar_token_operador(raiz)
    assert token_operador_do_projeto(raiz) == primeiro
    segundo = gerar_token_operador(raiz, rotacionar=True)
    assert segundo != primeiro
    assert token_operador_do_projeto(raiz) == segundo
    assert sorted(os.listdir(raiz / ".langchain-seif")) == [ARQUIVO_TOKEN_OPERADOR]


def test_gerar_recusa_pasta_symlink(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    projeto = tmp_path / "p"
    projeto.mkdir()
    (projeto / ".langchain-seif").symlink_to(real)
    with pytest.raises(ValueError):
        gerar_token_operador(projeto)


def test_cli_gera_uma_vez_e_rotacao_pede_confirmacao(raiz, monkeypatch):
    from langchain_seif.cli import _abrir_ou_falhar  # noqa: F401
    monkeypatch.setattr("langchain_seif.cli._abrir_ou_falhar", lambda projeto: raiz)
    runner = CliRunner()
    r = runner.invoke(app, ["projeto", "token", "gerar"])
    assert r.exit_code == 0, r.output
    token = token_operador_do_projeto(raiz)
    assert token in r.output
    r = runner.invoke(app, ["projeto", "token", "gerar"])
    assert r.exit_code != 0 and token not in r.output
    r = runner.invoke(app, ["projeto", "token", "gerar", "--rotacionar"], input="n\n")
    assert r.exit_code != 0
    assert token_operador_do_projeto(raiz) == token
    r = runner.invoke(app, ["projeto", "token", "gerar", "--rotacionar"], input="y\n")
    assert r.exit_code == 0, r.output
    assert token_operador_do_projeto(raiz) != token
