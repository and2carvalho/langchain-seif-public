"""Sobe a API sobre um projeto de exemplo, para desenvolver o Studio e tirar os screenshots.

O projeto é o de ``tests/helpers_release.py`` (a equipe ``atendimento``), com um toolkit e uma fonte, uma view comum e uma
view que declara exposição de evidências (fica pendente de aceite local, de propósito). Vive numa pasta temporária que some ao
terminar, também com SIGTERM (ctrl+C e ``kill`` apagam a pasta; ``kill -9`` não pode).

A **primeira linha** impressa é um JSON ``{"api", "tokens", "projeto"}``: a URL da API, os três tokens (operador, observador,
consumidor) e o caminho absoluto da pasta temporária. É de propósito, para o script de screenshots lê-la; os tokens são gerados a
cada execução, valem só para ela e o caminho some junto com a pasta. Não copie essa linha para issue, log nem commit.

Uso (na raiz do repositório)::

    PYTHONPATH=src python scripts/servir_exemplo_studio.py --porta 8000 --studio-origem http://127.0.0.1:5180
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))


NOME_DO_PROJETO = "exemplo"


def view_de_exemplo(identificador: str, titulo: str, **extra: object) -> dict:
    from langchain_seif.views import ref_do_projeto
    from langchain_seif.views_source_types import ID_DESCRITOR, ID_GRAFO

    return {
        "schema": "seif.view.v1", "id": identificador, "version": 1, "title": titulo,
        "compat": {"renderer": "1.0.0", "components": {"resource-graph": "1.0.0", "table": "1.0.0", "text": "1.0.0"}},
        "project": {"ref": ref_do_projeto(NOME_DO_PROJETO)},
        "sources": {
            "grafo": {"type": ID_GRAFO, "binding": "exemplo-lcs"},
            "descritor": {"type": ID_DESCRITOR, "binding": "exemplo-lcs"},
        },
        "views": [{"id": "principal", "title": "Principal", "layout": {"columns": 24, "items": [
            {"panel": "grafo-da-equipe", "col": 0, "row": 0, "width": 14, "height": 8},
            {"panel": "equipes", "col": 14, "row": 0, "width": 10, "height": 8},
            {"panel": "nota", "col": 0, "row": 8, "width": 24, "height": 2}]}}],
        "panels": [
            {"id": "grafo-da-equipe", "title": "Equipe e agentes", "component": "resource-graph", "version": "1.0.0",
             "source": "grafo", "output": "graph", "options": {"layout": "layered"}},
            {"id": "equipes", "title": "Equipes", "component": "table", "version": "1.0.0", "source": "descritor",
             "output": "teams", "options": {"columns": [{"field": "nome", "label": "Equipe"}]}},
            {"id": "nota", "component": "text", "version": "1.0.0", "options": {"content": "Leitura do projeto de exemplo."}}],
        **extra,
    }


def montar(raiz: Path) -> int:
    """Cria o projeto de exemplo em ``raiz`` e devolve o id (do banco) da equipe."""
    from helpers_release import montar_projeto_exemplo

    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import Comando, Equipe, Fonte, ToolkitRecord
    from langchain_seif.views import gravar_view, ref_do_projeto

    equipe_id = montar_projeto_exemplo(raiz)
    with criar_sessao_local()() as sessao:
        fonte = Fonte(nome="pedidos", tipo="python", transporte="stdio", estado="liberado", confianca="proprio")
        toolkit = ToolkitRecord(nome="atendimento-basico", descricao="Consulta e registro de pedidos")
        sessao.add_all([fonte, toolkit])
        sessao.flush()
        toolkit.fontes.append(fonte)
        equipe = sessao.get(Equipe, equipe_id)
        equipe.toolkits.append(toolkit)
        for comando in sessao.query(Comando).filter(Comando.nome.in_(["consultar_pedido", "registrar_nota"])):
            comando.fonte_id = fonte.id
        sessao.commit()
    referencia = ref_do_projeto(NOME_DO_PROJETO)
    gravar_view(raiz, "visao-geral", view_de_exemplo("visao-geral", "Visão geral do atendimento"), None,
                project_ref=referencia)
    com_evidencias = view_de_exemplo("auditoria", "Auditoria com evidências", exposure={"evidence": "summary"})
    gravar_view(raiz, "auditoria", com_evidencias, None, project_ref=referencia)
    return equipe_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--porta", type=int, default=8000)
    parser.add_argument("--studio-origem", default="http://127.0.0.1:5180")
    argumentos = parser.parse_args()

    tokens = {"operator": secrets.token_urlsafe(24), "observer": secrets.token_urlsafe(24), "consumer": secrets.token_urlsafe(24)}
    os.environ.update({
        "OPERATOR_TOKEN": tokens["operator"], "OBSERVER_TOKEN": tokens["observer"], "CONSUMER_TOKEN": tokens["consumer"],
        "LANGCHAIN_SEIF_API_PORTA": str(argumentos.porta),
        "LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS": json.dumps([argumentos.studio_origem]),
    })
    import uvicorn

    from langchain_seif.config import get_settings
    from langchain_seif.database import fechar_engines_projeto
    from langchain_seif.projects import abrir_projeto

    get_settings.cache_clear()

    def ao_receber_sigterm(_numero: int, _quadro: object) -> None:
        raise SystemExit(128 + signal.SIGTERM)  # sai pelo ``finally`` e pelo ``with``: a pasta temporária é apagada

    # Antes do uvicorn: ele devolve o sinal ao tratador anterior depois de encerrar o servidor.
    signal.signal(signal.SIGTERM, ao_receber_sigterm)
    with tempfile.TemporaryDirectory(prefix="studio-exemplo-") as pasta:
        raiz = (Path(pasta) / "exemplo").resolve()
        montar(raiz)
        abrir_projeto(raiz)
        print(json.dumps({"api": f"http://127.0.0.1:{argumentos.porta}", "tokens": tokens, "projeto": str(raiz)}), flush=True)
        try:
            uvicorn.run("langchain_seif.main:app", host="127.0.0.1", port=argumentos.porta, log_level="warning")
        finally:
            fechar_engines_projeto(str(raiz))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
