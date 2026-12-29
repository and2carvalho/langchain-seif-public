"""Regression tests for UX journey findings #96 and #97."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local
from langchain_seif.models import Equipe
from langchain_seif.services.preflight import preflight_da_equipe


def test_readme_quickstart_does_not_fail_on_new_project() -> None:
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "projeto descrever --projeto ../meu-projeto" in readme
    assert "\nuv run langchain-seif preflight --equipe 1 --projeto ../meu-projeto\n" not in readme


def test_release_construir_accepts_projeto_flag() -> None:
    runner = CliRunner()
    res = runner.invoke(app, ["release", "construir", "--help"])
    assert res.exit_code == 0
    assert "--projeto" in res.output


def test_preflight_da_equipe_sem_agentes_explica_motivo_e_acao(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LANGCHAIN_SEIF_BANCO", str(tmp_path / "db.sqlite"))
    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="vazia")
        sessao.add(equipe)
        sessao.commit()
        sessao.refresh(equipe)
        resultado = preflight_da_equipe(equipe.id, sessao=sessao)
    assert resultado["status"] == "BLOCKED"
    assert resultado["ok"] is False
    assert resultado["agentes"] == []
    assert "motivo" in resultado and "agentes" in resultado["motivo"]
    assert resultado.get("acao")
