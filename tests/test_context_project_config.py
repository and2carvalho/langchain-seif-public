"""Context Project choices are explicit, tenant scoped, and persisted per project."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.contexto import resolver_caminho_ctx
from langchain_seif.projects import contexto_seif_ctx_configurado, novo_projeto


def test_project_context_binding_requires_confirmation_and_persists(tmp_path: Path, fake_seif):
    context = tmp_path / "tenant-alpha"
    context.mkdir()
    (context / "seif.yaml").write_text("name: alpha\n", encoding="utf-8")
    project = tmp_path / "app-alpha"
    runner = CliRunner()

    denied = runner.invoke(
        app,
        ["projeto", "novo", str(project), "--nome", "Alpha", "--sem-seif",
         "--contexto-seif-ctx", str(context)],
    )
    assert denied.exit_code != 0
    assert not (project / "projeto.yaml").exists()

    accepted = runner.invoke(
        app,
        ["projeto", "novo", str(project), "--nome", "Alpha", "--sem-seif",
         "--contexto-seif-ctx", str(context), "--confirmar-contexto"],
    )
    assert accepted.exit_code == 0, accepted.output
    assert contexto_seif_ctx_configurado(project) == context.resolve()
    assert "contexto: seif-ctx" in (project / "projeto.yaml").read_text(encoding="utf-8")
    resolved, external = resolver_caminho_ctx(project, str(context), permitir_externo=True)
    assert resolved == context.resolve() and external
    from langchain_seif.contexto import criar_resolver_contexto

    resolver = criar_resolver_contexto("seif-ctx", project)
    assert resolver is not None and resolver.projeto == context.resolve()


def test_confirmed_project_context_activates_adapter_default_for_existing_and_new_teams(
    tmp_path: Path, fake_seif
):
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import Equipe
    from langchain_seif.projects import adaptadores_da_equipe
    from langchain_seif.services.catalogo import criar_equipe

    project = tmp_path / "project"
    novo_projeto(project, nome="Project", sem_seif=True)
    context = tmp_path / "tenant-context"
    context.mkdir()
    (context / "seif.yaml").write_text("name: tenant\n", encoding="utf-8")
    with criar_sessao_local()() as sessao:
        equipe = criar_equipe(sessao, nome="Existing")
        equipe_id = equipe.id
        explicit_pasta = criar_equipe(sessao, nome="Explicit pasta", adaptadores={"contexto": "pasta"})
        explicit_pasta_id = explicit_pasta.id
        explicit = criar_equipe(sessao, nome="Explicit", adaptadores={"contexto": "desligado"})
        explicit_id = explicit.id

    linked = CliRunner().invoke(
        app,
        ["contexto", "iniciar-seif-ctx", "--projeto", str(project), "--caminho", str(context),
         "--confirmar-caminho"],
    )
    assert linked.exit_code == 0, linked.output
    manifesto = (project / "projeto.yaml").read_text(encoding="utf-8")
    assert "contexto: seif-ctx" in manifesto
    with criar_sessao_local()() as sessao:
        existing = sessao.get(Equipe, equipe_id)
        pasta = sessao.get(Equipe, explicit_pasta_id)
        preserved = sessao.get(Equipe, explicit_id)
        created = criar_equipe(sessao, nome="New")
        assert existing.adaptadores == {}
        assert created.adaptadores == {}
        assert adaptadores_da_equipe(project, existing.adaptadores)["contexto"] == "seif-ctx"
        assert adaptadores_da_equipe(project, pasta.adaptadores)["contexto"] == "pasta"
        assert preserved.adaptadores["contexto"] == "desligado"
        assert adaptadores_da_equipe(project, created.adaptadores)["contexto"] == "seif-ctx"


def test_project_context_default_is_scoped_when_projects_share_database(tmp_path: Path, monkeypatch):
    from langchain_seif.config import get_settings
    from langchain_seif.projects import adaptadores_da_equipe, set_active_project

    context = tmp_path / "tenant-context"
    context.mkdir()
    (context / "seif.yaml").write_text("name: tenant\n", encoding="utf-8")
    project_a = tmp_path / "project-a"
    project_b = tmp_path / "project-b"
    for project, name in ((project_a, "A"), (project_b, "B")):
        project.mkdir()
        (project / "projeto.yaml").write_text(
            f"nome: {name}\nformato_versao: 1\n", encoding="utf-8"
        )
    monkeypatch.setenv("LANGCHAIN_SEIF_DATABASE_URL", f"sqlite:///{tmp_path / 'shared.sqlite'}")
    get_settings.cache_clear()

    from langchain_seif.database import criar_sessao_local, fechar_engines_projeto, init_db
    from langchain_seif.models import Equipe
    from langchain_seif.services.catalogo import criar_equipe

    set_active_project(project_a)
    init_db()
    with criar_sessao_local()() as sessao:
        team_a = criar_equipe(sessao, nome="A implicit")
        team_a_id = team_a.id
    set_active_project(project_b)
    with criar_sessao_local()() as sessao:
        team_b = criar_equipe(sessao, nome="B implicit")
        team_b_id = team_b.id

    set_active_project(project_a)
    gravado = CliRunner().invoke(
        app,
        ["contexto", "iniciar-seif-ctx", "--projeto", str(project_a), "--caminho", str(context),
         "--confirmar-caminho"],
    )
    assert gravado.exit_code == 0, gravado.output
    with criar_sessao_local()() as sessao:
        team_a_after = criar_equipe(sessao, nome="A after confirm")
        team_a = sessao.get(Equipe, team_a_id)
        team_b = sessao.get(Equipe, team_b_id)
        assert team_a.adaptadores == {}
        assert team_a_after.adaptadores == {}
        assert team_b.adaptadores == {}
        assert adaptadores_da_equipe(project_a, team_a.adaptadores)["contexto"] == "seif-ctx"
        assert adaptadores_da_equipe(project_a, team_a_after.adaptadores)["contexto"] == "seif-ctx"
        assert adaptadores_da_equipe(project_b, team_b.adaptadores).get("contexto", "pasta") == "pasta"
        assert adaptadores_da_equipe(project_b, team_a_after.adaptadores).get("contexto", "pasta") == "pasta"
    fechar_engines_projeto()
    get_settings.cache_clear()


def test_context_project_binding_respects_operator_ceiling(tmp_path: Path, monkeypatch):
    from langchain_seif.config import get_settings

    context = tmp_path / "tenant-beta"
    context.mkdir()
    (context / "seif.yaml").write_text("name: beta\n", encoding="utf-8")
    project = tmp_path / "app-beta"
    novo_projeto(
        project, nome="Beta", sem_seif=True,
        contexto_seif_ctx=context, confirmar_contexto=True,
    )
    monkeypatch.setenv("LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS", '["/some/other/root"]')
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="teto LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS"):
            resolver_caminho_ctx(project, str(context), permitir_externo=True)
    finally:
        get_settings.cache_clear()


def test_context_init_persists_created_context_root(tmp_path: Path):
    from langchain_seif.projects import novo_projeto

    project = tmp_path / "new-project"
    novo_projeto(project, nome="Novo", sem_seif=True)
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["contexto", "iniciar-seif-ctx", "--nome", "Atendimento", "--projeto", str(project)],
    )
    assert result.exit_code == 0, result.output
    assert contexto_seif_ctx_configurado(project) == (project / "context").resolve()


def test_context_init_existing_project_requires_confirmation(tmp_path: Path):
    project = tmp_path / "app"
    novo_projeto(project, nome="App", sem_seif=True)
    context = tmp_path / "tenant"
    context.mkdir()
    (context / "seif.yaml").write_text("name: tenant\n", encoding="utf-8")
    runner = CliRunner()

    denied = runner.invoke(
        app,
        ["contexto", "iniciar-seif-ctx", "--projeto", str(project), "--caminho", str(context)],
    )
    assert denied.exit_code != 0
    assert contexto_seif_ctx_configurado(project) is None

    accepted = runner.invoke(
        app,
        ["contexto", "iniciar-seif-ctx", "--projeto", str(project), "--caminho", str(context),
         "--confirmar-caminho"],
    )
    assert accepted.exit_code == 0, accepted.output
    assert contexto_seif_ctx_configurado(project) == context.resolve()


def test_iniciar_seif_ctx_activates_chat_explain_and_snapshot(
    tmp_path: Path, fake_seif, monkeypatch
):
    import json

    from helpers_agente import FakeChat, fim

    from langchain_seif import cli
    from langchain_seif.config import get_settings
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import AgenteClasse, Equipe, Objetivo
    from langchain_seif.snapshot import calcular_snapshot

    context = tmp_path / "tenant-alpha"
    context.mkdir()
    (context / "seif.yaml").write_text("name: alpha\n", encoding="utf-8")
    (context / "fake-ctx.json").write_text(
        json.dumps(
            {
                "consumers": {"assistant": ["answer"]},
                "tests": [{"id": "t1", "outcome": "PASS", "required": True}],
                "resolucoes": {
                    "assistant/answer": {
                        "content": "# Alpha\nMarker: CEDAR-QUARTZ-17",
                        "materials": [
                            {
                                "locator": "knowledge/welcome.md#marker",
                                "digest": "sha256:alpha-0001",
                                "reason": "INCLUDED_BY_PROFILE",
                                "rendered": True,
                            }
                        ],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    project = tmp_path / "app-alpha"
    runner = CliRunner()
    created = runner.invoke(app, ["projeto", "novo", str(project), "--nome", "Alpha", "--sem-seif"])
    assert created.exit_code == 0, created.output

    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="Alpha team", adaptadores={})
        sessao.add(equipe)
        sessao.flush()
        agente = AgenteClasse(
            equipe_id=equipe.id,
            nome="Assistant",
            papel="Answer from context",
            modelo="fake",
            consumer_id="assistant",
        )
        sessao.add(agente)
        sessao.flush()
        sessao.add(Objetivo(agente_id=agente.id, nome="answer"))
        sessao.commit()
        equipe_id = equipe.id

    bound = runner.invoke(
        app,
        ["contexto", "iniciar-seif-ctx", "--projeto", str(project), "--caminho", str(context),
         "--confirmar-caminho"],
    )
    assert bound.exit_code == 0, bound.output
    monkeypatch.setenv("LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS", json.dumps([str(tmp_path)]))
    get_settings.cache_clear()
    monkeypatch.setattr(cli, "_FABRICA_MODELO", lambda _a: FakeChat(messages=iter([fim("ok")])))
    try:
        with criar_sessao_local()() as sessao:
            eq = sessao.get(Equipe, equipe_id)
            snap = calcular_snapshot(sessao, eq, list(eq.agentes), "answer", project)
            assert snap["digest"]
        chatted = runner.invoke(
            app,
            ["chat", "--equipe", str(equipe_id), "--consumer", "assistant", "--objetivo", "answer",
             "--projeto", str(project), "--explain-context"],
            input="marker?\n\n",
        )
        assert chatted.exit_code == 0, chatted.output
        assert "adaptador=seif-ctx status=OK" in chatted.output
        assert "knowledge/welcome.md#marker" in chatted.output
        assert "CEDAR-QUARTZ-17" not in chatted.output
        assert str(context) not in chatted.output
    finally:
        get_settings.cache_clear()


def test_deleted_confirmed_context_blocks_preflight_without_fallback(
    tmp_path: Path, fake_seif
):
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import AgenteClasse, Equipe, Objetivo
    from langchain_seif.services.preflight import preflight

    context = tmp_path / "gone-tenant"
    context.mkdir()
    (context / "seif.yaml").write_text("name: gone\n", encoding="utf-8")
    project = tmp_path / "app-gone"
    novo_projeto(project, nome="Gone", sem_seif=True, contexto_seif_ctx=context, confirmar_contexto=True)
    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="Gone team", adaptadores={})
        sessao.add(equipe)
        sessao.flush()
        agente = AgenteClasse(
            equipe_id=equipe.id,
            nome="Assistant",
            papel="Answer from context",
            modelo="fake",
            consumer_id="assistant",
        )
        sessao.add(agente)
        sessao.flush()
        sessao.add(Objetivo(agente_id=agente.id, nome="answer"))
        sessao.commit()
        agente_id = agente.id

    (context / "seif.yaml").unlink()
    context.rmdir()
    with criar_sessao_local()() as sessao:
        res = preflight(agente_id, sessao=sessao)
    assert res["status"] == "BLOCKED"
    assert any(a.get("codigo") == "CONTEXTO_INVALIDO" for a in res["achados"])
