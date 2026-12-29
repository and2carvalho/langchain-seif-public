"""Geração com guarda de digest dos arquivos públicos de integração LangGraph."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from langchain_seif.release import calcular_digest, referencias_fluxos, referencias_grafos
from langchain_seif.services.composicao_toolkits import compor_equipe


class ArquivoGeradoDivergente(ValueError):
    """Um arquivo gerado foi alterado sem regeneração explícita."""


def _hash(conteudo: str) -> str:
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def gerar_langgraph(raiz: str | Path, equipe_id: int, *, forcar: bool = False) -> dict[str, Any]:
    projeto = Path(raiz).resolve()
    from langchain_seif.config import pasta_estado

    state_file = pasta_estado(projeto) / "gerados.json"
    config_path = projeto / "langgraph.json"
    graph_path = projeto / "graph.py"
    arquivos = {"langgraph.json": config_path, "graph.py": graph_path}
    atual = {
        nome: _hash(caminho.read_text(encoding="utf-8"))
        for nome, caminho in arquivos.items()
        if caminho.exists()
    }
    if atual:
        if not state_file.exists() and not forcar:
            raise ArquivoGeradoDivergente("Arquivos LangGraph existentes sem registro de digest; use --forcar.")
        if state_file.exists() and not forcar:
            guardado = json.loads(state_file.read_text(encoding="utf-8")).get("arquivos", {})
            if atual != guardado:
                raise ArquivoGeradoDivergente("langgraph.json ou graph.py foi editado manualmente; use --forcar.")

    with _sessao_projeto(projeto) as sessao:
        composicao = compor_equipe(sessao, equipe_id)
    digest_projeto = calcular_digest(projeto)
    manifesto = {
        "dependencies": ["."],
        "graphs": {"agent": "graph.py:graph"},
        "x-langchain-seif": {
            "projeto_digest": digest_projeto,
            "equipe_id": equipe_id,
            "composicao": composicao,
            "grafos": [item.model_dump(mode="json") for item in referencias_grafos(projeto)],
            "fluxos": [item.model_dump(mode="json") for item in referencias_fluxos(projeto)],
        },
    }
    conteudo_json = json.dumps(manifesto, ensure_ascii=False, indent=2) + "\n"
    conteudo_py = (
        "\"\"\"Entry point gerado e sincronizável para LangGraph.\"\"\"\n"
        "from pathlib import Path\n"
        "from langchain_seif.graph_runtime import criar_grafo\n\n"
        f"PROJETO_DIGEST = {digest_projeto!r}\n"
        f"EQUIPE_ID = {equipe_id}\n"
        "graph = criar_grafo(EQUIPE_ID, projeto_dir=Path(__file__).parent)\n"
    )
    config_path.write_text(conteudo_json, encoding="utf-8")
    graph_path.write_text(conteudo_py, encoding="utf-8")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({
        "projeto_digest": digest_projeto,
        "arquivos": {name: _hash(path.read_text(encoding="utf-8")) for name, path in arquivos.items()},
    }, indent=2) + "\n", encoding="utf-8")
    return manifesto


@contextmanager
def _sessao_projeto(projeto: Path):
    from langchain_seif.projects import abrir_projeto

    abrir_projeto(projeto)
    from langchain_seif.database import criar_sessao_local

    with criar_sessao_local()() as sessao:
        yield sessao
