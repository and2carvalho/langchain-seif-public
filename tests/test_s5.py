"""Testes da sprint S5: agentes, objetivos, policy, capacidades, invariantes, projeção."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from langchain_seif.capacidades import (
    capacidades_efetivas,
    garantir_capacidades_padrao,
    validar_verificacao,
)
from langchain_seif.database import Base, criar_engine, get_db
from langchain_seif.main import app
from langchain_seif.models import (
    AgenteClasse,
    ArtefatoRef,
    Categoria,
    Comando,
    Equipe,
    GrupoPersonalizado,
    Objetivo,
    ObjetivoComando,
    Relacao,
)
from langchain_seif.policy import (
    AdaptadorCustom,
    Adaptadores,
    Observabilidade,
    Policy,
    PolicyExecucao,
    PolicyFerramentas,
    digest_policy,
    policy_efetiva,
    verificar_adaptadores_permitidos,
)
from langchain_seif.services import composicao, preflight_embutidos, projecao


def _novo_banco(tmp_path: Path):
    engine = criar_engine(f"sqlite:///{tmp_path / 's5.db'}")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False)


# ---------------------------------------------------------------------------
# Policy, Observabilidade e Adaptadores
# ---------------------------------------------------------------------------


def test_policy_estreitamento_versao_extra_e_digest():
    """Aceitação: estreitamento, extra proibido, versão inválida e digest estável."""
    agente = Policy(
        ferramentas=PolicyFerramentas(
            permitir_pago=False, permitir_esqueleto=True, max_chamadas_por_tool=5
        ),
        execucao=PolicyExecucao(max_passos=20, ao_bloquear="escalar"),
    )
    objetivo = Policy(
        ferramentas=PolicyFerramentas(
            permitir_pago=True, permitir_esqueleto=False, max_chamadas_por_tool=2
        ),
        execucao=PolicyExecucao(max_passos=30, ao_bloquear="encerrar"),
    )
    efetiva = policy_efetiva(agente, objetivo)
    assert efetiva.ferramentas.permitir_pago is False
    assert efetiva.ferramentas.permitir_esqueleto is False
    assert efetiva.ferramentas.max_chamadas_por_tool == 2
    assert efetiva.execucao.max_passos == 20
    assert efetiva.execucao.ao_bloquear == "encerrar"

    contrato_a = Policy(
        ferramentas=PolicyFerramentas(
            max_chamadas_por_tool=10, max_chamadas_thread=12, retry_max=2
        )
    )
    contrato_b = Policy(
        ferramentas=PolicyFerramentas(
            max_chamadas_por_tool=4, max_chamadas_thread=5, retry_max=1
        )
    )
    contrato_efetivo = policy_efetiva(contrato_a, contrato_b).ferramentas
    assert contrato_efetivo.max_chamadas_thread == 5
    assert contrato_efetivo.retry_max == 1

    with pytest.raises(ValidationError):
        Policy.model_validate({"desconhecido": 1})

    with pytest.raises(ValidationError):
        Policy.model_validate({"schema_version": 2})

    d1 = digest_policy(efetiva)
    d2 = digest_policy(efetiva.model_dump())
    assert d1 == d2
    assert d1.startswith("sha256:")


def test_observabilidade_rejeita_extra_e_segredos():
    obs_ok = Observabilidade(
        provedor="langfuse",
        projeto="langchain-seif",
        chaves_env=("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"),
    )
    assert obs_ok.registrar_conteudo is False

    with pytest.raises(ValidationError):
        Observabilidade.model_validate({"provedor": "langfuse", "extra_campo": 1})

    for segredo in ("sk-ant-123456", "pk-lf-abcdef", "segredo_minusculo", "A=1"):
        with pytest.raises(ValidationError):
            Observabilidade(provedor="langfuse", chaves_env=(segredo,))


def test_adaptadores_api_rejeita_custom_e_allowlist_operador():
    adp = Adaptadores(
        contexto=AdaptadorCustom(ref="meu_mod:MeuCtx"),
        auditoria="arquivo",
        transporte="memoria",
    )
    with pytest.raises(ValueError, match="lista permitida"):
        verificar_adaptadores_permitidos(adp, permitidos=set())
    verificar_adaptadores_permitidos(adp, permitidos={"meu_mod:MeuCtx"})


# ---------------------------------------------------------------------------
# Capacidades (união discriminada e filtro por adaptador)
# ---------------------------------------------------------------------------


def test_capacidades_uniao_e_filtro_por_adaptador(tmp_path: Path):
    for exemplo in (
        {"tipo": "cli_verbo", "verbo": "relay claim"},
        {"tipo": "mcp_tool", "servidor": "seif", "nome_tool": "relay_claim"},
        {"tipo": "daemon_capability", "nome": "relay-watch"},
        {"tipo": "ctx_projeto", "caminho": "context"},
        {"tipo": "binario", "nome": "node", "versao_min": "24"},
        {"tipo": "env", "nome": "SEIF_ENGINE_TOKEN"},
        {"tipo": "engine"},
    ):
        assert validar_verificacao(exemplo).tipo == exemplo["tipo"]

    with pytest.raises(ValidationError):
        validar_verificacao({"tipo": "inexistente"})

    engine, SessionLocal = _novo_banco(tmp_path)
    try:
        with SessionLocal() as sessao:
            caps = garantir_capacidades_padrao(sessao)
            assert len(caps) == 3  # ctx_projeto, node 24 e relay_watch (S8b)
            # Idempotente
            assert len(garantir_capacidades_padrao(sessao)) == 3

            eq_seif = Equipe(nome="EqSeif", adaptadores={"contexto": "seif-ctx"})
            eq_pasta = Equipe(
                nome="EqPasta",
                adaptadores={"contexto": "pasta", "auditoria": "arquivo"},
            )
            sessao.add_all([eq_seif, eq_pasta])
            sessao.flush()

            ag_seif = AgenteClasse(equipe_id=eq_seif.id, nome="a1", modelo="fake")
            ag_pasta = AgenteClasse(equipe_id=eq_pasta.id, nome="a2", modelo="fake")
            sessao.add_all([ag_seif, ag_pasta])
            sessao.flush()

            for cap in caps:
                composicao.associar_capacidade_agente(sessao, ag_seif.id, cap.id)
                composicao.associar_capacidade_agente(sessao, ag_pasta.id, cap.id)

            sessao.refresh(ag_seif)
            sessao.refresh(ag_pasta)
            # seif-ctx exige ctx_projeto e node; relay_watch só com journal ou room do SEIF.
            assert {c.nome for c, _ in capacidades_efetivas(ag_seif)} == {
                "ctx_projeto", "binario_node_24", "relay_watch"
            }
            assert capacidades_efetivas(ag_pasta) == []
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Composição (regras 1, 3, 4, 6, 7, 8) e CHECK de ObjetivoComando
# ---------------------------------------------------------------------------


def test_composicao_regras_1_4_6_7_8_e_check_exclude(tmp_path: Path):
    engine, SessionLocal = _novo_banco(tmp_path)
    try:
        with SessionLocal() as sessao:
            cat = Categoria(nome="CLI", super_grupo="cli")
            sessao.add(cat)
            sessao.flush()
            c1 = Comando(
                nome="cmd1",
                nome_tool="cmd_1",
                executor="cli",
                efeito="read",
                liberacao="liberado",
                efeito_classificado=True,
                categoria_id=cat.id,
            )
            c2 = Comando(
                nome="cmd2",
                nome_tool="cmd_2",
                executor="cli",
                efeito="write",
                liberacao="liberado",
                efeito_classificado=True,
                categoria_id=cat.id,
            )
            c_fora = Comando(
                nome="cmd_fora",
                nome_tool="cmd_fora",
                executor="cli",
                efeito="read",
                liberacao="liberado",
                efeito_classificado=True,
                categoria_id=cat.id,
            )
            c_pago = Comando(
                nome="cmd_pago",
                nome_tool="cmd_pago",
                executor="cli",
                pago=True,
                efeito="read",
                liberacao="liberado",
                efeito_classificado=True,
                categoria_id=cat.id,
            )
            sessao.add_all([c1, c2, c_fora, c_pago])
            sessao.flush()

            # Relação substitui entre c1 e c2
            sessao.add(Relacao(origem_id=c1.id, destino_id=c2.id, tipo="substitui"))

            eq = Equipe(nome="Eq")
            sessao.add(eq)
            sessao.flush()
            eq.comandos.extend([c1, c2, c_pago])

            # Regra 6: dois grupos com interseção (c1) expandem sem duplicar
            g1 = GrupoPersonalizado(nome="G1", equipe_id=eq.id)
            g2 = GrupoPersonalizado(nome="G2", equipe_id=eq.id)
            sessao.add_all([g1, g2])
            sessao.flush()
            g1.comandos.extend([c1, c_pago])
            g2.comandos.append(c1)

            ag = AgenteClasse(
                equipe_id=eq.id,
                nome="orq",
                modelo="fake",
                policy={"ferramentas": {"permitir_pago": False}},
            )
            sessao.add(ag)
            sessao.flush()
            obj = Objetivo(agente_id=ag.id, nome="responder")
            sessao.add(obj)
            sessao.commit()

            # Regra 4: write sempre exige aprovação; desligar é recusado
            assert composicao.exige_aprovacao(c2) is True
            with pytest.raises(ValueError, match="Regra 4"):
                composicao.validar_policy_aprovacao(c2, exigir_aprovacao=False)

            # Regra 1: comando fora da equipe falha
            with pytest.raises(ValueError, match="Regra 1"):
                composicao.associar_comando_objetivo(sessao, obj.id, c_fora.id)

            # Regra 7: c1 e c2 ligados por substitui não coexistem
            composicao.associar_comando_objetivo(sessao, obj.id, c1.id)
            with pytest.raises(ValueError, match="Regra 7"):
                composicao.associar_comando_objetivo(sessao, obj.id, c2.id)

            # Regra 6 + Regra 3: expandir grupos deduplica e policy exclui pago
            expandidos = composicao.expandir_grupos_equipe(sessao, eq.id, [g1.id, g2.id])
            assert [c.id for c in expandidos] == [c1.id, c_pago.id]
            efetivos = composicao.resolver_comandos_do_objetivo(
                sessao, obj.id, grupo_ids=[g1.id, g2.id]
            )
            assert [c.id for c in efetivos] == [c1.id]

            # CHECK no banco: exclude não pode ser obrigatorio
            sessao.add(
                ObjetivoComando(
                    objetivo_id=obj.id,
                    comando_id=c_pago.id,
                    participacao="exclude",
                    obrigatorio=True,
                )
            )
            with pytest.raises(IntegrityError):
                sessao.flush()
            sessao.rollback()

            # Regra 8: ArtefatoRef desatualizado
            arq = tmp_path / "obj.md"
            arq.write_text("v1", encoding="utf-8")
            digest_v1 = "sha256:" + hashlib.sha256(b"v1").hexdigest()
            sessao.add(
                ArtefatoRef(tipo="objetivo", caminho="obj.md", digest=digest_v1)
            )
            sessao.commit()
            assert composicao.verificar_artefatos_desatualizados(sessao, raiz=tmp_path) == []

            arq.write_text("v2", encoding="utf-8")
            desat = composicao.verificar_artefatos_desatualizados(sessao, raiz=tmp_path)
            assert len(desat) == 1
            assert desat[0]["motivo"] == "digest_divergente"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# API S5, Invariantes, Projeções e Verificadores embutidos do preflight
# ---------------------------------------------------------------------------


def test_api_s5_objetivo_409_invariantes_adaptadores_e_projecoes(tmp_path: Path, monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("OPERATOR_TOKEN", "op-s5")
    get_settings.cache_clear()
    engine, SessionLocal = _novo_banco(tmp_path)

    def _override_get_db():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app, headers={"X-Operator-Token": "op-s5"})

        # Equipe rejeita adaptador próprio pela API
        resp_adp = client.post(
            "/api/equipes",
            json={"nome": "EqCustom", "adaptadores": {"contexto": {"ref": "mod:Cls"}}},
        )
        assert resp_adp.status_code == 422

        eq = client.post(
            "/api/equipes",
            json={"nome": "EqS5", "adaptadores": {"contexto": "pasta"}},
        ).json()
        cat = client.post(
            "/api/categorias", json={"nome": "CatS5", "super_grupo": "cli"}
        ).json()
        cmd_lib = client.post(
            "/api/comandos",
            json={"nome": "cmd_lib", "nome_tool": "cmd_lib", "categoria_id": cat["id"]},
        ).json()
        cmd_quar = client.post(
            "/api/comandos",
            json={"nome": "cmd_quar", "nome_tool": "cmd_quar", "categoria_id": cat["id"]},
        ).json()
        cmd_fora = client.post(
            "/api/comandos",
            json={"nome": "cmd_fora", "nome_tool": "cmd_fora", "categoria_id": cat["id"]},
        ).json()

        # Libera apenas cmd_lib no banco
        with SessionLocal() as s:
            obj_lib = s.get(Comando, cmd_lib["id"])
            assert obj_lib is not None
            obj_lib.liberacao = "liberado"
            obj_lib.efeito_classificado = True
            obj_lib.efeito = "read"
            s.commit()

        client.put(f"/api/equipes/{eq['id']}/comandos/{cmd_lib['id']}")
        client.put(f"/api/equipes/{eq['id']}/comandos/{cmd_quar['id']}")

        ag = client.post(
            "/api/agentes",
            json={
                "equipe_id": eq["id"],
                "nome": "orquestrador",
                "modelo": "fake-llm",
                "observabilidade": {"provedor": "langfuse", "chaves_env": ["LANGFUSE_KEY"]},
            },
        )
        assert ag.status_code == 201, ag.text
        ag_id = ag.json()["id"]

        obj = client.post(
            f"/api/agentes/{ag_id}/objetivos",
            json={"nome": "responder", "modo": "agentico"},
        )
        assert obj.status_code == 201, obj.text
        obj_id = obj.json()["id"]

        # Aceitação: comando fora da equipe retorna 409
        resp_fora = client.post(
            f"/api/objetivos/{obj_id}/comandos",
            json={"comando_id": cmd_fora["id"], "participacao": "include"},
        )
        assert resp_fora.status_code == 409

        assert (
            client.post(
                f"/api/objetivos/{obj_id}/comandos",
                json={"comando_id": cmd_lib["id"], "participacao": "include"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/api/objetivos/{obj_id}/comandos",
                json={"comando_id": cmd_quar["id"], "participacao": "include"},
            ).status_code
            == 201
        )

        # Projeção ferramentas_do_consumer nunca mostra tool em quarentena
        resp_proj = client.get(
            f"/api/projecoes/ferramentas_do_consumer"
            f"?equipe_id={eq['id']}&agente_id={ag_id}&objetivo_id={obj_id}"
        )
        assert resp_proj.status_code == 200, resp_proj.text
        proj = resp_proj.json()
        assert proj["total"] == 1
        assert [i["nome_tool"] for i in proj["itens"]] == ["cmd_lib"]
        assert proj["digest"].startswith("sha256:")

        # Projeções catalogo e lacunas
        resp_cat = client.get("/api/projecoes/catalogo")
        assert resp_cat.status_code == 200
        assert resp_cat.json()["total"] == 3

        resp_lac = client.get("/api/projecoes/lacunas")
        assert resp_lac.status_code == 200
        assert resp_lac.json()["total"] >= 2

        # Invariante sem regras é aceita e marcada não executável
        inv_doc = client.post(
            "/api/invariantes",
            json={"codigo": "INV-DOC", "enunciado": "Apenas documentada", "regras": []},
        )
        assert inv_doc.status_code == 201, inv_doc.text
        assert inv_doc.json()["executavel"] is False

        inv_exec = client.post(
            "/api/invariantes",
            json={
                "codigo": "INV-RO",
                "enunciado": "Somente leitura",
                "regras": [{"tipo": "efeito_maximo", "efeito": "read"}],
            },
        )
        assert inv_exec.status_code == 201
        assert inv_exec.json()["executavel"] is True

        client.post(
            f"/api/equipes/{eq['id']}/invariantes",
            json={"invariante_id": inv_doc.json()["id"]},
        )
        client.post(
            f"/api/equipes/{eq['id']}/invariantes",
            json={"invariante_id": inv_exec.json()["id"]},
        )
        assert len(client.get(f"/api/equipes/{eq['id']}/invariantes").json()) == 2
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        get_settings.cache_clear()


def test_verificadores_embutidos_preflight_e_regra_9(tmp_path: Path):
    engine, SessionLocal = _novo_banco(tmp_path)
    try:
        with SessionLocal() as sessao:
            cat = Categoria(nome="CLI", super_grupo="cli")
            sessao.add(cat)
            sessao.flush()
            cmd_write = Comando(
                nome="seif_write",
                nome_tool="seif_write",
                executor="cli",
                efeito="write",
                aprovacao="nenhuma",
                liberacao="quarentena",
                efeito_classificado=False,
                categoria_id=cat.id,
            )
            eq = Equipe(nome="Eq")
            sessao.add_all([cmd_write, eq])
            sessao.flush()
            ag = AgenteClasse(
                equipe_id=eq.id,
                nome="a",
                modelo="m",
                observabilidade={"provedor": "langfuse", "chaves_env": ["LANGFUSE_SECRET"]},
            )
            inv_ro = composicao.criar_invariante(
                sessao,
                codigo="INV-RO",
                enunciado="Só leitura",
                regras=[{"tipo": "efeito_maximo", "efeito": "read"}],
            )
            inv_doc = composicao.criar_invariante(
                sessao,
                codigo="INV-DOC",
                enunciado="Sem regras",
                regras=[],
            )
            sessao.add(ag)
            sessao.commit()

            assert preflight_embutidos.verificar_tools_liberadas([cmd_write])[0]["codigo"] == (
                "TOOL_NAO_LIBERADA"
            )
            assert (
                preflight_embutidos.verificar_efeito_classificado([cmd_write])[0]["codigo"]
                == "EFEITO_NAO_CLASSIFICADO"
            )
            bloq, incog = preflight_embutidos.verificar_invariantes(
                [cmd_write], [inv_ro, inv_doc]
            )
            assert bloq[0]["codigo"] == "INVARIANTE_VIOLADA"
            assert bloq[0]["invariante"] == "INV-RO"
            assert incog[0]["codigo"] == "INVARIANTE_NAO_EXECUTAVEL"

            avisos = preflight_embutidos.verificar_observabilidade(
                ag, env={"LANGSMITH_TRACING": "true"}
            )
            codigos = {a["codigo"] for a in avisos}
            assert "OBSERVABILIDADE_VAR_AUSENTE" in codigos
            assert "LANGSMITH_TRACING_ATIVO" in codigos
    finally:
        engine.dispose()

    # Regra 9: núcleo S5 sem FastAPI
    for arq in (
        Path("src/langchain_seif/policy.py"),
        Path("src/langchain_seif/capacidades.py"),
        Path("src/langchain_seif/services/composicao.py"),
        Path("src/langchain_seif/services/projecao.py"),
        Path("src/langchain_seif/services/preflight_embutidos.py"),
    ):
        assert "fastapi" not in arq.read_text(encoding="utf-8").lower()
    # Evita warning de variável não usada caso projecao seja importado
    assert projecao.PERSPECTIVAS_VALIDAS == (
        "catalogo",
        "ferramentas_do_consumer",
        "lacunas",
    )
