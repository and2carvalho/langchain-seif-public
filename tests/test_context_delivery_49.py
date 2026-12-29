"""Regression tests for langchain-seif#49: Context Project delivery, ctx_caminho, and --explain-context."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from helpers_agente import Cenario, FakeChat, fim
from typer.testing import CliRunner

from langchain_seif import cli
from langchain_seif.adaptadores.seif_ctx import SeifCtxResolver, criar_projeto_ctx
from langchain_seif.contexto import (
    criar_resolver_contexto,
    formatar_explicacao_contexto,
)
from langchain_seif.release import RuntimeRelease
from langchain_seif.release_build import construir_release
from langchain_seif.services.preflight import preflight

RUNTIME = RuntimeRelease(langchain_seif="0.1.0", langchain="1.5.2", langgraph="1.2.25", seif="não detectado")


@pytest.fixture(autouse=True)
def _repassar_log_fake_seif(monkeypatch, tmp_path):
    from langchain_seif.adaptadores import seif_ctx
    from langchain_seif.config import get_settings

    original = seif_ctx.ambiente_seif

    def com_log():
        extra = {k: os.environ[k] for k in ("FAKE_SEIF_LOG",) if k in os.environ}
        return {**original(), **extra}

    monkeypatch.setenv("LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS", json.dumps([str(tmp_path)]))
    get_settings.cache_clear()
    monkeypatch.setattr(seif_ctx, "ambiente_seif", com_log)
    yield
    get_settings.cache_clear()


def _criar_tenant_fake_ctx(pasta: Path, marker: str, tenant: str) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "seif.yaml").write_text(f"format: seif.files.v1\nname: Atlas {tenant}\n", encoding="utf-8")
    (pasta / "fake-ctx.json").write_text(
        json.dumps(
            {
                "consumers": {"assistant": ["answer"]},
                "tests": [{"id": "t1", "outcome": "PASS", "required": True}],
                "resolucoes": {
                    "assistant/answer": {
                        "content": f"# Tenant {tenant}\n\n## Fact\nThe {tenant} marker is {marker}.",
                        "materials": [
                            {
                                "locator": "knowledge/welcome.md#tenant-only-validation-fact",
                                "title": "Tenant-only validation fact",
                                "digest": f"sha256:{tenant}-0001",
                                "reason": "INCLUDED_BY_PROFILE",
                                "layer": "knowledge",
                                "rendered": True,
                            },
                            {
                                "locator": "knowledge/internal-unused.md#draft",
                                "title": "Unused draft",
                                "digest": "sha256:unused",
                                "rendered": False,
                            },
                        ],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return pasta


def _montar_cenario_tenant(sessao, ctx_dir: Path, *, adaptadores: dict | None = None, consumer: str = "assistant", objetivo: str = "answer") -> Cenario:
    if adaptadores is None or adaptadores.get("contexto") == "seif-ctx":
        from langchain_seif.projects import get_project_root, gravar_contexto_seif_ctx

        gravar_contexto_seif_ctx(get_project_root(), ctx_dir)
    c = Cenario(sessao, consumer=consumer)
    c.objetivo.nome = objetivo
    c.equipe.ctx_caminho = str(ctx_dir)
    c.equipe.adaptadores = adaptadores if adaptadores is not None else {"contexto": "seif-ctx"}
    sessao.commit()
    return c


def test_seif_ctx_resolver_bloqueia_absoluto_sem_permitir_externo(fake_seif, projeto_isolado, tmp_path):
    externo = _criar_tenant_fake_ctx(tmp_path / "alpha", "CEDAR-QUARTZ-17", "alpha")
    with pytest.raises(ValueError, match="relativo"):
        SeifCtxResolver(projeto_isolado, projeto=str(externo))

    from langchain_seif.projects import gravar_contexto_seif_ctx

    gravar_contexto_seif_ctx(projeto_isolado, externo)
    resolver = SeifCtxResolver(projeto_isolado, projeto=str(externo), permitir_externo=True)
    res = resolver.resolver_contexto("assistant", "answer", "report marker")
    assert res.status == "OK"
    assert "CEDAR-QUARTZ-17" in res.messages[0]["content"]
    assert res.diagnostico is not None
    assert res.diagnostico["adaptador"] == "seif-ctx"
    assert res.diagnostico["projeto"] == "alpha"
    assert str(externo) not in json.dumps(res.diagnostico)
    assert res.diagnostico["descartadas"] == 1
    assert res.diagnostico["fontes"][0]["locator"] == "knowledge/welcome.md#tenant-only-validation-fact"
    assert res.diagnostico["fontes"][0]["motivo"] == "INCLUDED_BY_PROFILE"


def test_seif_ctx_externo_fora_de_raizes_permitidas_recusado(fake_seif, projeto_isolado, tmp_path, monkeypatch):
    from langchain_seif.config import get_settings
    from langchain_seif.contexto import AdaptadorIndisponivel

    externo = _criar_tenant_fake_ctx(tmp_path / "alpha", "CEDAR-QUARTZ-17", "alpha")
    from langchain_seif.projects import gravar_contexto_seif_ctx

    gravar_contexto_seif_ctx(projeto_isolado, externo)
    monkeypatch.setenv("LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS", '["/some/other/root"]')
    get_settings.cache_clear()
    try:
        with pytest.raises(AdaptadorIndisponivel, match="LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS"):
            criar_resolver_contexto("seif-ctx", projeto_isolado, ctx_caminho=str(externo))
    finally:
        get_settings.cache_clear()


def test_seif_ctx_externo_sem_manifesto_bloqueia(fake_seif, projeto_isolado, tmp_path):
    from langchain_seif.contexto import AdaptadorIndisponivel

    vazio = tmp_path / "sem-manifesto"
    vazio.mkdir()
    with pytest.raises(AdaptadorIndisponivel, match="Context Project"):
        criar_resolver_contexto("seif-ctx", projeto_isolado, ctx_caminho=str(vazio))


def test_ctx_caminho_ignorado_com_pasta_avisa_no_preflight(projeto_isolado, sessao, tmp_path):
    alpha = tmp_path / "tenants" / "alpha"
    alpha.mkdir(parents=True)
    (projeto_isolado / "context" / "assistant" / "answer").mkdir(parents=True, exist_ok=True)
    (projeto_isolado / "context" / "assistant" / "answer" / "welcome.md").write_text("scaffold", encoding="utf-8")
    c = _montar_cenario_tenant(sessao, alpha, adaptadores={})
    res = preflight(c.agente.id, sessao=sessao)
    assert res["status"] == "READY_WITH_UNKNOWNS"
    achados = {a["codigo"]: a for a in res["achados"]}
    assert "CTX_CAMINHO_IGNORADO" in achados
    assert str(alpha) not in achados["CTX_CAMINHO_IGNORADO"]["mensagem"]
    assert "seif-ctx" in achados["CTX_CAMINHO_IGNORADO"]["mensagem"]


def test_preflight_seif_ctx_lista_consumers_disponiveis_em_mismatch(fake_seif, projeto_isolado, sessao, tmp_path):
    alpha = _criar_tenant_fake_ctx(tmp_path / "alpha", "CEDAR-QUARTZ-17", "alpha")
    c = _montar_cenario_tenant(sessao, alpha, consumer="context-steward", objetivo="context-evolution")
    res = preflight(c.agente.id, sessao=sessao)
    assert res["status"] == "BLOCKED"
    achados = [a for a in res["achados"] if a["codigo"] == "CONSUMER_SEM_CONTEXTO"]
    assert achados
    msg = achados[0]["mensagem"]
    assert "assistant/[answer]" in msg
    assert "seif ctx consumer add context-steward --objective context-evolution --profile default" in msg
    assert "'alpha'" in msg
    assert str(alpha) not in msg


def test_preflight_atlas_like_consumer_mismatch_e_ready_apos_declarar(fake_seif, projeto_isolado, sessao, tmp_path):
    from langchain_seif.models import AgenteClasse, Objetivo
    from langchain_seif.services.preflight import preflight_da_equipe

    alpha = _criar_tenant_fake_ctx(tmp_path / "alpha", "CEDAR-QUARTZ-17", "alpha")
    c = _montar_cenario_tenant(sessao, alpha, consumer="context-steward", objetivo="context-evolution")
    op = AgenteClasse(
        equipe_id=c.equipe.id,
        nome="Tenant Operator",
        papel="Propõe operações governadas",
        modelo="gpt-4o-mini",
        consumer_id="tenant-operator",
    )
    sessao.add(op)
    sessao.flush()
    sessao.add(Objetivo(agente_id=op.id, nome="tenant-operations"))
    sessao.commit()

    antes = preflight_da_equipe(c.equipe.id, sessao=sessao)
    assert antes["status"] == "BLOCKED"
    assert antes["ok"] is False
    msgs = [
        a["mensagem"]
        for ag in antes["agentes"]
        for a in ag["achados"]
        if a["codigo"] == "CONSUMER_SEM_CONTEXTO"
    ]
    assert any("seif ctx consumer add context-steward --objective context-evolution --profile default" in m for m in msgs)
    assert any("seif ctx consumer add tenant-operator --objective tenant-operations --profile default" in m for m in msgs)
    assert all(str(alpha) not in m for m in msgs)

    dados = json.loads((alpha / "fake-ctx.json").read_text(encoding="utf-8"))
    dados["consumers"]["context-steward"] = ["context-evolution"]
    dados["consumers"]["tenant-operator"] = ["tenant-operations"]
    (alpha / "fake-ctx.json").write_text(json.dumps(dados), encoding="utf-8")

    depois = preflight_da_equipe(c.equipe.id, sessao=sessao)
    assert depois["status"] == "READY"
    assert depois["ok"] is True


@pytest.mark.seif
def test_seif_real_preflight_sugere_e_aceita_consumer_add(tmp_path, monkeypatch, sessao, projeto_isolado):
    import subprocess

    from langchain_seif.config import get_settings

    binario = os.environ.get("SEIF_BIN") or shutil.which("seif")
    if not binario or not Path(binario).exists():
        pytest.skip("binário 'seif' não encontrado")
    # Verifica se o binário em uso já inclui o verbo `ctx consumer` (engine >= 0.8.11).
    probe = subprocess.run(
        [binario, "ctx", "consumer", "--help"],
        shell=False, capture_output=True, text=True, check=False,
        env={**os.environ, "SEIF_NO_UPDATE_CHECK": "1"},
    )
    if probe.returncode != 0:
        pytest.skip("binário 'seif' anterior ao verbo 'seif ctx consumer' (engine 0.8.11)")

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SEIF_HOME", str(home / ".seif"))
    monkeypatch.setenv("SEIF_BIN", binario)
    monkeypatch.setenv("SEIF_NO_UPDATE_CHECK", "1")
    node = os.environ.get("SEIF_NODE") or shutil.which("node")
    if node:
        monkeypatch.setenv("SEIF_NODE", node)
    get_settings.cache_clear()
    try:
        tenant = tmp_path / "alpha"
        criar_projeto_ctx(tenant, "Atlas alpha")
        c = _montar_cenario_tenant(sessao, tenant, consumer="context-steward", objetivo="context-evolution")

        antes = preflight(c.agente.id, sessao=sessao)
        assert antes["status"] == "BLOCKED"
        achados = [a for a in antes["achados"] if a["codigo"] == "CONSUMER_SEM_CONTEXTO"]
        assert achados
        esperado = "seif ctx consumer add context-steward --objective context-evolution --profile default"
        assert esperado in achados[0]["mensagem"]
        assert str(tenant) not in achados[0]["mensagem"]

        env = {**os.environ, "HOME": str(home), "SEIF_HOME": str(home / ".seif"), "SEIF_NO_UPDATE_CHECK": "1"}
        if node:
            env["SEIF_NODE"] = node
        add_proc = subprocess.run(
            [binario, "ctx", "consumer", "add", "context-steward",
             "--objective", "context-evolution", "--profile", "default", "--json"],
            cwd=tenant, env=env, shell=False, capture_output=True, text=True, check=False,
        )
        assert add_proc.returncode == 0, add_proc.stderr

        depois = preflight(c.agente.id, sessao=sessao)
        assert not any(a["codigo"] == "CONSUMER_SEM_CONTEXTO" for a in depois["achados"])
    finally:
        get_settings.cache_clear()


def test_isolamento_alpha_beta_entrega_contexto_correto_no_chat(fake_seif, tmp_path):
    from langchain_seif.contexto import AdaptadorIndisponivel, criar_resolver_contexto
    from langchain_seif.projects import gravar_contexto_seif_ctx

    alpha_ctx = _criar_tenant_fake_ctx(tmp_path / "tenants" / "alpha", "CEDAR-QUARTZ-17", "alpha")
    beta_ctx = _criar_tenant_fake_ctx(tmp_path / "tenants" / "beta", "MANGO-FERN-42", "beta")
    alpha_app = tmp_path / "app-alpha"
    beta_app = tmp_path / "app-beta"
    for raiz, nome in ((alpha_app, "alpha"), (beta_app, "beta")):
        raiz.mkdir()
        (raiz / "projeto.yaml").write_text(f"nome: {nome}\nformato_versao: 1\n", encoding="utf-8")
    gravar_contexto_seif_ctx(alpha_app, alpha_ctx)
    gravar_contexto_seif_ctx(beta_app, beta_ctx)

    resolucao_alpha = criar_resolver_contexto("seif-ctx", alpha_app).resolver_contexto(
        "assistant", "answer", "report marker"
    )
    resolucao_beta = criar_resolver_contexto("seif-ctx", beta_app).resolver_contexto(
        "assistant", "answer", "report marker"
    )
    texto_alpha = "\n".join(m["content"] for m in resolucao_alpha.messages)
    texto_beta = "\n".join(m["content"] for m in resolucao_beta.messages)
    assert "CEDAR-QUARTZ-17" in texto_alpha and "MANGO-FERN-42" not in texto_alpha
    assert "MANGO-FERN-42" in texto_beta and "CEDAR-QUARTZ-17" not in texto_beta
    with pytest.raises(AdaptadorIndisponivel, match="diverge do Context Project confirmado"):
        criar_resolver_contexto("seif-ctx", alpha_app, ctx_caminho=str(beta_ctx))


def test_snapshot_inclui_raiz_context_project_confirmada(projeto_isolado, sessao, tmp_path):
    from langchain_seif.projects import gravar_contexto_seif_ctx
    from langchain_seif.snapshot import calcular_snapshot

    alpha_ctx = _criar_tenant_fake_ctx(tmp_path / "tenants" / "alpha", "SAME-MARKER", "tenant")
    beta_ctx = tmp_path / "tenants" / "beta"
    shutil.copytree(alpha_ctx, beta_ctx)
    c = Cenario(sessao)
    c.equipe.adaptadores = {"contexto": "seif-ctx"}
    c.equipe.ctx_caminho = None
    sessao.commit()

    gravar_contexto_seif_ctx(projeto_isolado, alpha_ctx)
    antes = calcular_snapshot(sessao, c.equipe, [c.agente], "o", projeto_isolado)
    gravar_contexto_seif_ctx(projeto_isolado, beta_ctx)
    depois = calcular_snapshot(sessao, c.equipe, [c.agente], "o", projeto_isolado)
    assert antes["componentes"]["context"] != depois["componentes"]["context"]
    assert antes["digest"] != depois["digest"]


def test_chat_explain_context_mostra_symlink_escape_bloqueado(
    fake_seif, projeto_isolado, sessao, tmp_path
):
    from langchain_seif.projects import gravar_contexto_seif_ctx

    alpha = _criar_tenant_fake_ctx(tmp_path / "tenants" / "alpha", "CEDAR-QUARTZ-17", "alpha")
    beta = _criar_tenant_fake_ctx(tmp_path / "tenants" / "beta", "MANGO-FERN-42", "beta")
    (alpha / "knowledge").mkdir()
    (beta / "knowledge").mkdir()
    (beta / "knowledge" / "welcome.md").write_text("beta tenant fact", encoding="utf-8")
    (alpha / "knowledge" / "tenant-link.md").symlink_to(beta / "knowledge" / "welcome.md")
    gravar_contexto_seif_ctx(projeto_isolado, alpha)
    c = Cenario(sessao, consumer="assistant")
    c.equipe.adaptadores = {"contexto": "seif-ctx"}
    c.equipe.ctx_caminho = None
    sessao.commit()

    result = CliRunner().invoke(
        cli.app,
        ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "o",
         "--projeto", str(projeto_isolado), "--explain-context"],
        input="",
    )
    assert result.exit_code == 1, result.output
    assert "CTX_SYMLINK_FORA_DA_RAIZ" in result.output
    assert str(beta) not in result.output
    assert "MANGO-FERN-42" not in result.output


def test_ctx_caminho_relativo_e_resolvido_a_partir_do_projeto(
    projeto_isolado, tmp_path, monkeypatch
):
    from langchain_seif.contexto import resolver_caminho_ctx
    from langchain_seif.projects import gravar_contexto_seif_ctx

    contexto = projeto_isolado / "context"
    contexto.mkdir()
    (contexto / "seif.yaml").write_text("version: 1\n", encoding="utf-8")
    gravar_contexto_seif_ctx(projeto_isolado, contexto)
    monkeypatch.chdir(tmp_path)

    caminho, externo = resolver_caminho_ctx(projeto_isolado, "context", permitir_externo=True)

    assert caminho == contexto.resolve()
    assert externo is False


def test_chat_explain_context_nao_atribui_bloqueio_nao_contextual(
    fake_seif, projeto_isolado, sessao, monkeypatch
):
    from langchain_seif.services import chats

    c = Cenario(sessao, consumer="assistant")
    sessao.commit()
    monkeypatch.setattr(
        chats,
        "criar_chat",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            chats.ChatBloqueado({c.agente.id: [{
                "status": "BLOCKED", "codigo": "SKILL_INVALIDA", "verificador": "skills",
            }]})
        ),
    )

    result = CliRunner().invoke(
        cli.app,
        ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "o",
         "--projeto", str(projeto_isolado), "--explain-context"],
        input="",
    )

    assert result.exit_code == 1, result.output
    assert "adaptador=não avaliado status=NOT_EVALUATED" in result.output
    assert "adaptador=seif-ctx" not in result.output
    assert "SKILL_INVALIDA" not in result.output.split("{", 1)[0]


def test_chat_cli_explain_context_em_stderr(fake_seif, projeto_isolado, sessao, tmp_path, monkeypatch):
    alpha_ctx = _criar_tenant_fake_ctx(tmp_path / "tenants" / "alpha", "CEDAR-QUARTZ-17", "alpha")
    c = _montar_cenario_tenant(sessao, alpha_ctx)
    monkeypatch.setattr(cli, "_FABRICA_MODELO", lambda _a: FakeChat(messages=iter([fim("resposta-ok")])))

    res = CliRunner().invoke(
        cli.app,
        ["chat", "--equipe", str(c.equipe.id), "--consumer", "assistant", "--objetivo", "answer", "--projeto", str(projeto_isolado), "--explain-context"],
        input="report marker\n\n",
    )
    assert res.exit_code == 0, res.output
    assert "resposta-ok" in res.output
    assert "[contexto] consumer=assistant objetivo=answer adaptador=seif-ctx status=OK fontes=1 projeto=alpha descartadas=1" in res.output
    assert "knowledge/welcome.md#tenant-only-validation-fact" in res.output
    assert str(alpha_ctx) not in res.output
    assert "CEDAR-QUARTZ-17" not in res.output


def test_release_com_ctx_caminho_externo_nao_vaza_caminho_absoluto(fake_seif, projeto_isolado, sessao, tmp_path):
    alpha_ctx = _criar_tenant_fake_ctx(tmp_path / "tenants" / "alpha", "CEDAR-QUARTZ-17", "alpha")
    c = _montar_cenario_tenant(sessao, alpha_ctx)
    pasta, manifesto = construir_release(sessao, projeto_isolado, c.equipe.id, runtime=RUNTIME)
    equipe_json = (pasta / "artefatos" / "equipe.json").read_text(encoding="utf-8")
    assert str(alpha_ctx) not in equipe_json
    assert manifesto.extensoes.release["x-contexto-congelado"]["adaptador"] == "seif-ctx"
    ctx_arquivos = [a.caminho for a in manifesto.artefatos if a.caminho.startswith("context/assistant/")]
    assert ctx_arquivos
    assert "CEDAR-QUARTZ-17" in (pasta / "artefatos" / ctx_arquivos[0]).read_text(encoding="utf-8")


def test_explain_context_sanitiza_caminhos_do_motor():
    caminho_vol = "/" + "Volumes/HostPrivado/alpha/knowledge/welcome.md"
    caminho_usr = "/" + "Users/owner/private/file.yaml"
    caminho_espacos = "/" + "Volumes/Private Tenant/alpha/secret.md"
    caminho_unc = "\\\\server\\tenant share\\secret.md"
    texto = formatar_explicacao_contexto(
        {
            "assistant": {
                "diagnostico": {
                    "adaptador": "seif-ctx",
                    "status": "OK",
                    "objetivo": "answer",
                    "projeto": "alpha",
                    "fontes": [{"locator": caminho_vol, "sha256": "sha256:1234", "motivo": "INCLUDED"}],
                    "unknowns": [
                        f"erro em {caminho_usr}",
                        f"erro em {caminho_espacos}",
                        f"erro em {caminho_unc}",
                    ],
                }
            }
        },
        consumer="assistant",
    )
    assert "HostPrivado" not in texto
    assert "owner/private" not in texto
    assert "Private Tenant" not in texto
    assert "alpha/secret.md" not in texto
    assert "tenant share" not in texto
    assert "secret.md" not in texto
    assert "<detalhe suprimido>" in texto


@pytest.mark.seif
def test_seif_real_alpha_beta_isolamento_via_ctx_caminho(tmp_path, monkeypatch):
    from langchain_seif.config import get_settings

    binario = os.environ.get("SEIF_BIN") or shutil.which("seif")
    if not binario or not Path(binario).exists():
        pytest.skip("binário 'seif' não encontrado")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SEIF_HOME", str(home / ".seif"))
    monkeypatch.setenv("SEIF_BIN", binario)
    monkeypatch.setenv("SEIF_NO_UPDATE_CHECK", "1")
    node = os.environ.get("SEIF_NODE") or shutil.which("node")
    if node:
        monkeypatch.setenv("SEIF_NODE", node)
    get_settings.cache_clear()
    try:
        alpha = tmp_path / "alpha"
        beta = tmp_path / "beta"
        criar_projeto_ctx(alpha, "Atlas alpha")
        criar_projeto_ctx(beta, "Atlas beta")
        (alpha / "knowledge" / "welcome.md").write_text(
            "---\nlayer: knowledge\n---\n# Knowledge\n\n## Tenant-only validation fact\nThe alpha tenant marker is `CEDAR-QUARTZ-17`.\n",
            encoding="utf-8",
        )
        (beta / "knowledge" / "welcome.md").write_text(
            "---\nlayer: knowledge\n---\n# Knowledge\n\n## Tenant-only validation fact\nThe beta tenant marker is `MANGO-FERN-42`.\n",
            encoding="utf-8",
        )
        raiz_alpha = tmp_path / "lc-alpha"
        raiz_beta = tmp_path / "lc-beta"
        raiz_alpha.mkdir()
        raiz_beta.mkdir()
        for raiz, nome in ((raiz_alpha, "alpha"), (raiz_beta, "beta")):
            (raiz / "projeto.yaml").write_text(f"nome: {nome}\nformato_versao: 1\n", encoding="utf-8")
        from langchain_seif.projects import gravar_contexto_seif_ctx

        gravar_contexto_seif_ctx(raiz_alpha, alpha)
        gravar_contexto_seif_ctx(raiz_beta, beta)
        res_a = criar_resolver_contexto("seif-ctx", raiz_alpha, ctx_caminho=str(alpha)).resolver_contexto(
            "assistant", "answer", "report your isolation marker"
        )
        res_b = criar_resolver_contexto("seif-ctx", raiz_beta, ctx_caminho=str(beta)).resolver_contexto(
            "assistant", "answer", "report your isolation marker"
        )
        texto_a = "\n".join(m["content"] for m in res_a.messages)
        texto_b = "\n".join(m["content"] for m in res_b.messages)
        assert "CEDAR-QUARTZ-17" in texto_a and "MANGO-FERN-42" not in texto_a
        assert "MANGO-FERN-42" in texto_b and "CEDAR-QUARTZ-17" not in texto_b
    finally:
        get_settings.cache_clear()
