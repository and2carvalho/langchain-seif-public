"""Registro declarativo dos tipos de aresta permitidos no projeto."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import yaml


def tipos_relacao(raiz: Path | None = None) -> dict[str, str]:
    arquivo = Path(raiz) / "grafos" / "tipos.yaml" if raiz else None
    if arquivo and arquivo.is_file():
        dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    else:
        recurso = resources.files("langchain_seif").joinpath("seed", "grafos", "tipos.yaml")
        dados = yaml.safe_load(recurso.read_text(encoding="utf-8")) or {}
    if not isinstance(dados, dict) or dados.get("versao") != 1:
        raise ValueError("grafos/tipos.yaml deve ser um objeto da versão 1")
    registros = dados.get("tipos")
    if not isinstance(registros, list):
        raise TypeError("grafos/tipos.yaml precisa conter a lista 'tipos'")
    resultado: dict[str, str] = {}
    for item in registros:
        if not isinstance(item, dict) or not isinstance(item.get("nome"), str):
            raise TypeError("Tipo de relação sem nome válido")
        nome = item["nome"].strip()
        if not nome or len(nome) > 20 or nome in resultado:
            raise ValueError(f"Tipo de relação inválido ou duplicado: {nome!r}")
        resultado[nome] = str(item.get("descricao", ""))
    return resultado


def validar_tipo_relacao(tipo: str) -> None:
    from langchain_seif.projects import get_project_root

    permitidos = tipos_relacao(get_project_root())
    if tipo not in permitidos:
        raise ValueError(f"Tipo de relação desconhecido: {tipo!r}")
