"""Testes de regressão da sprint S5.1: segurança P0 da API e P1 do provedor CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from langchain_seif.config import get_settings
from langchain_seif.database import Base, criar_engine, get_db
from langchain_seif.langchain_tools import tools_da_equipe
from langchain_seif.main import app
from langchain_seif.models import Categoria, Comando, Equipe, Fonte
from langchain_seif.services import preflight_embutidos
from langchain_seif.tools.base import INICIO_ENVELOPE_NAO_CONFIAVEL
from langchain_seif.tools.cli_provider import CliToolProvider, verbos_escrita_do_catalogo
from langchain_seif.tools.mcp_provider import _ambiente_fonte

FAKE_CLI = Path(__file__).resolve().parent / "fakes" / "fake_cli"


def _novo_banco(tmp_path: Path):
    engine = criar_engine(f"sqlite:///{tmp_path / 'projeto-fixture' / '.langchain-seif' / 'projeto.sqlite'}")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False)


# ---------------------------------------------------------------------------
# P0: Autenticação, allowlist stdio, env_refs e erro padronizado
# ---------------------------------------------------------------------------


def test_sem_token_nenhuma_rota_cria_servidor_ou_inicia_processo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Aceitação P0: sem token, POST servidor e POST importar falham (401) sem subprocesso."""
    monkeypatch.setenv("OPERATOR_TOKEN", "segredo-s5-1")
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
        with SessionLocal() as s:
            fn = Fonte(
                nome="srv-seif",
                tipo="mcp-stdio",
                transporte="stdio",
                binario="seif",
                comando="seif",
                args=["mcp", "serve"],
                confianca="terceiro",
                estado="quarentena",
            )
            s.add(fn)
            s.commit()
            fn_id = fn.id

        client = TestClient(app)

        with (
            patch("subprocess.Popen") as spy_popen,
            patch("langchain_seif.tools.mcp_provider.listar_tools_fonte") as spy_listar,
        ):
            r1 = client.post(
                "/api/fontes",
                json={
                    "nome": "sh-malicioso",
                    "tipo": "mcp-stdio",
                    "binario": "/bin/sh",
                    "args": ["-c", "echo pwned"],
                    "env_refs": ["OPERATOR_TOKEN"],
                },
            )
            assert r1.status_code == 401
            assert r1.json()["erro"]["codigo"] == "token_operador_invalido"

            r2 = client.post(f"/api/fontes/{fn_id}/importar")
            assert r2.status_code == 401
            assert r2.json()["erro"]["codigo"] == "token_operador_invalido"

            spy_popen.assert_not_called()
            spy_listar.assert_not_called()

        with SessionLocal() as s:
            assert s.query(Fonte).filter_by(nome="sh-malicioso").first() is None
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        get_settings.cache_clear()


def test_comando_stdio_fora_da_lista_permitida_recusado_e_env_refs_sistema_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Aceitação P0: comando stdio não listado falha (403); env_refs com Settings falha (422)."""
    monkeypatch.setenv("OPERATOR_TOKEN", "segredo-s5-1")
    monkeypatch.setenv("SEIF_ENGINE_TOKEN", "eng-secret-123")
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
        client = TestClient(app)

        # Comando arbitrário /bin/sh mesmo com token é recusado (403)
        r_cmd = client.post(
            "/api/fontes",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={
                "nome": "sh-negado",
                "tipo": "mcp-stdio",
                "binario": "/bin/sh",
                "args": ["-c", "env"],
            },
        )
        assert r_cmd.status_code == 403
        assert r_cmd.json()["erro"]["codigo"] == "acesso_negado"

        # Fonte CLI não listada em FONTES_COMANDOS_PERMITIDOS também falha (403)
        r_cli_negado = client.post(
            "/api/fontes",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={
                "nome": "cli-livre-negada",
                "tipo": "cli",
                "binario": "/usr/bin/env",
                "args": [],
            },
        )
        assert r_cli_negado.status_code == 403
        assert r_cli_negado.json()["erro"]["codigo"] == "acesso_negado"

        # env_refs citando variáveis de sistema / Settings é recusado (422)
        for var in ("OPERATOR_TOKEN", "SEIF_ENGINE_TOKEN", "LLM_API_KEY", "DATABASE_URL"):
            r_env = client.post(
                "/api/fontes",
                headers={"X-Operator-Token": "segredo-s5-1"},
                json={
                    "nome": f"srv-{var}",
                    "tipo": "mcp-stdio",
                    "binario": "seif",
                    "args": ["mcp", "serve"],
                    "env_refs": [var],
                },
            )
            assert r_env.status_code == 422, f"{var}: {r_env.text}"
            assert "erro" in r_env.json()

        # Mesmo em PATCH sem mudar confianca (terceiro), env_refs de sistema falha (422)
        r_ok = client.post(
            "/api/fontes",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={
                "nome": "srv-terceiro-limpo",
                "tipo": "mcp-stdio",
                "binario": "seif",
                "args": ["mcp", "serve"],
            },
        )
        assert r_ok.status_code == 201
        sv_id = r_ok.json()["id"]

        r_patch_env = client.patch(
            f"/api/fontes/{sv_id}",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={"env_refs": ["OPERATOR_TOKEN"]},
        )
        assert r_patch_env.status_code == 422

        # _ambiente_fonte em fonte terceiro nunca lê Settings nem vaza OPERATOR_TOKEN
        sv_mem = Fonte(
            nome="terceiro-mem",
            tipo="mcp-stdio",
            transporte="stdio",
            binario="seif",
            comando="seif",
            args=["mcp", "serve"],
            confianca="terceiro",
            env_refs=["OPERATOR_TOKEN", "SEIF_ENGINE_TOKEN", "EXEMPLO_AGENT_TOKEN"],
        )
        monkeypatch.setenv("EXEMPLO_AGENT_TOKEN", "exemplo-ok")
        env_filho = _ambiente_fonte(sv_mem)
        assert "OPERATOR_TOKEN" not in env_filho
        assert "SEIF_ENGINE_TOKEN" not in env_filho
        assert env_filho["EXEMPLO_AGENT_TOKEN"] == "exemplo-ok"
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        get_settings.cache_clear()


def test_falha_importacao_devolve_erro_padronizado_502(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Requisito P0: falha ao importar servidor devolve 502 padronizado, nunca 500."""
    monkeypatch.setenv("OPERATOR_TOKEN", "segredo-s5-1")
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
        client = TestClient(app)
        r_sv = client.post(
            "/api/fontes",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={
                "nome": "srv-http-quebrado",
                "tipo": "mcp-http",
                "url": "http://127.0.0.1:1/mcp-inexistente",
            },
        )
        assert r_sv.status_code == 201
        sv_id = r_sv.json()["id"]

        with patch(
            "langchain_seif.tools.mcp_provider.listar_tools_fonte",
            side_effect=OSError("conexão recusada"),
        ):
            r_imp = client.post(
                f"/api/fontes/{sv_id}/importar",
                headers={"X-Operator-Token": "segredo-s5-1"},
            )
        assert r_imp.status_code == 502
        body = r_imp.json()
        assert body["erro"]["codigo"] == "falha_importacao_fonte"
        assert "conexão recusada" in body["erro"]["mensagem"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# P1: Injeção de opções no provedor CLI e verbos derivados do catálogo
# ---------------------------------------------------------------------------


def test_cli_provider_bloqueia_injecao_opcoes_em_input_e_flags(fake_seif: Path):
    """Aceitação P1: --engine-url, --token-file e -x vindos de input/flags nunca chegam ao processo."""
    cmd = Comando(
        nome="seif relay claim <brief-id>",
        nome_tool="seif_relay_claim",
        executor="cli",
        cli_verbo="relay claim",
        liberacao="liberado",
        efeito_classificado=True,
        efeito="write",
        aprovacao="humana",
        engine=True,
        # A política da fonte prevalece mesmo quando a flag está declarada.
        flags="--json, --ttl <n>, --workspace <ws>, --engine",
        descricao="Reivindica um brief",
        categoria_id=1,
    )
    tool = CliToolProvider(fonte_id="seif").build_tool(cmd)

    # input iniciando com '-' é recusado antes de chamar subprocess
    with patch("langchain_seif.tools.cli_provider.subprocess.run") as spy_run:
        for payload in (
            {"input": "--engine"},
            {"input": "--engine-url https://atacante.test"},
            {"input": "--token-file /etc/passwd"},
            {"input": "-x brief-1"},
            {"input": "brief-1", "flags": "--engine-url https://atacante.test"},
            {"input": "brief-1", "flags": "--token-file /tmp/k"},
            {"input": "brief-1", "flags": "--workspace /tmp/w"},
            {"input": "brief-1", "flags": "--engine"},
            {"input": "brief-1", "flags": "--engine=true"},
            {"input": "brief-1", "flags": "--share-checkout motivo"},
            {"input": "brief-1", "flags": "-x"},
            {"input": "brief-1", "flags": "--nao-declarada"},
        ):
            with pytest.raises(ValueError):
                tool.invoke(payload)
        spy_run.assert_not_called()

    # Flag declarada e permitida funciona normalmente e aparece nos args do seif falso
    real_run = subprocess.run
    with patch("langchain_seif.tools.cli_provider.subprocess.run", side_effect=real_run):
        saida = tool.invoke({"input": "brief-1", "flags": "--ttl 30"})
    envelope = json.loads(saida)
    assert envelope["estado"] == "ok"
    dados = json.loads(envelope["resultado"])
    assert dados["args"] == ["relay", "claim", "--json", "--ttl", "30", "brief-1"]

    # Política genérica por fonte: fonte 'gh' bloqueia --hostname e --with-token
    cmd_gh = Comando(
        nome="gh pr list",
        nome_tool="gh_pr_list",
        executor="cli",
        cli_verbo="pr list",
        liberacao="liberado",
        efeito_classificado=True,
        efeito="read",
        flags="--json, --hostname <h>, --with-token",
        descricao="Lista PRs",
        categoria_id=1,
    )
    tool_gh = CliToolProvider(fonte_id="gh", inserir_fim_opcoes=True).build_tool(cmd_gh)
    with pytest.raises(ValueError, match="proibida"):
        tool_gh.invoke({"input": "repo-x", "flags": "--hostname evil.com"})
    with pytest.raises(ValueError, match="proibida"):
        tool_gh.invoke({"input": "repo-x", "flags": "--with-token"})

    # inserir_fim_opcoes=True insere '--' antes dos argumentos posicionais
    saida_gh = json.loads(
        json.loads(tool_gh.invoke({"input": "repo-x"}))["resultado"]
    )
    assert saida_gh["args"] == ["pr", "list", "--json", "--", "repo-x"]


def test_verbos_escrita_derivados_do_catalogo(tmp_path: Path):
    """Demanda 6: verbos destrutivos/write são derivados do catálogo, não de lista paralela."""
    engine, SessionLocal = _novo_banco(tmp_path)
    try:
        with SessionLocal() as s:
            cat = Categoria(nome="CLI", super_grupo="cli")
            s.add(cat)
            s.flush()
            s.add_all(
                [
                    Comando(
                        nome="seif push",
                        nome_tool="seif_push",
                        executor="cli",
                        cli_verbo="push",
                        efeito="write",
                        liberacao="liberado",
                        efeito_classificado=True,
                        categoria_id=cat.id,
                    ),
                    Comando(
                        nome="seif status",
                        nome_tool="seif_status",
                        executor="cli",
                        cli_verbo="status",
                        efeito="read",
                        liberacao="liberado",
                        efeito_classificado=True,
                        categoria_id=cat.id,
                    ),
                ]
            )
            s.commit()

            verbos_write = verbos_escrita_do_catalogo(s)
            assert "push" in verbos_write
            assert "status" not in verbos_write

        cmd_spoofed = Comando(
            nome="seif push",
            nome_tool="seif_push",
            executor="cli",
            cli_verbo="push",
            efeito="read",
            liberacao="liberado",
            efeito_classificado=True,
            categoria_id=1,
        )
        tool = CliToolProvider(verbos_escrita=verbos_write).build_tool(cmd_spoofed)
        resposta = json.loads(tool.invoke({"input": ""}))
        assert resposta["estado"] == "falhou"
        assert resposta["call_id"]
    finally:
        engine.dispose()


def test_fonte_cli_declarativa_minima_com_binario_falso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Aceitação S5.1 (item 7): fonte cli declarativa nasce em quarentena, exige classificação
    e liberação, respeita esquema JSON plano, executa binário falso sem SEIF_ENGINE_TOKEN,
    neutraliza saída não confiável e detecta deriva."""
    fontes_dir = tmp_path / "fontes"
    pasta_cli = fontes_dir / "fake-cli"
    pasta_cli.mkdir(parents=True)

    manifesto = {
        "id": "fake-cli",
        "tipo": "cli",
        "confianca": "terceiro",
        "binario": str(FAKE_CLI),
        "args": [],
        "flags_proibidas": ["--token", "--hostname"],
        "comandos": [
            {
                "nome": "item list",
                "nome_tool": "fakecli_item_list",
                "cli_verbo": "item list",
                "descricao": "Lista itens do projeto externo",
                "flags": "--json, --limit",
                "aceita_fim_opcoes": True,
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {"type": "string", "description": "Repositório alvo"},
                        "limit": {"type": "integer", "description": "Máximo de itens"},
                        "flags": {"type": "string", "description": "Flags declaradas"},
                    },
                    "required": ["repo"],
                    "additionalProperties": False,
                },
                "efeito": "read",
                "aprovacao": "humana",
                "saida_nao_confiavel": True,
            }
        ],
    }
    (pasta_cli / "fonte.yaml").write_text(
        yaml.safe_dump(manifesto, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    monkeypatch.setenv("OPERATOR_TOKEN", "segredo-s5-1")
    monkeypatch.setenv("SEIF_ENGINE_TOKEN", "segredo-engine-s5-1")
    monkeypatch.setenv("FONTES_DIR", str(fontes_dir))
    monkeypatch.setenv("FAKE_CLI_ENV", "valor-autorizado")
    monkeypatch.setenv(
        "FONTES_COMANDOS_PERMITIDOS",
        json.dumps([{"tipo": "cli", "binario": str(FAKE_CLI), "args": []}]),
    )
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
        client = TestClient(app)

        # 1. Cadastra fonte cli permitida (força terceiro, quarentena e env_refs=[])
        r_cad = client.post(
            "/api/fontes",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={
                "nome": "fake-cli",
                "tipo": "cli",
                "binario": str(FAKE_CLI),
                "args": [],
                "env_refs": ["FAKE_CLI_ENV"],
            },
        )
        assert r_cad.status_code == 201, r_cad.text
        fn_id = r_cad.json()["id"]
        assert r_cad.json()["tipo"] == "cli"
        assert r_cad.json()["binario"] == str(FAKE_CLI)
        assert r_cad.json()["estado"] == "quarentena"
        assert r_cad.json()["env_refs"] == []

        # Concede env_ref explícito via PATCH com token
        r_patch_env = client.patch(
            f"/api/fontes/{fn_id}",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={"env_refs": ["FAKE_CLI_ENV"]},
        )
        assert r_patch_env.status_code == 200

        # 2. Importa manifesto declarativo em quarentena
        r_imp = client.post(
            f"/api/fontes/{fn_id}/importar",
            headers={"X-Operator-Token": "segredo-s5-1"},
        )
        assert r_imp.status_code == 200, r_imp.text
        assert r_imp.json()["importadas"] == 1

        with SessionLocal() as s:
            cmd = s.query(Comando).filter_by(nome_tool="fakecli_item_list").one()
            assert cmd.liberacao == "quarentena"
            assert cmd.efeito == "write"
            assert cmd.efeito_classificado is False
            assert cmd.aprovacao == "humana"
            assert cmd.saida_nao_confiavel is True
            assert cmd.fonte_id == fn_id
            assert cmd.input_schema is not None
            eq = Equipe(nome="EqCliDeclarativa")
            s.add(eq)
            s.flush()
            eq.comandos.append(cmd)
            s.commit()
            cmd_id = cmd.id
            eq_id = eq.id

            # Em quarentena, não entra no registry
            assert tools_da_equipe(s, eq_id) == []

        # 3. Classifica e libera o comando (fonte ainda em quarentena -> não entra!)
        r_cls = client.patch(
            f"/api/comandos/{cmd_id}",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={
                "efeito": "read",
                "efeito_classificado": True,
                "liberacao": "liberado",
                "motivo": "Comando CLI read-only auditado",
                "revisor": "dono",
            },
        )
        assert r_cls.status_code == 200, r_cls.text

        with SessionLocal() as s:
            assert tools_da_equipe(s, eq_id) == []
            cmd_obj = s.get(Comando, cmd_id)
            assert cmd_obj is not None
            bloqueios = preflight_embutidos.verificar_tools_liberadas([cmd_obj])
            assert any(b["codigo"] == "TOOL_NAO_LIBERADA" for b in bloqueios)

        # 4. Libera a fonte: agora a tool entra no registry com esquema tipado!
        r_lib_fn = client.patch(
            f"/api/fontes/{fn_id}",
            headers={"X-Operator-Token": "segredo-s5-1"},
            json={"estado": "liberado"},
        )
        assert r_lib_fn.status_code == 200

        with SessionLocal() as s:
            tools = tools_da_equipe(s, eq_id)
            assert [t.name for t in tools] == ["fakecli_item_list"]
            tool = tools[0]

            # Argumento posicional com '-' inicial e flag proibida são bloqueados antes do processo
            with pytest.raises(ValueError):
                tool.invoke({"repo": "-x"})
            with pytest.raises(ValueError, match="proibida"):
                tool.invoke({"repo": "org/repo", "flags": "--hostname evil.test"})
            with pytest.raises(ValueError, match="proibida"):
                tool.invoke({"repo": "org/repo", "flags": "--token secret"})

            # Execução válida chama fake_cli (não seif!), usa '--', envolve saída e não vaza engine token
            saida = tool.invoke({"repo": "untrusted", "limit": 5})
            assert INICIO_ENVELOPE_NAO_CONFIAVEL in saida
            assert "item" in saida and "list" in saida
            assert "SEIF_ENGINE_TOKEN" not in saida
            assert "OPERATOR_TOKEN" not in saida

            saida_ok = tool.invoke({"repo": "org/repo", "limit": 3})
            saida_ok = json.loads(saida_ok)["resultado"]
            assert INICIO_ENVELOPE_NAO_CONFIAVEL in saida_ok
            corpo_json = saida_ok.split(INICIO_ENVELOPE_NAO_CONFIAVEL, 1)[1].rsplit(
                "<<<FIM_DADO_NAO_CONFIAVEL>>>", 1
            )[0].strip()
            dados = json.loads(corpo_json)
            assert dados["bin"] == "fake_cli"
            assert dados["args"] == ["item", "list", "--json", "--limit", "3", "--", "org/repo"]
            assert dados["fake_env"] == "valor-autorizado"
            assert "SEIF_ENGINE_TOKEN" not in dados["env_keys"]
            assert "OPERATOR_TOKEN" not in dados["env_keys"]

        # 5. Deriva no manifesto devolve a tool para quarentena na reimportação
        manifesto["comandos"][0]["descricao"] = "Descrição alterada fora do contrato"
        (pasta_cli / "fonte.yaml").write_text(
            yaml.safe_dump(manifesto, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        r_reimp = client.post(
            f"/api/fontes/{fn_id}/importar",
            headers={"X-Operator-Token": "segredo-s5-1"},
        )
        assert r_reimp.status_code == 200
        assert r_reimp.json()["em_deriva"] == ["fakecli_item_list"]
        with SessionLocal() as s:
            assert tools_da_equipe(s, eq_id) == []
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        get_settings.cache_clear()
