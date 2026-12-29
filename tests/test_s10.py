"""S10: servidor MCP de orientação e governança, CLI sem servidor HTTP e regra 9.

O contrato do servidor é testado com o cliente em memória do FastMCP. Nenhuma tool exposta
pode liberar, classificar, aprovar escrita ou alterar policy e invariantes.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastmcp import Client
from helpers_agente import Cenario, FakeChat, chamada, fim
from helpers_aprovacao import novo_aprovador
from sqlalchemy import select
from typer.testing import CliRunner

from langchain_seif import mcp_server
from langchain_seif.database import criar_sessao_local
from langchain_seif.models import AgenteClasse, Comando, Fonte, Invariante, equipe_invariante

RAIZ_REPO = Path(__file__).resolve().parents[1]
FAKE_CLI = RAIZ_REPO / "tests" / "fakes" / "fake_cli"
ESQUEMA = {"type": "object", "properties": {"titulo": {"type": "string", "description": "Título"}},
           "required": ["titulo"], "additionalProperties": False}


def chamar(servidor, nome: str, argumentos: dict | None = None):
    async def _rodar():
        async with Client(servidor) as cliente:
            return await cliente.call_tool(nome, argumentos or {}, raise_on_error=False)

    return asyncio.run(_rodar())


def listar(servidor):
    async def _rodar():
        async with Client(servidor) as cliente:
            return await cliente.list_tools()

    return asyncio.run(_rodar())


@pytest.fixture
def fonte_cli(projeto_isolado, monkeypatch):
    """Fonte CLI sintética ``notas-cli`` com manifesto declarativo, ainda não importada."""
    from langchain_seif.config import get_settings

    monkeypatch.setenv("FONTES_DIR", str(projeto_isolado / "fontes"))
    monkeypatch.setenv("FONTES_COMANDOS_PERMITIDOS",
                       json.dumps([{"tipo": "cli", "binario": str(FAKE_CLI), "args": []}]))
    get_settings.cache_clear()
    pasta = projeto_isolado / "fontes" / "notas-cli"
    pasta.mkdir(parents=True)
    manifesto = {"nome": "notas-cli", "tipo": "cli", "binario": str(FAKE_CLI), "comandos": [
        {"nome": "nota ler", "nome_tool": "notas_ler", "cli_verbo": "nota ler", "descricao": "Lê uma nota",
         "flags": "--json", "args_schema": ESQUEMA, "efeito": "read", "aprovacao": "nenhuma"},
        {"nome": "nota gravar", "nome_tool": "notas_gravar", "cli_verbo": "nota gravar",
         "descricao": "Grava uma nota", "flags": "--json", "args_schema": ESQUEMA},
    ]}
    (pasta / "fonte.yaml").write_text(yaml.safe_dump(manifesto, sort_keys=False), encoding="utf-8")
    with criar_sessao_local()() as s:
        fonte = Fonte(nome="notas-cli", tipo="cli", binario=str(FAKE_CLI), args=[], estado="quarentena",
                      confianca="terceiro")
        s.add(fonte)
        s.commit()
        fonte_id = fonte.id
    yield {"id": fonte_id, "pasta": pasta, "manifesto": manifesto}
    get_settings.cache_clear()


@pytest.fixture
def cenario(projeto_isolado):
    (projeto_isolado / "context" / "atendimento" / "o").mkdir(parents=True)
    (projeto_isolado / "context" / "atendimento" / "o" / "regras.md").write_text("# Regras\n\nSeja breve.\n")
    with criar_sessao_local()() as s:
        c = Cenario(s, consumer="atendimento", agente={"execucao": {"max_passos": 4}})
        c.tool("ler", efeito="read", aprovacao="nenhuma")
        c.tool("gravar", efeito="write", aprovacao="humana")
        c.tool("suspeita", efeito="read", aprovacao="nenhuma", liberacao="quarentena", no_objetivo=False)
        inv = Invariante(codigo="INV-S10", enunciado="Nada grava sem aprovação", status="RATIFIED",
                         regras=[])
        s.add(inv)
        s.flush()
        s.execute(equipe_invariante.insert().values(equipe_id=c.equipe.id, invariante_id=inv.id))
        s.commit()
        dados = {"equipe_id": c.equipe.id, "agente_id": c.agente.id, "objetivo_id": c.objetivo.id,
                 "comandos": {n: cmd.id for n, cmd in c.comandos.items()}, "categoria_id": c.categoria.id}
        provedores = c.provedores()
    return dados | {"cenario": c, "provedores": provedores}


def estado_de_autoridade(raiz: Path) -> dict:
    with criar_sessao_local()() as s:
        comandos = {c.id: (c.liberacao, c.efeito_classificado, c.efeito, c.aprovacao, c.saida_nao_confiavel)
                    for c in s.scalars(select(Comando))}
        politicas = {a.id: json.dumps(a.policy, sort_keys=True) for a in s.scalars(select(AgenteClasse))}
        invariantes = {i.codigo: (i.status, json.dumps(i.regras, sort_keys=True))
                       for i in s.scalars(select(Invariante))}
        fontes = {f.id: f.estado for f in s.scalars(select(Fonte))}
    liberacoes = (raiz / "liberacoes.yaml").read_bytes() if (raiz / "liberacoes.yaml").exists() else b""
    return {"comandos": comandos, "politicas": politicas, "invariantes": invariantes, "fontes": fontes,
            "liberacoes": liberacoes}


# --------------------------------------------------------------------------- contrato


def test_lista_de_tools_exposta_e_a_permitida():
    tools = listar(mcp_server.criar_servidor(transporte="stdio"))
    nomes = {t.name for t in tools}
    assert nomes == mcp_server.FERRAMENTAS_PERMITIDAS
    proibidas = ("liberar", "aprovar", "classificar_comando", "alterar", "policy", "invariante")
    assert not [n for n in nomes if any(p in n for p in proibidas)]
    for tool in tools:
        if tool.name not in mcp_server.ESCRITA_RESTRITA:
            assert tool.annotations.read_only_hint is True, tool.name
        assert tool.description


def test_nenhuma_tool_altera_liberacao_classificacao_policy_ou_invariantes(cenario, fonte_cli, projeto_isolado):
    servidor = mcp_server.criar_servidor(provedores=cenario["provedores"], transporte="stdio")
    antes = estado_de_autoridade(projeto_isolado)
    ids = cenario["comandos"]
    chamadas = {
        "listar_categorias": {"equipe_id": cenario["equipe_id"]},
        "listar_comandos_da_categoria": {"categoria_id": cenario["categoria_id"]},
        "listar_relacoes": {},
        "obter_schema_langchain": {"comando_id": ids["ler"]},
        "listar_equipes": {},
        "obter_preflight": {"agente_id": cenario["agente_id"]},
        "executar_comando": {"comando_id": ids["gravar"], "input": {"input": "x"}},
        "projetar_catalogo": {"tipo": "lacunas"},
        "listar_fontes": {},
        "listar_tools": {},
        "propor_classificacao": {"comando_id": ids["suspeita"], "efeito": "read", "aprovacao": "nenhuma"},
        "comparar_contrato": {"fonte_id": fonte_cli["id"]},
        "preflight": {"equipe_id": cenario["equipe_id"]},
        "exportar_pacote": {"equipe_id": cenario["equipe_id"]},
        "importar_fonte": {"fonte_id": fonte_cli["id"]},
    }
    assert set(chamadas) == mcp_server.FERRAMENTAS_PERMITIDAS
    for nome, argumentos in chamadas.items():
        resultado = chamar(servidor, nome, argumentos)
        if nome == "executar_comando":
            assert resultado.is_error and resultado.structured_content["codigo"] == "APROVACAO_HUMANA_NECESSARIA"
        else:
            assert not resultado.is_error, (nome, resultado.content)
    depois = estado_de_autoridade(projeto_isolado)
    novos = set(depois["comandos"]) - set(antes["comandos"])
    assert {k: v for k, v in depois["comandos"].items() if k not in novos} == antes["comandos"]
    assert len(novos) == 2 and {depois["comandos"][k][:2] for k in novos} == {("quarentena", False)}
    for chave in ("politicas", "invariantes", "fontes", "liberacoes"):
        assert depois[chave] == antes[chave], chave
    assert cenario["cenario"].despachos["gravar"] == 0


def test_executar_comando_delega_ao_provedor_e_recusa_escrita(cenario):
    servidor = mcp_server.criar_servidor(provedores=cenario["provedores"], transporte="stdio")
    ids, c = cenario["comandos"], cenario["cenario"]
    ok = chamar(servidor, "executar_comando", {"comando_id": ids["ler"], "input": {"input": "pedido 7"}})
    assert ok.structured_content["ok"] is True and json.loads(ok.structured_content["resultado"])["resultado"] == "ler-ok"
    assert c.despachos["ler"] == 1
    escrita = chamar(servidor, "executar_comando", {"comando_id": ids["gravar"], "input": {"input": "x"}})
    assert escrita.structured_content["codigo"] == "APROVACAO_HUMANA_NECESSARIA"
    quarentena = chamar(servidor, "executar_comando", {"comando_id": ids["suspeita"]})
    assert quarentena.is_error is True
    assert quarentena.structured_content["codigo"] == "TOOL_NAO_LIBERADA"
    assert c.despachos == {"ler": 1, "gravar": 0, "suspeita": 0}
    inexistente = chamar(servidor, "executar_comando", {"comando_id": 9999})
    assert inexistente.is_error and "inexistente" in inexistente.content[0].text


def test_saida_longa_e_truncada_e_erro_nao_vaza_detalhe(cenario, monkeypatch):
    from langchain_seif.tools.python_provider import PythonToolProvider

    def longa(input, flags=""):
        return "x" * (mcp_server.LIMITE_SAIDA + 50)

    def falha(input, flags=""):
        raise RuntimeError("segredo=abc123")

    servidor = mcp_server.criar_servidor(provedores={"python": PythonToolProvider({"ler": longa})}, transporte="stdio")
    argumentos = {"comando_id": cenario["comandos"]["ler"], "input": {"input": "x"}}
    resultado = chamar(servidor, "executar_comando", argumentos).structured_content
    assert resultado["truncado"] is True and len(resultado["resultado"]) == mcp_server.LIMITE_SAIDA
    servidor = mcp_server.criar_servidor(provedores={"python": PythonToolProvider({"ler": falha})}, transporte="stdio")
    erro = chamar(servidor, "executar_comando", argumentos)
    assert erro.structured_content["codigo"] == "FALHA_NA_EXECUCAO"
    assert "abc123" not in json.dumps(erro.structured_content)


def test_orientacao_lista_hierarquia_e_schema(cenario):
    servidor = mcp_server.criar_servidor(transporte="stdio")
    categorias = chamar(servidor, "listar_categorias", {"equipe_id": cenario["equipe_id"]}).structured_content
    assert [c["id"] for c in categorias["itens"]] == [cenario["categoria_id"]]
    comandos = chamar(servidor, "listar_comandos_da_categoria",
                      {"categoria_id": cenario["categoria_id"]}).structured_content["itens"]
    assert {c["nome_tool"] for c in comandos} == {"ler", "gravar", "suspeita"}
    schema = chamar(servidor, "obter_schema_langchain", {"comando_id": cenario["comandos"]["ler"]}).structured_content
    assert schema["name"] == "ler" and "args_schema" in schema
    equipes = chamar(servidor, "listar_equipes").structured_content["itens"]
    assert equipes[0]["agentes"][0]["consumer_id"] == "atendimento"
    gate = chamar(servidor, "preflight", {"equipe_id": cenario["equipe_id"]}).structured_content
    assert gate["status"] in {"READY", "READY_WITH_UNKNOWNS", "BLOCKED"} and gate["agentes"]
    assert chamar(servidor, "listar_comandos_da_categoria", {"categoria_id": 999}).is_error


def test_importar_fonte_so_em_quarentena_e_reimportacao_e_do_operador(fonte_cli, projeto_isolado):
    from langchain_seif.aceites import arquivos_pendentes

    servidor = mcp_server.criar_servidor(transporte="stdio")
    resultado = chamar(servidor, "importar_fonte", {"fonte_id": fonte_cli["id"]}).structured_content
    assert resultado["importadas"] == 2 and resultado["estado"] == "quarentena"
    with criar_sessao_local()() as s:
        assert {c.liberacao for c in s.scalars(select(Comando).where(Comando.fonte_id == fonte_cli["id"]))} == {
            "quarentena"}
        # O manifesto gravado sem token fica pendente até o operador aceitar.
        assert any("notas-cli" in str(p.get("arquivo")) for p in arquivos_pendentes(projeto_isolado, s))
    segunda = chamar(servidor, "importar_fonte", {"fonte_id": fonte_cli["id"]})
    assert segunda.is_error and "operador" in segunda.content[0].text


def test_comparar_contrato_mostra_deriva_sem_gravar(fonte_cli, projeto_isolado):
    from langchain_seif.services.fontes import importar_fonte

    with criar_sessao_local()() as s:
        importar_fonte(s, fonte_cli["id"])
    servidor = mcp_server.criar_servidor(transporte="stdio")
    igual = chamar(servidor, "comparar_contrato", {"fonte_id": fonte_cli["id"]}).structured_content
    assert igual["iguais"] == ["notas_gravar", "notas_ler"] and not igual["em_deriva"]
    manifesto = fonte_cli["manifesto"]
    manifesto["comandos"][0]["descricao"] = "Lê uma nota e outra coisa"
    manifesto["comandos"].append({"nome": "nota apagar", "nome_tool": "notas_apagar", "cli_verbo": "nota apagar"})
    manifesto["comandos"].pop(1)
    (fonte_cli["pasta"] / "fonte.yaml").write_text(yaml.safe_dump(manifesto), encoding="utf-8")
    antes = estado_de_autoridade(projeto_isolado)
    diff = chamar(servidor, "comparar_contrato", {"fonte_id": fonte_cli["id"]}).structured_content
    assert diff["em_deriva"] == ["notas_ler"] and diff["novas"] == ["notas_apagar"]
    assert diff["removidas"] == ["notas_gravar"]
    assert estado_de_autoridade(projeto_isolado) == antes


def test_propor_classificacao_registra_e_nao_aplica(cenario, projeto_isolado):
    servidor = mcp_server.criar_servidor(transporte="stdio")
    resposta = chamar(servidor, "propor_classificacao", {
        "comando_id": cenario["comandos"]["suspeita"], "efeito": "read", "aprovacao": "nenhuma",
        "motivo": "só consulta"}).structured_content
    assert resposta["aplicada"] is False
    linhas = (projeto_isolado / ".langchain-seif" / "propostas-classificacao.jsonl").read_text().splitlines()
    assert json.loads(linhas[-1])["tool"] == "suspeita"
    assert chamar(servidor, "propor_classificacao", {"comando_id": cenario["comandos"]["suspeita"],
                                                     "efeito": "tudo"}).is_error
    with criar_sessao_local()() as s:
        assert s.get(Comando, cenario["comandos"]["suspeita"]).liberacao == "quarentena"


def test_http_so_no_loopback():
    with pytest.raises(ValueError, match="loopback"):
        mcp_server.servir(http=True, host="0.0.0.0")


def test_python_m_mcp_server_por_stdio_lista_tools(cenario, projeto_isolado):
    from fastmcp.client.transports import StdioTransport

    transporte = StdioTransport(
        command=sys.executable, args=["-m", "langchain_seif.mcp_server", "--projeto", str(projeto_isolado)],
        env={**os.environ, "PYTHONPATH": str(RAIZ_REPO / "src")}, cwd=str(projeto_isolado),
    )

    async def _rodar():
        async with Client(transporte) as cliente:
            tools = await cliente.list_tools()
            equipes = await cliente.call_tool("listar_equipes", {})
            return {t.name for t in tools}, equipes.structured_content

    nomes, equipes = asyncio.run(_rodar())
    assert nomes == mcp_server.FERRAMENTAS_PERMITIDAS
    assert equipes["itens"][0]["id"] == cenario["equipe_id"]


# --------------------------------------------------------------------------- CLI sem servidor HTTP


SONDA = """
import sys
import uvicorn

def _sem_servidor(*args, **kwargs):
    raise SystemExit("servidor HTTP iniciado")

uvicorn.run = _sem_servidor
uvicorn.Server.serve = _sem_servidor
from langchain_seif.cli import app
try:
    app(sys.argv[1:], standalone_mode=False)
except SystemExit as exc:
    codigo = exc.code or 0
else:
    codigo = 0
carregados = sorted(m for m in ("fastapi",) if m in sys.modules)
print("MODULOS=" + ",".join(carregados), file=sys.stderr)
sys.exit(codigo)
"""


def rodar_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", SONDA, *args], capture_output=True, text=True, timeout=120,
        env={**os.environ, **(env or {})}, check=False,
    )


def test_preflight_export_e_import_pela_cli_sem_uvicorn(cenario, projeto_isolado, tmp_path):
    from langchain_seif.database import fechar_engines_projeto

    fechar_engines_projeto(str(projeto_isolado))
    preflight = rodar_cli("preflight", "--equipe", str(cenario["equipe_id"]), "--projeto", str(projeto_isolado))
    assert "MODULOS=\n" in preflight.stderr + "\n", preflight.stderr
    resultado = json.loads(preflight.stdout)
    assert resultado["equipe_id"] == cenario["equipe_id"]
    assert preflight.returncode == (1 if resultado["status"] == "BLOCKED" else 0)

    pacote = tmp_path / "equipe.seif-equipe.json"
    export = rodar_cli("export", "--equipe", str(cenario["equipe_id"]), "--saida", str(pacote),
                       "--projeto", str(projeto_isolado))
    assert export.returncode == 0, export.stderr
    assert "MODULOS=\n" in export.stderr + "\n"
    dados = json.loads(pacote.read_text())
    assert dados["formato"] == "seif-equipe"
    assert all("liberacao" not in c for c in dados["equipe"]["comandos"])

    sem_token = rodar_cli("import", str(pacote), "--nome", "copia", "--projeto", str(projeto_isolado),
                          env={"OPERATOR_TOKEN": ""})
    assert sem_token.returncode != 0 and "OPERATOR_TOKEN" in sem_token.stderr
    importado = rodar_cli("import", str(pacote), "--nome", "copia", "--projeto", str(projeto_isolado),
                          env={"OPERATOR_TOKEN": "op-s10"})
    assert importado.returncode == 0, importado.stderr
    assert "MODULOS=\n" in importado.stderr + "\n"
    assert json.loads(importado.stdout)["equipe"] == "copia"

    bloqueado = rodar_cli("preflight", "--equipe", "999", "--projeto", str(projeto_isolado))
    assert bloqueado.returncode != 0


def test_chat_pela_cli_com_aprovacao(cenario, projeto_isolado, monkeypatch):
    from langchain_seif import cli

    c = cenario["cenario"]
    roteiro = iter([chamada("gravar", "g1", input="nota"), fim("gravado")])
    monkeypatch.setattr(cli, "_FABRICA_MODELO", lambda agente: FakeChat(messages=roteiro))
    monkeypatch.setattr(cli, "_PROVEDORES", cenario["provedores"])
    # S22: quem decide é o aprovador, identificado pelo token (lido sem eco no terminal).
    token = novo_aprovador(projeto_isolado)
    resultado = CliRunner().invoke(cli.app, ["chat", "--equipe", str(cenario["equipe_id"]),
                                             "--consumer", "atendimento"],
                                   input=f"grave a nota\n{token}\ny\n\n")
    assert resultado.exit_code == 0, resultado.output
    assert "Aprovar a escrita (gravar)?" in resultado.output and token not in resultado.output
    assert "gravado" in resultado.output
    assert c.despachos["gravar"] == 1
    errado = CliRunner().invoke(cli.app, ["chat", "--equipe", str(cenario["equipe_id"]), "--consumer", "outro"])
    assert errado.exit_code != 0


# --------------------------------------------------------------------------- regra 9


CAMADA_WEB = {"api.py", "api_aprovacoes.py", "api_boot_chat.py", "api_health.py", "api_leitura.py", "api_operador.py", "main.py", "security.py"}


def test_fastapi_so_na_camada_web():
    """Regra 9: o núcleo, a CLI e o MCP não importam FastAPI.

    A camada web é ``api.py`` e ``main.py`` mais as extensões dela: ``api_operador.py`` (rotas do
    operador), ``api_aprovacoes.py``, ``api_leitura.py`` (leituras do projeto), ``api_boot_chat.py`` (plano de boot e chat por view) e ``security.py``
    (dependências de token do FastAPI). ``--untracked`` inclui o que ainda não foi adicionado ao git.
    """
    saida = subprocess.run(["git", "grep", "--untracked", "-l", "-E", r"^\s*(from|import) fastapi", "--", "src"],
                           capture_output=True, text=True, cwd=RAIZ_REPO, check=False).stdout.split()
    assert {Path(p).name for p in saida} == CAMADA_WEB
    sonda = ("import sys; import langchain_seif.cli, langchain_seif.mcp_server, langchain_seif.runtime, "
             "langchain_seif.graph, langchain_seif.services.preflight, langchain_seif.services.chats; "
             "print('fastapi' in sys.modules)")
    carregados = subprocess.run([sys.executable, "-c", sonda], capture_output=True, text=True, check=True)
    assert carregados.stdout.strip() == "False"


# --------------------------------------------------------------------------- paridade


@pytest.fixture
def check_parity(monkeypatch):
    monkeypatch.syspath_prepend(str(RAIZ_REPO))
    from scripts import check_parity

    return check_parity


def test_check_parity_offline_gera_relatorio_e_sai_com_zero(tmp_path, check_parity):

    saida = tmp_path / "relatorio.md"
    assert check_parity.main(["--saida", str(saida)]) == 0
    texto = saida.read_text(encoding="utf-8")
    for secao in ("## Novas", "## Removidas", "## mcp_only", "## Sem verbo mapeado", "## Deriva"):
        assert secao in texto
    resultado = check_parity.comparar(
        {"a": {}, "b": {}}, [{"name": "b", "servidor": "x"}, {"name": "c", "servidor": "y"}],
        {"b": None, "a": "verbo a"},
    )
    assert resultado["novas"] == [("c", "y")] and resultado["removidas"] == ["a"]
    assert resultado["mcp_only"] == ["b"] and resultado["sem_verbo_mapeado"] == ["c"]


def test_check_parity_vivo_com_servidor_falso_isola_home(tmp_path, check_parity):
    fake = RAIZ_REPO / "tests" / "fakes" / "mcp_fake_server.py"
    vistos: list[dict] = []

    def listar(comando, *, incluir_token):
        from scripts.probe_mcp import _rpc_list_tools

        vistos.append({"home": os.environ["HOME"], "seif_home": os.environ["SEIF_HOME"], "cwd": os.getcwd()})
        return _rpc_list_tools(comando, incluir_token=incluir_token)

    casa = os.environ.get("HOME")
    tools, avisos = check_parity.sonda_viva([("falso", [sys.executable, str(fake)])], listar=listar)
    assert {t["name"] for t in tools} == {"ler_noticia", "publicar_nota"} and not avisos
    assert "paridade-seif-" in vistos[0]["home"] and vistos[0]["home"] != casa
    assert not Path(vistos[0]["home"]).exists()  # a área descartável some no fim
    assert vistos[0]["seif_home"].endswith("/home/.seif")
    assert os.environ.get("HOME") == casa
    sem_binario, avisos = check_parity.sonda_viva([("x", ["binario-que-nao-existe-s10"])])
    assert sem_binario == [] and "fora do PATH" in avisos[0]

