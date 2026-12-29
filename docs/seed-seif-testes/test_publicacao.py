"""publicacao.yaml (S13a): YAML válido, lido por máquina na S13c, e cobre todo arquivo rastreado."""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path

import yaml
from conftest import _repositorio

ARQUIVO = Path(__file__).resolve().parents[1] / "publicacao.yaml"


def _casa(caminho: str, padrao: str) -> bool:
    if padrao.endswith("/**"):
        return caminho.startswith(padrao[:-2])
    return fnmatch.fnmatchcase(caminho, padrao)


def test_publicacao_e_yaml_valido_com_as_secoes_da_s13c():
    dados = yaml.safe_load(ARQUIVO.read_text(encoding="utf-8"))
    assert dados["versao"] == 1
    assert {"publico", "interno", "misto", "remover"} <= set(dados["regras"])
    historico = dados["historico"]
    assert historico["invert_paths"] and historico["replace_text"] and historico["strip_blobs_de"]
    assert all("==>" in linha for linha in historico["replace_text"])
    assert all(isinstance(n, str) for n in dados["notas"])


def test_todo_arquivo_rastreado_tem_classificacao():
    dados = yaml.safe_load(ARQUIVO.read_text(encoding="utf-8"))["regras"]
    padroes = [*dados["publico"], *dados["interno"], *dados["remover"], *(m["caminho"] for m in dados["misto"])]
    raiz = _repositorio()
    rastreados = subprocess.run(["git", "ls-files"], cwd=raiz, capture_output=True, text=True, check=True).stdout.split()
    sem_regra = [c for c in rastreados if not any(_casa(c, p) for p in padroes)]
    assert not sem_regra, sem_regra[:20]
