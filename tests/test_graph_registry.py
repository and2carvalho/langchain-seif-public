"""Tipos de aresta declarados por projeto e referenciados no release."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.models import Comando
from langchain_seif.projects import novo_projeto, set_active_project
from langchain_seif.release import referencias_grafos
from langchain_seif.services.catalogo import criar_relacao


def test_tipo_de_aresta_customizado_e_tipo_desconhecido(tmp_path: Path):
    projeto = tmp_path / "projeto"
    novo_projeto(projeto, nome="Grafo")
    tipos_path = projeto / "grafos" / "tipos.yaml"
    dados = yaml.safe_load(tipos_path.read_text(encoding="utf-8"))
    dados["tipos"].append({"nome": "revisa", "descricao": "Revisão humana."})
    tipos_path.write_text(yaml.safe_dump(dados, sort_keys=False), encoding="utf-8")
    with criar_sessao_local()() as sessao:
        origem, destino = sessao.scalars(select(Comando).limit(2)).all()
        relacao = criar_relacao(
            sessao, origem_id=origem.id, destino_id=destino.id, tipo="revisa"
        )
        assert relacao.tipo == "revisa"
        with pytest.raises(ValueError, match="desconhecido"):
            criar_relacao(
                sessao, origem_id=destino.id, destino_id=origem.id, tipo="inventado"
            )
    ref = referencias_grafos(projeto)[0]
    assert ref.id == "tipos"
    assert ref.pin.tipo == "sha256"
    assert ref.pin.valor.startswith("sha256:")
    fechar_engines_projeto(str(projeto))
    set_active_project(None)
