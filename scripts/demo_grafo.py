"""Demo do modo rotina: init → key generate → sign contra o `seif` falso (offline).

Uso: ``uv run python -m scripts.demo_grafo``. Cria um projeto temporário, nada fora dele.
"""

from __future__ import annotations

import itertools
import os
import sys
import tempfile
from pathlib import Path

from langchain_core.messages import HumanMessage
from langgraph.types import Command

RAIZ = Path(__file__).resolve().parents[1]
FAKES = RAIZ / "tests" / "fakes"


def main() -> int:
    os.environ["PATH"] = f"{FAKES}{os.pathsep}{os.environ.get('PATH', '')}"
    os.environ["SEIF_BIN"] = str(FAKES / "seif")
    from langchain_seif.config import get_settings

    get_settings.cache_clear()
    from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
    from langchain_seif.graph import construir_agente
    from langchain_seif.models import (
        AgenteClasse,
        Categoria,
        Comando,
        Equipe,
        Objetivo,
        ObjetivoComando,
        Relacao,
        equipe_comando,
    )
    from langchain_seif.projects import novo_projeto

    with tempfile.TemporaryDirectory() as tmp:
        projeto = Path(tmp) / "demo"
        novo_projeto(projeto, nome="Demo", sem_seif=True)
        try:
            with criar_sessao_local()() as sessao:
                categoria = Categoria(nome="Demo", super_grupo="cli")
                equipe = Equipe(nome="demo")
                sessao.add_all([categoria, equipe])
                sessao.flush()
                agente = AgenteClasse(equipe_id=equipe.id, nome="rotineiro", modelo="sem-modelo")
                sessao.add(agente)
                sessao.flush()
                objetivo = Objetivo(agente_id=agente.id, nome="assinar", modo="rotina")
                sessao.add(objetivo)
                sessao.flush()
                comandos = []
                for verbo in ("init", "key generate", "sign"):
                    comando = Comando(
                        nome=f"seif {verbo}", nome_tool="seif_" + verbo.replace(" ", "_"),
                        executor="cli", cli_verbo=verbo, categoria_id=categoria.id,
                        liberacao="liberado", efeito_classificado=True, efeito="write",
                        flags="", descricao=f"seif {verbo}",
                    )
                    sessao.add(comando)
                    sessao.flush()
                    sessao.execute(equipe_comando.insert().values(
                        equipe_id=equipe.id, comando_id=comando.id))
                    sessao.add(ObjetivoComando(
                        objetivo_id=objetivo.id, comando_id=comando.id, participacao="include"))
                    comandos.append(comando)
                for a, b in itertools.pairwise(comandos):
                    sessao.add(Relacao(origem_id=a.id, destino_id=b.id, tipo="fluxo"))
                sessao.commit()

                rotina = construir_agente(agente.id, "assinar", sessao=sessao)
                config = {"configurable": {"thread_id": "demo"}}
                estado = rotina.invoke({"messages": [HumanMessage("assinar")], "inputs": {}}, config)
                while "__interrupt__" in estado:
                    pedido = estado["__interrupt__"][0].value
                    print(f"aprovando: {pedido['tool']} ({pedido['passo']})")
                    estado = rotina.invoke(
                        Command(resume={"decisions": [{"type": "approve"}]}), config
                    )
                print("trilha:", " → ".join(estado["trilha"]))
                print("status:", estado["fluxo_status"])
                for nome in estado["resultados"]:
                    print("resultado:", nome)
                return 0 if estado["fluxo_status"] == "ok" else 1
        finally:
            fechar_engines_projeto(str(projeto.resolve()))


if __name__ == "__main__":
    sys.exit(main())
