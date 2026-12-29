"""Testes da árvore de seed e sincronização do catálogo."""

import json
import shutil
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import langchain_seif.catalog_sync as sync
from langchain_seif.aceites import registrar_aceite
from langchain_seif.liberacoes import (
    DigestLiberacoesDivergente,
    gravar_liberacoes,
    ler_liberacoes,
)
from langchain_seif.models import (
    Categoria,
    ChamadaTool,
    Comando,
    Equipe,
    Fonte,
    Relacao,
    ToolkitRecord,
)


def _engine_memoria():
    """Engine SQLite em memória (nao grava seif_grafo.db nem .seif/)."""
    return create_engine("sqlite://")


@lru_cache(maxsize=1)
def _catalogo_serializado() -> bytes:
    """Importa o catálogo uma vez por sessão de testes e guarda o banco serializado."""
    engine = _engine_memoria()
    sync.Base.metadata.create_all(engine)
    sync.sincronizar(report=False, engine=engine)
    with engine.connect() as conexao:
        dados = conexao.connection.driver_connection.serialize()
    engine.dispose()
    return dados


def _engine_semeada():
    """Engine em memória nova, já com o catálogo importado (copia do modelo)."""
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    with engine.connect() as conexao:
        conexao.connection.driver_connection.deserialize(_catalogo_serializado())
    return engine


def _contagens(session: Session) -> dict:
    return {
        "categorias": session.query(Categoria).count(),
        "categorias_cli": session.query(Categoria).filter_by(super_grupo="cli").count(),
        "categorias_mcp": session.query(Categoria).filter_by(super_grupo="mcp").count(),
        "comandos": session.query(Comando).count(),
        "comandos_cli": session.query(Comando).filter_by(executor="cli").count(),
        "comandos_mcp": session.query(Comando).filter_by(executor="mcp").count(),
        "mcp_only": session.query(Comando)
        .filter_by(executor="mcp")
        .filter(Comando.cli_verbo == None)
        .count(),
        "fontes": session.query(Fonte).count(),
        "comandos_com_fonte_id": session.query(Comando)
        .filter_by(executor="mcp")
        .filter(Comando.fonte_id.isnot(None))
        .count(),
        "cli_quarentena": session.query(Comando)
        .filter_by(executor="cli", liberacao="quarentena")
        .count(),
        "cli_nao_classificado": session.query(Comando)
        .filter_by(executor="cli", efeito_classificado=False)
        .count(),
        "mcp_liberado": session.query(Comando).filter_by(
            executor="mcp", liberacao="liberado"
        ).count(),
        "mcp_classificado": session.query(Comando).filter_by(
            executor="mcp", efeito_classificado=True
        ).count(),
        "comandos_cli_com_nome_tool": session.query(Comando)
        .filter_by(executor="cli")
        .filter(Comando.nome_tool.isnot(None))
        .count(),
        "efeito_write": session.query(Comando).filter_by(efeito="write").count(),
        "efeito_read": session.query(Comando).filter_by(efeito="read").count(),
    }


def _aceitar_arquivo(engine, raiz: Path, arquivo: str):
    with Session(engine) as session:
        registrar_aceite(
            raiz,
            [arquivo],
            quem="teste",
            motivo="Fixture de teste confiável",
            sessao=session,
        )


def test_seed_duas_vezes_nao_duplica():
    """Idempotencia: rodar o seed duas vezes nao duplica linhas nem altera ids."""
    engine = _engine_memoria()
    sync.Base.metadata.create_all(engine)

    with Session(engine) as session:
        r1 = sync.sincronizar(report=False, engine=engine)
        contagem_antes = _contagens(session)
        ids_antes = {c.id for c in session.query(Comando).all()}

        r2 = sync.sincronizar(report=False, engine=engine)
        contagem_depois = _contagens(session)
        ids_depois = {c.id for c in session.query(Comando).all()}

    assert contagem_antes == contagem_depois, contagem_antes
    assert ids_antes == ids_depois, "IDs mudaram entre execucoes"
    assert r1["comandos_cli"] == r2["comandos_cli"]
    assert r1["tools_mcp_html"] == r2["tools_mcp_html"]


def test_catalogo_em_arvore_e_efeitos_unificados():
    catalogo = sync._carregar_catalogo(sync.semente_seif())
    efeitos = sync._carregar_efeitos(sync.semente_seif() / "efeitos.yaml")
    assert len(catalogo["CATEGORIAS"]) == 20
    assert len(catalogo["NOS"]) == 518
    assert not (sync.semente_seif() / "catalogo-html.json").exists()
    assert sync._efeito("provenance_sign", "mcp", efeitos) == "write"
    assert sync._efeito("seif doctor", "cli", efeitos) == "read"
    assert sync._efeito("seif push", "cli", efeitos) == "write"


def test_reconstruir_catalogo_reconcilia_remocoes_e_preserva_ids(tmp_path: Path):
    engine = _engine_memoria()
    fontes_dir = shutil.copytree(sync.semente_seif(), tmp_path / "fontes" / "seif")
    sync.sincronizar(engine=engine, fontes_dir=fontes_dir, validar_verbos=False)
    with Session(engine) as session:
        conhecido = session.query(Comando).filter_by(nome="seif key <generate|show>").one()
        conhecido_id = conhecido.id
        conhecido.liberacao = "liberado"
        conhecido.efeito_classificado = True
        gravar_liberacoes([{
            "fonte": conhecido.fonte.nome,
            "nome": conhecido.nome_tool or conhecido.nome,
            "contrato_digest": conhecido.contrato_digest,
            "estado": "liberado",
            "efeito_classificado": True,
            "quem": "teste",
            "quando": "2026-12-03T00:00:00+00:00",
            "motivo": "fixture",
        }], tmp_path)
        categoria = session.query(Categoria).filter_by(super_grupo="cli").first()
        fonte = session.query(Fonte).filter_by(nome="seif-cli").one()
        obsoleto = Comando(
            nome="seif comando obsoleto", nome_tool="seif_obsoleto", executor="cli",
            categoria_id=categoria.id, fonte_id=fonte.id,
        )
        equipe = Equipe(nome="Equipe reconstrução")
        equipe.comandos.append(obsoleto)
        session.add_all([equipe, obsoleto])
        session.add(ToolkitRecord(nome="toolkit-do-usuario"))
        session.flush()
        session.add(ChamadaTool(
            comando_id=obsoleto.id,
            call_id="call-obsoleto",
            digest_args="sha256:teste",
            estado="pendente",
        ))
        session.commit()

    _aceitar_arquivo(engine, tmp_path, "liberacoes.yaml")

    par_aresta_removida = None
    comando_novo_adicionado = False
    for arquivo in (fontes_dir / "catalogo").glob("*.json"):
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        dados["NOS"] = [n for n in dados["NOS"] if n["id"] != "seif init [path]"]
        if not comando_novo_adicionado:
            modelo = next((n for n in dados["NOS"] if n["id"] == "seif status"), None)
            if modelo is not None:
                novo = deepcopy(modelo)
                novo["id"] = "seif s52b1 novo"
                novo["label"] = novo["id"]
                dados["NOS"].append(novo)
                comando_novo_adicionado = True
        if par_aresta_removida is None:
            aresta = next(
                (a for a in dados["ARISTAS"] if a["from"] != "seif init [path]"),
                None,
            )
            if aresta is not None:
                par_aresta_removida = (aresta["from"], aresta["to"])
                dados["ARISTAS"].remove(aresta)
        arquivo.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    assert comando_novo_adicionado

    sync.reconstruir_banco(engine=engine, fontes_dir=fontes_dir, validar_verbos=False)
    with Session(engine) as session:
        retirado = session.query(Comando).filter_by(nome="seif comando obsoleto").one()
        assert retirado.obsoleto is True
        assert session.query(Comando).filter_by(nome="seif init [path]").one().obsoleto is True
        mantido = session.query(Comando).filter_by(nome="seif key <generate|show>").one()
        assert mantido.id == conhecido_id
        assert (mantido.liberacao, mantido.efeito_classificado) == ("liberado", True)
        novo = session.query(Comando).filter_by(nome="seif s52b1 novo").one()
        assert (novo.liberacao, novo.efeito_classificado) == ("quarentena", False)
        assert session.query(ToolkitRecord).filter_by(nome="toolkit-do-usuario").count() == 1
        equipe = session.query(Equipe).filter_by(nome="Equipe reconstrução").one()
        assert retirado in equipe.comandos
        assert session.query(ChamadaTool).filter_by(call_id="call-obsoleto").count() == 1
        origem = session.query(Comando).filter_by(nome=par_aresta_removida[0]).one()
        destino = session.query(Comando).filter_by(nome=par_aresta_removida[1]).one()
        assert session.query(Relacao).filter_by(
            origem_id=origem.id, destino_id=destino.id
        ).count() == 0


def test_reconstruir_clone_sem_banco_local_nao_restaura_liberacao(tmp_path: Path):
    fontes_dir = shutil.copytree(sync.semente_seif(), tmp_path / "fontes" / "seif")
    banco = tmp_path / "projeto.sqlite"
    engine = create_engine(f"sqlite:///{banco}")
    sync.sincronizar(engine=engine, fontes_dir=fontes_dir, validar_verbos=False)
    with Session(engine) as session:
        cmd = session.query(Comando).filter_by(nome="seif key <generate|show>").one()
        gravar_liberacoes([{
            "fonte": cmd.fonte.nome,
            "nome": cmd.nome_tool or cmd.nome,
            "contrato_digest": cmd.contrato_digest,
            "estado": "liberado",
            "efeito_classificado": True,
            "quem": "operador",
            "quando": "2026-12-03T00:00:00+00:00",
            "motivo": "decisão de teste",
        }], tmp_path)
    _aceitar_arquivo(engine, tmp_path, "liberacoes.yaml")
    engine.dispose()
    banco.unlink()

    reconstruido = create_engine(f"sqlite:///{banco}")
    resumo = sync.reconstruir_banco(engine=reconstruido, fontes_dir=fontes_dir)
    with Session(reconstruido) as session:
        cmd = session.query(Comando).filter_by(nome="seif key <generate|show>").one()
        assert (cmd.liberacao, cmd.efeito_classificado) == ("quarentena", False)
    assert resumo["pendente_de_aceite"]
    reconstruido.dispose()


def test_liberacoes_com_digest_divergente_exigem_forcar(tmp_path: Path):
    gravar_liberacoes([{
        "fonte": "seif-cli", "nome": "comando-x", "contrato_digest": "sha256:x",
        "estado": "liberado", "efeito_classificado": True, "quem": "teste",
        "quando": "2026-12-03T00:00:00+00:00", "motivo": "teste",
    }], tmp_path)
    arquivo = tmp_path / "liberacoes.yaml"
    arquivo.write_text(arquivo.read_text(encoding="utf-8").replace("comando-x", "comando-y"), encoding="utf-8")
    with pytest.raises(DigestLiberacoesDivergente):
        ler_liberacoes(tmp_path)
    aceitas = ler_liberacoes(tmp_path, forcar=True)
    gravar_liberacoes(aceitas, tmp_path, forcar=True)
    assert ler_liberacoes(tmp_path)[0]["nome"] == "comando-y"


def test_reconstruir_contrato_alterado_volta_a_quarentena(tmp_path: Path):
    fontes_dir = shutil.copytree(sync.semente_seif(), tmp_path / "fontes" / "seif")
    engine = _engine_memoria()
    sync.sincronizar(engine=engine, fontes_dir=fontes_dir, validar_verbos=False)
    with Session(engine) as session:
        cmd = session.query(Comando).filter_by(nome="seif key <generate|show>").one()
        gravar_liberacoes([{
            "fonte": cmd.fonte.nome, "nome": cmd.nome_tool or cmd.nome,
            "contrato_digest": cmd.contrato_digest, "estado": "liberado",
            "efeito_classificado": True, "quem": "teste",
            "quando": "2026-12-03T00:00:00+00:00", "motivo": "teste",
        }], tmp_path)
    _aceitar_arquivo(engine, tmp_path, "liberacoes.yaml")
    for arquivo in (fontes_dir / "catalogo").glob("*.json"):
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        nodo = next((n for n in dados["NOS"] if n["id"] == "seif key <generate|show>"), None)
        if nodo:
            nodo["desc"] = nodo.get("desc", "") + " contrato alterado"
            arquivo.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
            break
    sync.reconstruir_banco(engine=engine, fontes_dir=fontes_dir)
    with Session(engine) as session:
        cmd = session.query(Comando).filter_by(nome="seif key <generate|show>").one()
        assert (cmd.liberacao, cmd.efeito_classificado) == ("quarentena", False)


def test_contagens_categoria_comando():
    """13 categorias CLI, 7 MCP, pelo menos 118 comandos CLI, 62 tools MCP."""
    engine = _engine_semeada()

    with Session(engine) as session:
        c = _contagens(session)

    assert c["categorias_cli"] == 13, c
    assert c["categorias_mcp"] == 7, c
    assert c["comandos_cli"] >= 118, c
    assert c["comandos_mcp"] >= 62, c


def test_fontes_proprias_cadastradas():
    """As fontes próprias (seif, seif-context, seif-cli) estão cadastradas e liberadas."""
    engine = _engine_semeada()

    with Session(engine) as session:
        fontes = session.query(Fonte).all()

    nomes = {fn.nome for fn in fontes}
    assert "seif" in nomes, nomes
    assert "seif-context" in nomes, nomes
    assert "seif-cli" in nomes, nomes
    for fn in fontes:
        assert fn.estado == "liberado", fn
        assert fn.tipo in ("mcp-stdio", "cli"), fn
        assert fn.binario == "seif", fn


def test_comando_mcp_tem_fonte_id_e_nome_tool():
    """Tools MCP: fonte_id preenchido, nome_tool real da fonte."""
    engine = _engine_semeada()

    with Session(engine) as session:
        mcp = session.query(Comando).filter_by(executor="mcp").all()

    assert len(mcp) >= 62
    for cmd in mcp:
        assert cmd.fonte_id is not None, f"{cmd.nome} sem fonte_id"
        assert cmd.nome_tool is not None, f"{cmd.nome} sem nome_tool"


def test_comando_cli_tem_nome_tool_derivado():
    """Comandos CLI: nome_tool derivado como 'seif_<subcomandos>'."""
    engine = _engine_semeada()

    with Session(engine) as session:
        cli = session.query(Comando).filter_by(executor="cli").all()

    assert len(cli) >= 118
    for cmd in cli:
        assert cmd.nome_tool is not None, f"{cmd.nome} sem nome_tool"
        assert cmd.nome_tool.startswith("seif_"), f"{cmd.nome} -> {cmd.nome_tool}"
        # Nenhum nome_tool deve ter sufixo numerico (_2, _3, ...)
        import re as _re

        assert not _re.search(r"_\d+$", cmd.nome_tool), (
            f"{cmd.nome} -> nome_tool com sufixo numerico: {cmd.nome_tool}"
        )
    # 'seif config explain' deve gerar 'seif_config_explain' (sem sufixo numerico);
    # 'seif config portable' saiu do CLI no seif-cli 603f209 (S6d).
    cmd = session.query(Comando).filter_by(nome="seif config explain").first()
    assert cmd is not None
    assert cmd.nome_tool == "seif_config_explain", cmd.nome_tool
    # 'seif stamp <file>' deve gerar 'seif_stamp_file' (argumento posicional),
    # 'seif stamp' deve gerar 'seif_stamp' (sem sufixo _2).
    cmd_file = session.query(Comando).filter_by(nome="seif stamp <file>").first()
    cmd_vazio = session.query(Comando).filter_by(nome="seif stamp").first()
    assert cmd_file is not None
    assert cmd_vazio is not None
    assert cmd_file.nome_tool == "seif_stamp_file", cmd_file.nome_tool
    assert cmd_vazio.nome_tool == "seif_stamp", cmd_vazio.nome_tool


def test_cli_nasce_em_quarentena_sem_classificacao():
    """Comandos CLI nascem em quarentena, sem efeito classificado, e com
    efeito presumido write (somente os listados em efeitos_cli.read são read)."""
    engine = _engine_semeada()

    with Session(engine) as session:
        cli = session.query(Comando).filter_by(executor="cli").all()

    assert len(cli) >= 118
    nomes_read = {
        "seif doctor",
        "seif workspace kind",
        "seif gate check",
        "seif status",
        "seif report",
        "seif recap",
        "seif how",
        "seif orient",
        "seif artifact read",
        "seif compose plan",
        "seif compose validate",
        "seif context query",
        "seif context project",
        "seif workspace member list",
    }
    for cmd in cli:
        assert cmd.liberacao == "quarentena", f"{cmd.nome}: {cmd.liberacao}"
        assert cmd.efeito_classificado is False, f"{cmd.nome}: classificado"
        if cmd.nome in nomes_read:
            assert cmd.efeito == "read", f"{cmd.nome}: efeito={cmd.efeito}"
        else:
            assert cmd.efeito == "write", f"{cmd.nome}: efeito={cmd.efeito} (presumido write)"


def test_efeitos_classificados_coerentes():
    """Efeitos classificados pelo manifesto unificado."""
    engine = _engine_semeada()

    with Session(engine) as session:

        # Ferramentas MCP de escrita
        for nome in [
            "provenance_sign",
            "authority_control_bind",
            "authority_control_grant",
            "sync",
            "log_append",
            "relay_claim",
            "governed_runtime_execution",
            # Auditoria S8a.1 (seif-cli 6a7d304): reforço de relevância e POST ao engine.
            "memory_query",
            "context_retrieve",
            "watermark_extract",
        ]:
            cmd = session.query(Comando).filter_by(nome=nome).first()
            assert cmd is not None, f"{nome} ausente"
            assert cmd.efeito == "write", f"{nome}: efeito={cmd.efeito}"

        # Ferramentas MCP de leitura (que antes estavam marcadas como write)
        for nome in [
            "provenance_verify",
            "artifact_validate",
            "memory_surface",
        ]:
            cmd = session.query(Comando).filter_by(nome=nome).first()
            assert cmd is not None, f"{nome} ausente"
            assert cmd.efeito == "read", f"{nome}: efeito={cmd.efeito}"

    # Contagens globais em engine nova
    engine2 = _engine_semeada()
    with Session(engine2) as session:
        c2 = _contagens(session)
    assert c2["efeito_write"] >= 130, c2  # maioria dos CLI e MCP autoridade são write
    assert c2["efeito_read"] >= 40, c2  # CLI listados em read + MCP consulta pura


def test_mcp_only_reais():
    """mcp_only deve conter apenas tools sem verbo CLI conhecido.

    Somente tools com mapeamento explícito em cli_verbos.yaml têm verbo CLI.
    Tools explicitamente nulas permanecem mcp_only.
    """
    engine = _engine_semeada()

    with Session(engine) as session:
        mcp_only = [
            c.nome
            for c in session.query(Comando)
            .filter_by(executor="mcp")
            .filter(Comando.cli_verbo == None)
            .all()
        ]

    # Confirmadas sem verbo CLI (allowlist explícita em seif-cli a13dd6d #542)
    for esperado in [
        "submit_local_snapshot",
        "ollama_chat",
        "context_report_gap",
        "log_append",
        "node_perspective",
        "get_workspace_summary",
        "get_hygiene_status",
        "get_members_status",
        "session_orient",
    ]:
        assert esperado in mcp_only, f"{esperado} deveria ser mcp_only"

    # Tools com mapeamento explícito em cli_verbos.yaml não são mcp_only.
    for nao_esperado in [
        "artifact_read",
        "artifact_validate",
        "seif_invoke",
        "list_pods",
        "get_pod",
    ]:
        assert nao_esperado not in mcp_only, f"{nao_esperado} nao deveria ser mcp_only"


def test_relacoes_fluxo_inseridas():
    """As 20 arestas da árvore são sincronizadas como relações de fluxo (S6d tirou
    'seif config portable', que saiu do CLI, e a aresta que chegava nele)."""
    engine = _engine_semeada()

    with Session(engine) as session:
        relacoes = session.query(Relacao).all()

    assert len(relacoes) == 20, relacoes
