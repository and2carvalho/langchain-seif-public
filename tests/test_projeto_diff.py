"""Diff detecta alterações declarativas sem escrever no banco local."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.database import fechar_engines_projeto
from langchain_seif.projects import novo_projeto
from langchain_seif.projeto_diff import comparar_projeto

runner = CliRunner()


def test_projeto_diff_aponta_efeito_exato_sem_alterar_banco(tmp_path: Path):
    raiz = tmp_path / "projeto"
    novo_projeto(raiz, nome="Diff")
    banco = raiz / ".langchain-seif" / "projeto.sqlite"
    antes = banco.read_bytes()
    arquivo = raiz / "fontes" / "seif" / "efeitos.yaml"
    dados = yaml.safe_load(arquivo.read_text(encoding="utf-8"))
    dados["classificacoes"]["memory_query"]["efeito"] = "read"
    arquivo.write_text(yaml.safe_dump(dados, sort_keys=False, allow_unicode=True), encoding="utf-8")

    resultado = comparar_projeto(raiz)
    alteracoes = resultado["areas"]["efeitos"]["mudancas"]
    assert resultado["diferente"] is True
    assert alteracoes == [{
        "tipo": "divergente",
        "identificador": "memory_query",
        "efeito_arquivo": "read",
        "efeito_banco": "write",
    }]
    assert banco.read_bytes() == antes

    cli = runner.invoke(app, ["projeto", "diff", str(raiz)])
    assert cli.exit_code == 1
    assert "memory_query" in cli.output
    fechar_engines_projeto(str(raiz))


def test_projeto_diff_aponta_contrato_de_comando_alterado(tmp_path: Path):
    raiz = tmp_path / "projeto"
    novo_projeto(raiz, nome="Contrato")
    arquivo = next((raiz / "fontes" / "seif" / "catalogo").glob("cli-*.json"))
    catalogo = yaml.safe_load(arquivo.read_text(encoding="utf-8"))
    comando = next(item for item in catalogo["NOS"] if item.get("nivel") == 4)
    comando["desc"] = f"{comando.get('desc', '')} alteração externa"
    arquivo.write_text(json.dumps(catalogo, ensure_ascii=False), encoding="utf-8")

    resultado = comparar_projeto(raiz)
    divergencias = resultado["areas"]["comandos"]["mudancas"]
    assert any(
        item["tipo"] == "contrato_divergente" and item["identificador"] == comando["id"]
        for item in divergencias
    )
    fechar_engines_projeto(str(raiz))
