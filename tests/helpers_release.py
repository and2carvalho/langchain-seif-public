"""Release sintético de referência (S9a): projeto de exemplo e geração determinística.

Usado por ``tests/test_s9a.py`` e por ``scripts/gerar_release_exemplo.py``.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DESTINO = RAIZ / "tests" / "fixtures" / "release-exemplo"
RUNTIME_FIXO = {
    "langchain_seif": "0.1.0", "langchain": "1.5.2", "langgraph": "1.2.25", "seif": "não detectado",
    "seif_cli": "desconhecido", "seif_engine": "desconhecido",
}


def montar_projeto_exemplo(raiz: Path) -> int:
    """Projeto mínimo com uma equipe de um agente, contexto, skill, fluxo e duas tools Python."""
    from langchain_seif.aceites import registrar_aceite
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.ligacoes import ligar_capacidade
    from langchain_seif.models import (
        AgenteClasse,
        Categoria,
        Comando,
        Equipe,
        Invariante,
        Objetivo,
        ObjetivoComando,
        equipe_comando,
        equipe_invariante,
    )
    from langchain_seif.projects import novo_projeto
    from langchain_seif.services.perfis import associar_perfil_objetivo, criar_perfil_papel

    novo_projeto(raiz, nome="exemplo", sem_seif=True)
    pasta = raiz / "context" / "atendimento" / "responder"
    pasta.mkdir(parents=True)
    (pasta / "politica.md").write_text("Responda em português, com no máximo três frases.\n", encoding="utf-8")
    (raiz / "context" / "_comum").mkdir()
    (raiz / "context" / "_comum" / "glossario.md").write_text("SEIF: protocolo de proveniência.\n", encoding="utf-8")
    (raiz / "extensoes.yaml").write_text(
        "release:\n  x-exemplo: {rotulo: referencia, peso: 2}\n"
        "tool:\n  registrar_nota:\n    x-exemplo: {rotulo: escrita}\n",
        encoding="utf-8",
    )
    (raiz / "fluxos" / "verificar.yaml").write_text(
        "id: verificar\npassos:\n  - {id: saude, capacidade: verificar_saude, grava_em: saude}\n",
        encoding="utf-8",
    )
    with criar_sessao_local()() as sessao:
        categoria = Categoria(nome="Exemplo", super_grupo="cli")
        equipe = Equipe(nome="atendimento", adaptadores={"contexto": "pasta", "auditoria": "arquivo"})
        sessao.add_all([categoria, equipe])
        sessao.flush()
        comandos = {}
        for nome, efeito in (("consultar_pedido", "read"), ("registrar_nota", "write"), ("saude", "read")):
            comando = Comando(
                nome=nome, nome_tool=nome, executor="python", categoria_id=categoria.id,
                liberacao="liberado", efeito_classificado=True, efeito=efeito,
                aprovacao="humana" if efeito == "write" else "nenhuma",
                descricao=f"Tool de exemplo {nome}",
            )
            sessao.add(comando)
            sessao.flush()
            sessao.execute(equipe_comando.insert().values(equipe_id=equipe.id, comando_id=comando.id))
            comandos[nome] = comando
        agente = AgenteClasse(
            equipe_id=equipe.id, nome="atendente", modelo="exemplo", consumer_id="atendimento",
            papel="Você atende clientes.", policy={"execucao": {"max_passos": 6}},
        )
        sessao.add(agente)
        sessao.flush()
        objetivo = Objetivo(agente_id=agente.id, nome="responder")
        sessao.add(objetivo)
        sessao.flush()
        for nome in ("consultar_pedido", "registrar_nota"):
            sessao.add(ObjetivoComando(objetivo_id=objetivo.id, comando_id=comandos[nome].id, participacao="include"))
        invariante = Invariante(codigo="INV-LIBERADAS", enunciado="Só tools liberadas", status="RATIFIED",
                                regras=[{"tipo": "somente_liberadas"}])
        sessao.add(invariante)
        sessao.flush()
        sessao.execute(equipe_invariante.insert().values(equipe_id=equipe.id, invariante_id=invariante.id))
        ligar_capacidade(sessao, "verificar_saude", "saude")
        perfil = criar_perfil_papel(sessao, nome="atendimento", fluxo_id="verificar", instrucoes="Seja cordial.")
        associar_perfil_objetivo(sessao, objetivo.id, perfil.id)
        sessao.commit()
        registrar_aceite(raiz, ["fluxos/verificar.yaml"], quem="exemplo", motivo="fluxo de exemplo", sessao=sessao)
        return equipe.id


def gerar(destino_base: Path) -> Path:
    from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
    from langchain_seif.projects import get_project_root, set_active_project
    from langchain_seif.release import RuntimeRelease
    from langchain_seif.release_build import construir_release

    anterior = get_project_root()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = (Path(tmp) / "exemplo").resolve()
        try:
            equipe_id = montar_projeto_exemplo(raiz)
            with criar_sessao_local()() as sessao:
                pasta, _ = construir_release(
                    sessao, raiz, equipe_id, destino=Path(tmp) / "out", runtime=RuntimeRelease(**RUNTIME_FIXO)
                )
            final = Path(destino_base)
            if final.exists():
                shutil.rmtree(final)
            shutil.copytree(pasta, final)
            return final
        finally:
            fechar_engines_projeto(str(raiz))
            set_active_project(anterior)
