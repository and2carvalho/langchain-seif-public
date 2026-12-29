"""S11: segunda instância do framework, de ponta a ponta, sem alterar o núcleo.

Tema sintético (um acervo de biblioteca), diferente do exemplo do ``projeto novo``, com os
adaptadores SEIF desligados (``pasta``, ``arquivo``, ``memoria``): cadastrar a fonte, importar
em quarentena, classificar, liberar, montar a equipe, preflight, conversar com cada consumer,
construir o release e carregá-lo sem o ``seif`` no PATH. Sem rede e sem LLM.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from helpers_agente import FakeChat, chamada, fim
from helpers_aprovacao import novo_aprovador
from helpers_publicacao import hashes_sensiveis, tem_nome_sensivel

from langchain_seif.api import get_model_factory
from langchain_seif.database import criar_sessao_local, get_db
from langchain_seif.main import app

RAIZ_REPO = Path(__file__).resolve().parents[1]
FAKE_CLI = RAIZ_REPO / "tests" / "fakes" / "fake_cli"
OPERADOR, CONSUMIDOR = "op-acervo", "co-acervo"
TEMA = ("acervo", "biblioteca", "emprestimo")
# Nomes de vertical genéricos; os nomes reais dos projetos do dono são conferidos por hash
# (tests/fixtures/nomes-sensiveis.sha256), sem aparecer em claro.
NOMES_DE_VERTICAL = ("cliente-exemplo", "vertical-exemplo")


@pytest.fixture
def ambiente(projeto_isolado, tmp_path, monkeypatch):
    """PATH só com o binário da fonte (sem o ``seif``) e os tokens dos dois papéis."""
    from langchain_seif.config import get_settings

    binarios = tmp_path / "bin"
    binarios.mkdir()
    shutil.copy(FAKE_CLI, binarios / "acervo-cli")
    (binarios / "acervo-cli").chmod(0o755)
    monkeypatch.setenv("PATH", f"{binarios}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    monkeypatch.setenv("FONTES_DIR", str(projeto_isolado / "fontes"))
    monkeypatch.setenv("FONTES_COMANDOS_PERMITIDOS",
                       json.dumps([{"tipo": "cli", "binario": "acervo-cli", "args": []}]))
    get_settings.cache_clear()
    assert shutil.which("seif") is None
    yield projeto_isolado
    get_settings.cache_clear()


def manifesto_da_fonte(raiz: Path) -> None:
    pasta = raiz / "fontes" / "acervo-cli"
    pasta.mkdir(parents=True, exist_ok=True)
    esquema = {"type": "object", "properties": {"titulo": {"type": "string", "description": "Título"}},
               "required": ["titulo"], "additionalProperties": False}
    (pasta / "fonte.yaml").write_text(yaml.safe_dump({
        "nome": "acervo-cli", "tipo": "cli", "binario": "acervo-cli",
        "comandos": [
            {"nome": "livro buscar", "nome_tool": "acervo_livro_buscar", "cli_verbo": "livro buscar",
             "descricao": "Busca um livro no acervo", "flags": "--json", "aceita_fim_opcoes": True,
             "args_schema": esquema, "efeito": "read", "aprovacao": "nenhuma"},
            {"nome": "emprestimo registrar", "nome_tool": "acervo_emprestimo_registrar",
             "cli_verbo": "emprestimo registrar", "descricao": "Registra um empréstimo", "flags": "--json",
             "aceita_fim_opcoes": True, "args_schema": esquema, "efeito": "write", "aprovacao": "humana"},
        ],
    }, sort_keys=False, allow_unicode=True), encoding="utf-8")


def contexto_da_equipe(raiz: Path) -> None:
    for consumer, objetivo, texto in (
        ("catalogo", "consultar", "# Regras do catálogo\n\nResponda só com o que a busca trouxer.\n"),
        ("circulacao", "emprestar", "# Regras de empréstimo\n\nTodo empréstimo precisa de aprovação.\n"),
    ):
        pasta = raiz / "context" / consumer / objetivo
        pasta.mkdir(parents=True)
        (pasta / "regras.md").write_text(texto, encoding="utf-8")
    testes = raiz / "context" / "tests"
    testes.mkdir()
    (testes / "catalogo.yaml").write_text(yaml.safe_dump({
        "consumer": "catalogo", "objetivo": "consultar", "obrigatorio": True,
        "deve_incluir": ["regras.md#regras-do-catalogo"],
        "nao_deve_incluir": ["context/circulacao/emprestar/regras.md"],
    }, allow_unicode=True), encoding="utf-8")


def test_segunda_instancia_de_ponta_a_ponta(ambiente, tmp_path):
    raiz = ambiente
    manifesto_da_fonte(raiz)
    contexto_da_equipe(raiz)
    roteiros = {
        "atendente-catalogo": [chamada("acervo_livro_buscar", "b1", titulo="Dom Casmurro"), fim("Temos 2 exemplares.")],
        "atendente-circulacao": [chamada("acervo_emprestimo_registrar", "e1", titulo="Dom Casmurro"), fim("Empréstimo registrado.")],
    }
    iteradores: dict[str, object] = {}

    def fabrica(agente):
        iteradores.setdefault(agente.nome, iter(roteiros[agente.nome]))
        return FakeChat(messages=iteradores[agente.nome])

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    app.dependency_overrides[get_db] = sessao_do_projeto
    app.dependency_overrides[get_model_factory] = lambda: fabrica
    op = {"X-Operator-Token": OPERADOR}
    co = {"X-Consumer-Token": CONSUMIDOR}
    try:
        api = TestClient(app)
        # 1. cadastrar a fonte e importar em quarentena
        fonte = api.post("/api/fontes", headers=op, json={"nome": "acervo-cli", "tipo": "cli",
                                                           "binario": "acervo-cli", "args": []})
        assert fonte.status_code == 201, fonte.text
        fonte_id = fonte.json()["id"]
        assert api.post(f"/api/fontes/{fonte_id}/importar", headers=op).json()["importadas"] == 2
        comandos = {c["nome_tool"]: c for c in api.get("/api/comandos?limit=200").json()["itens"]
                    if c["nome_tool"] and c["nome_tool"].startswith("acervo_")}
        assert {c["liberacao"] for c in comandos.values()} == {"quarentena"}
        # 2. classificar e liberar (com o token de operador)
        for nome, efeito in (("acervo_livro_buscar", "read"), ("acervo_emprestimo_registrar", "write")):
            r = api.patch(f"/api/comandos/{comandos[nome]['id']}", headers=op, json={
                "efeito": efeito, "efeito_classificado": True, "liberacao": "liberado",
                "aprovacao": "humana" if efeito == "write" else "nenhuma",
                "motivo": "revisado no roteiro", "revisor": "teste"})
            assert r.status_code == 200, r.text
        assert api.patch(f"/api/fontes/{fonte_id}", headers=op, json={"estado": "liberado"}).status_code == 200
        # 3. montar a equipe com os adaptadores SEIF desligados
        equipe = api.post("/api/equipes", headers=op, json={"nome": "acervo", "adaptadores": {
            "contexto": "pasta", "auditoria": "arquivo", "transporte": "memoria"}}).json()
        agentes = {}
        for consumer, objetivo, tool in (("catalogo", "consultar", "acervo_livro_buscar"),
                                         ("circulacao", "emprestar", "acervo_emprestimo_registrar")):
            api.put(f"/api/equipes/{equipe['id']}/comandos/{comandos[tool]['id']}", headers=op)
            agente = api.post("/api/agentes", headers=op, json={
                "equipe_id": equipe["id"], "nome": f"atendente-{consumer}", "modelo": "falso",
                "consumer_id": consumer}).json()
            obj = api.post(f"/api/agentes/{agente['id']}/objetivos", headers=op, json={"nome": objetivo}).json()
            api.post(f"/api/objetivos/{obj['id']}/comandos", headers=op, json={"comando_id": comandos[tool]["id"]})
            agentes[consumer] = agente
        # 4. preflight de cada agente
        for agente in agentes.values():
            resultado = api.post(f"/api/agentes/{agente['id']}/preflight").json()
            assert resultado["status"] == "READY", resultado
        # 5. conversar com cada consumer
        for consumer, objetivo in (("catalogo", "consultar"), ("circulacao", "emprestar")):
            chat = api.post("/api/chats", headers=co, json={"equipe_id": equipe["id"], "objetivo": objetivo})
            assert chat.status_code == 201, chat.text
            eventos = api.post(f"/api/chats/{chat.json()['id']}/mensagens", headers=co,
                               json={"texto": f"@{consumer} quero Dom Casmurro"}).json()["eventos"]
            if consumer == "circulacao":
                assert eventos[-1]["tipo"] == "aguardando"  # write pede aprovação
                aprovacao = eventos[-1]["dados"]["acoes"][0]["aprovacao_id"]
                decidida = api.post(f"/api/aprovacoes/{aprovacao}/decidir", json={"decisao": "aprovar"},
                                    headers={"X-Approver-Token": novo_aprovador(ambiente)})
                assert decidida.status_code == 200, decidida.text
                eventos += api.post(f"/api/chats/{chat.json()['id']}/retomar", headers=co,
                                    json={}).json()["eventos"]
            assert eventos[-1]["tipo"] == "fim"
            respostas = [e["dados"]["texto"] for e in eventos if e["tipo"] == "mensagem" and e["dados"]["de"] == consumer]
            assert respostas[-1] in {"Temos 2 exemplares.", "Empréstimo registrado."}
        # 6. construir o release (via CLI) e carregá-lo pelo cliente, com o pin
        from typer.testing import CliRunner

        from langchain_seif.cli import app as cli

        construido = CliRunner().invoke(cli, ["release", "construir", "--equipe", str(equipe["id"])])
        assert construido.exit_code == 0, construido.output
        dados, _ = json.JSONDecoder().raw_decode(construido.output[construido.output.index("{"):])
        assert dados["tools"] == 2
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_model_factory, None)

    entregue = tmp_path / "entregue"
    shutil.copytree(dados["pasta"], entregue)
    from langchain_seif.runtime import carregar

    release = carregar(entregue, digest_esperado=dados["digest"])
    agente = release.grafo("atendente-catalogo", "consultar", model_factory=lambda _a: FakeChat(messages=iter([
        chamada("acervo_livro_buscar", "r1", titulo="Iracema"), fim("ok")])))
    final = agente.invoke({"messages": [], "inputs": {"input": "tem Iracema?"}}, {"configurable": {"thread_id": "r"}})
    saida = next(m for m in final["messages"] if getattr(m, "name", "") == "acervo_livro_buscar")
    resultado = json.loads(json.loads(saida.content)["resultado"].split(">>>\n", 1)[-1].rsplit("\n<<<", 1)[0])
    assert resultado["bin"] == "fake_cli" and resultado["args"][:2] == ["livro", "buscar"]  # a fonte, sem o seif
    testado = CliRunner().invoke(cli, ["contexto", "testar", "--projeto", str(raiz)])
    assert testado.exit_code == 0, testado.output


def test_arquivo_de_seguranca_alterado_por_fora_fica_pendente(ambiente):
    from langchain_seif.aceites import arquivos_pendentes

    raiz = ambiente
    with criar_sessao_local()() as sessao:
        assert arquivos_pendentes(raiz, sessao) == []
        (raiz / "liberacoes.yaml").write_text((raiz / "liberacoes.yaml").read_text() + "\n# editado por fora\n")
        assert [p["arquivo"] for p in arquivos_pendentes(raiz, sessao)] == ["liberacoes.yaml"]


def test_nucleo_nao_menciona_o_tema_nem_verticais():
    nucleo = RAIZ_REPO / "src" / "langchain_seif"
    hashes = hashes_sensiveis()
    suspeitos = []
    for arquivo in nucleo.rglob("*.py"):
        relativo = arquivo.relative_to(nucleo).as_posix()
        if relativo.startswith(("adaptadores/", "tools/")) or arquivo.name.startswith("seif_"):
            continue
        texto = arquivo.read_text(encoding="utf-8").lower()
        for nome in {*TEMA, *NOMES_DE_VERTICAL}:
            if re.search(rf"\b{re.escape(nome)}\b", texto):
                suspeitos.append(f"{relativo}: {nome}")
        if tem_nome_sensivel(texto, hashes):
            suspeitos.append(f"{relativo}: nome sensível")
    assert suspeitos == []
