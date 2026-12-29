"""S8b: adaptadores SEIF (journal, room, memória, daemon), offline com o seif falso e,
marcados ``seif``, com o binário real em workspace descartável e HOME isolado."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers_agente import Cenario, FakeChat, aprovar, cfg, fim
from langchain_core.messages import HumanMessage

from langchain_seif.auditoria import AuditoriaArquivo, AuditoriaSeifJournal, criar_auditoria
from langchain_seif.cadeia import ChainGuard
from langchain_seif.capacidades import CAPACIDADES_PADRAO
from langchain_seif.database import criar_sessao_local, get_db
from langchain_seif.graph import construir_agente
from langchain_seif.ligacoes import CAPACIDADES, ligar_capacidade
from langchain_seif.models import Categoria, Comando, equipe_comando
from langchain_seif.seif_cli import SeifIndisponivel, executar_seif
from langchain_seif.services.chats import TransporteEmOutroProcesso, criar_chat
from langchain_seif.services.daemon import PedidoInvalido, pedir_mudanca_daemon
from langchain_seif.services.perfis import associar_perfil_objetivo, criar_perfil_papel
from langchain_seif.services.preflight import preflight
from langchain_seif.transporte_seif_room import MensagemSala, TransporteSeifRoom, atender_uma_vez


@pytest.fixture
def ws_seif(tmp_path: Path, fake_seif: Path, monkeypatch) -> Path:
    """Workspace descartável apontado por SEIF_WORKSPACE, com o seif falso no PATH."""
    from langchain_seif.config import get_settings

    pasta = tmp_path / "ws-seif"
    pasta.mkdir()
    monkeypatch.setenv("SEIF_WORKSPACE", str(pasta))
    get_settings.cache_clear()
    return pasta


def journal(ws: Path) -> list[dict]:
    arquivo = ws / ".seif" / "audit" / "orchestrator-journal.jsonl"
    return [json.loads(linha) for linha in arquivo.read_text().splitlines()] if arquivo.is_file() else []


# --------------------------------------------------------------------------- seif-journal


def test_seif_journal_grava_linha_saneada_com_evidencias(ws_seif, projeto_isolado):
    auditoria = criar_auditoria({"auditoria": "seif-journal"}, projeto_isolado)
    assert isinstance(auditoria, AuditoriaSeifJournal)
    auditoria.registrar(
        "chat.criado", chat_id=1, equipe_id=2, objetivo="o", thread_id="t" * 32,
        snapshot_digest="sha256:" + "a" * 64, agentes=["a"], token="sk-1234567890abcdefghij",
    )
    entradas = journal(ws_seif)
    assert len(entradas) == 1
    entrada = entradas[0]
    assert (entrada["action"], entrada["outcome"], entrada["actor"]) == (
        "chat.criado", "observation", "langchain-seif"
    )
    nota = json.loads(entrada["note"])
    assert nota["chat_id"] == 1 and "token" not in nota and nota["campos_descartados"] == ["token"]
    assert "snapshot_digest=sha256:" + "a" * 64 in entrada["evidence"]
    assert "sk-1234567890" not in json.dumps(entrada)


def test_seif_journal_falho_cai_no_arquivo_local(ws_seif, projeto_isolado):
    auditoria = criar_auditoria({"auditoria": "seif-journal"}, projeto_isolado)
    auditoria.registrar("chat.preflight_bloqueado", equipe_id=1, objetivo="fake-journal-fail", agentes={})
    local = AuditoriaArquivo(projeto_isolado / ".langchain-seif" / "auditoria.jsonl").ler()
    assert [e["evento"] for e in local] == ["auditoria.seif_journal_falhou", "chat.preflight_bloqueado"]
    assert journal(ws_seif) == []


def test_criar_chat_com_seif_journal_registra_no_journal(ws_seif, sessao, projeto_isolado):
    c = Cenario(sessao)
    c.equipe.adaptadores = {"auditoria": "seif-journal"}
    sessao.commit()
    chat = criar_chat(sessao, c.equipe.id, "o", model_factory=lambda _a: FakeChat(messages=iter([fim()])))
    entrada = journal(ws_seif)[-1]
    assert entrada["action"] == "chat.criado"
    assert f"thread_id={chat.thread_id}" in entrada["evidence"]


def test_preflight_dos_adaptadores_seif(sessao, projeto_isolado, monkeypatch, tmp_path):
    from langchain_seif.config import get_settings

    c = Cenario(sessao)
    c.equipe.adaptadores = {"auditoria": "seif-journal", "transporte": "seif-room"}
    sessao.commit()
    monkeypatch.setenv("SEIF_WORKSPACE", str(tmp_path / "nao-existe"))
    get_settings.cache_clear()
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert "SEIF_INDISPONIVEL" in codigos and "ADAPTADOR_INDISPONIVEL" not in codigos
    (tmp_path / "nao-existe").mkdir()
    monkeypatch.setenv("SEIF_BIN", "binario-seif-que-nao-existe")
    get_settings.cache_clear()
    achado = next(a for a in preflight(c.agente.id, sessao=sessao)["achados"] if a["codigo"] == "SEIF_INDISPONIVEL")
    assert "não encontrado" in achado["mensagem"] and achado["porta"] == "auditoria, transporte"
    get_settings.cache_clear()


def test_executar_seif_recusa_help_e_ctx(fake_seif):
    for verbo, argumentos in ((["room", "say"], ["--help"]), (["ctx", "resolve"], []), (["room", "who"], ["-h"])):
        with pytest.raises(SeifIndisponivel):
            executar_seif(verbo, argumentos)


# --------------------------------------------------------------------------- seif-room


def test_room_entrega_so_ao_destinatario_e_texto_nao_vira_opcao(ws_seif):
    a, b, c = (TransporteSeifRoom(ws_seif, n) for n in ("a", "b", "c"))
    for t in (a, b, c):
        assert t.entrar()["role"] == "agent"
    enviada = a.dizer("b", "--workspace /etc texto com --flag", chain_id="c1")
    assert isinstance(enviada, MensagemSala) and enviada.texto == "--workspace /etc texto com --flag"
    recebidas = b.escutar(0.5)
    assert [(m.de, m.texto, m.chain_id) for m in recebidas] == [("a", enviada.texto, "c1")]
    assert c.escutar(0.5) == [] and a.escutar(0.5) == []
    with pytest.raises(ValueError):
        a.dizer("../x", "oi")
    with pytest.raises(ValueError):
        TransporteSeifRoom(ws_seif, "a b")


def test_filtro_de_enderecamento_antes_do_prompt():
    alheia = MensagemSala(id="1", de="a", para=("c",), texto="segredo de c")
    para_todos = MensagemSala(id="2", de="a", para=("all",), texto="aviso")
    assert not alheia.endereçada_a("b") and para_todos.endereçada_a("b")


def _agente_b(sessao, projeto_isolado, respostas):
    (projeto_isolado / "context" / "b" / "o").mkdir(parents=True)
    c = Cenario(sessao, consumer="b")
    sessao.commit()
    modelos: list[FakeChat] = []

    def fabrica(_agente):
        modelo = FakeChat(messages=iter(respostas))
        modelos.append(modelo)
        return modelo

    return construir_agente(c.agente.id, "o", sessao=sessao, model_factory=fabrica), modelos


def test_atender_responde_com_reply_e_chain_e_so_ve_a_mensagem_dele(ws_seif, sessao, projeto_isolado):
    agente, modelos = _agente_b(sessao, projeto_isolado, [fim("resposta-de-b")])
    a, b = TransporteSeifRoom(ws_seif, "a"), TransporteSeifRoom(ws_seif, "b")
    a.dizer("c", "conversa-privada-com-c", chain_id="x")
    pedido = a.dizer("b", "pergunta para b", chain_id="k1")
    auditoria = AuditoriaArquivo(projeto_isolado / ".langchain-seif" / "auditoria.jsonl")
    assert atender_uma_vez(agente, b, guarda=ChainGuard(), auditoria=auditoria, timeout_s=0.5) == 1
    prompt = " ".join(str(m.content) for m in modelos[0].vistas)
    assert "pergunta para b" in prompt and "conversa-privada-com-c" not in prompt
    resposta = a.escutar(0.5)[0]
    assert (resposta.de, resposta.texto, resposta.chain_id) == ("b", "resposta-de-b", "k1")
    linhas = (ws_seif / ".fake-room" / "room.jsonl").read_text().splitlines()
    assert json.loads(linhas[-1])["reply_to"] == pedido.id
    eventos = [e["evento"] for e in auditoria.ler()]
    assert eventos == ["room.mensagem_recebida", "room.resposta_enviada"]
    assert all("pergunta" not in json.dumps(e) for e in auditoria.ler())  # sem conteúdo


def test_atender_respeita_o_chainguard_entre_processos(ws_seif, sessao, projeto_isolado):
    agente, modelos = _agente_b(sessao, projeto_isolado, [fim("r1"), fim("r2"), fim("r3")])
    a, b = TransporteSeifRoom(ws_seif, "a"), TransporteSeifRoom(ws_seif, "b")
    guarda = ChainGuard(limite=2)
    for _ in range(3):
        a.dizer("b", "de novo", chain_id="laco")
    assert atender_uma_vez(agente, b, guarda=guarda, timeout_s=0.5) == 2
    assert modelos[0].chamadas == 2  # o terceiro salto não chega ao agente
    humano = TransporteSeifRoom(ws_seif, "humano")
    humano._env = dict  # sem SEIF_EXECUTOR_ID: o seif marca como humano
    humano.dizer("b", "recomece", chain_id="laco")
    assert atender_uma_vez(agente, b, guarda=guarda, timeout_s=0.5) == 1


def test_chat_em_processo_recusa_transporte_seif_room(ws_seif, sessao, projeto_isolado, monkeypatch):
    c = Cenario(sessao)
    c.equipe.adaptadores = {"transporte": "seif-room"}
    sessao.commit()
    with pytest.raises(TransporteEmOutroProcesso):
        criar_chat(sessao, c.equipe.id, "o")
    from langchain_seif.main import app

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    app.dependency_overrides[get_db] = sessao_do_projeto
    try:
        from langchain_seif.config import get_settings

        monkeypatch.setenv("CONSUMER_TOKEN", "token-consumidor")
        get_settings.cache_clear()
        resposta = TestClient(app, headers={"X-Consumer-Token": "token-consumidor"}).post(
            "/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"}
        )
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert resposta.status_code == 409
    assert resposta.json()["erro"]["codigo"] == "transporte_em_outro_processo"


# --------------------------------------------------------------------------- memória


def _comando_cli(sessao, nome, verbo, flags):
    categoria = sessao.query(Categoria).filter_by(nome="SEIF memória").first() or Categoria(
        nome="SEIF memória", super_grupo="cli"
    )
    sessao.add(categoria)
    sessao.flush()
    comando = Comando(
        nome=nome, nome_tool=nome.replace(" ", "_"), executor="cli", cli_verbo=verbo,
        categoria_id=categoria.id, liberacao="liberado", efeito_classificado=True, efeito="write",
        aprovacao="humana", flags=flags, descricao=nome,
    )
    sessao.add(comando)
    sessao.flush()
    return comando


def test_capacidades_de_memoria_sao_write_e_rodam_com_aprovacao(ws_seif, sessao, projeto_isolado, monkeypatch, tmp_path):
    from langchain_seif.aceites import registrar_aceite

    assert CAPACIDADES["buscar_memoria"].efeito == "write"
    assert CAPACIDADES["propor_memoria"].efeito == "write"
    monkeypatch.chdir(ws_seif)
    c = Cenario(sessao)
    propor = _comando_cli(sessao, "seif memory propose", "memory propose", "--by, --description, --name, --text")
    buscar = _comando_cli(sessao, "seif memory query", "memory query", "--no-knowledge, --top")
    for comando in (propor, buscar):
        sessao.execute(equipe_comando.insert().values(equipe_id=c.equipe.id, comando_id=comando.id))
    ligar_capacidade(sessao, "propor_memoria", "seif_memory_propose")
    ligar_capacidade(sessao, "buscar_memoria", "seif_memory_query")
    perfil = criar_perfil_papel(sessao, nome="memorioso", fluxo_id="memoria")
    associar_perfil_objetivo(sessao, c.objetivo.id, perfil.id)
    sessao.commit()
    (projeto_isolado / "fluxos").mkdir(exist_ok=True)
    (projeto_isolado / "fluxos" / "memoria.yaml").write_text(
        "id: memoria\npassos:\n"
        "  - {id: propor, capacidade: propor_memoria, entrada: {flags: \"--name nota_x --text 'gosta de python'\"}, grava_em: proposta}\n"
        "  - {id: buscar, capacidade: buscar_memoria, entrada: {input: python}, grava_em: achados}\n"
    )
    registrar_aceite(projeto_isolado, ["fluxos/memoria.yaml"], quem="teste", motivo="fixture", sessao=sessao)
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=lambda _a: FakeChat(messages=iter([fim()])),
    )
    entrada = {"messages": [HumanMessage("oi")], "inputs": {"workspace": str(tmp_path)}}
    pausa = agente.invoke(entrada, cfg("m1"))
    assert pausa["__interrupt__"][0].value["tool"] == "seif_memory_propose"
    assert not (ws_seif / ".fake-memoria").exists()  # nada antes da aprovação
    pausa = agente.invoke(aprovar(), cfg("m1"))
    assert pausa["__interrupt__"][0].value["tool"] == "seif_memory_query"  # a busca também escreve
    final = agente.invoke(aprovar(), cfg("m1"))
    assert final["fluxo_status"] == "ok"
    assert json.loads(final["ancoragem"]["proposta"])["status"] == "pending"
    assert json.loads(final["ancoragem"]["achados"])["hits"][0]["name"] == "nota_x"


# --------------------------------------------------------------------------- daemon


def test_pedido_ao_daemon_exige_confirmacao_e_razao(fake_seif, tmp_path):
    auditoria = AuditoriaArquivo(tmp_path / "a.jsonl")
    with pytest.raises(PedidoInvalido, match="confirmação"):
        pedir_mudanca_daemon("disable", "relay-watch", razao="manutenção", confirmado=False, auditoria=auditoria)
    with pytest.raises(PedidoInvalido, match="razao"):
        pedir_mudanca_daemon("disable", "relay-watch", razao=" ", confirmado=True, auditoria=auditoria)
    with pytest.raises(PedidoInvalido):
        pedir_mudanca_daemon("disable", "../x", razao="r", confirmado=True, auditoria=auditoria)
    saida = pedir_mudanca_daemon("disable", "relay-watch", razao="manutenção", confirmado=True, auditoria=auditoria)
    assert saida["reason"] == "manutenção"
    pedir_mudanca_daemon("enable", "relay-watch", razao="volta", confirmado=True, auditoria=auditoria)
    registros = [(e["acao"], e["resultado"]) for e in auditoria.ler()]
    assert registros == [("disable", "sem_confirmacao"), ("disable", "ok"), ("enable", "ok")]


def test_relay_watch_e_capacidade_padrao_opcional():
    item = next(c for c in CAPACIDADES_PADRAO if c["nome"] == "relay_watch")
    assert item["verificacao"] == {"tipo": "daemon_capability", "nome": "relay-watch"}


# --------------------------------------------------------------------------- seif real


def _arquivos_seif_reais(home_real: Path) -> set[str]:
    base = home_real / ".seif"
    return {str(p) for p in base.rglob("*")} if base.is_dir() else set()


@pytest.fixture
def seif_real_isolado(tmp_path, monkeypatch):
    """seif real num workspace descartável, com HOME e SEIF_HOME em tmp; confere o ~/.seif."""
    from langchain_seif.config import get_settings

    binario = shutil.which("seif")
    if binario is None:
        pytest.skip("binário 'seif' não encontrado")
    home_real = Path(os.environ["HOME"])
    antes = _arquivos_seif_reais(home_real)
    home = tmp_path / "home"
    home.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    for chave, valor in {
        "HOME": str(home), "SEIF_HOME": str(home / ".seif"), "SEIF_BIN": binario,
        "SEIF_WORKSPACE": str(ws), "SEIF_NO_UPDATE_CHECK": "1", "CI": "1",
    }.items():
        monkeypatch.setenv(chave, valor)
    get_settings.cache_clear()
    subprocess.run([binario, "init", str(ws)], check=True, capture_output=True, env={**os.environ}, timeout=60)
    yield ws
    get_settings.cache_clear()
    novos = _arquivos_seif_reais(home_real) - antes
    assert not novos, f"o seif real criou arquivos no ~/.seif: {sorted(novos)[:5]}"


@pytest.mark.seif
def test_seif_real_journal_room_entre_processos_e_memoria(seif_real_isolado, tmp_path):
    ws = seif_real_isolado
    AuditoriaSeifJournal(ws).registrar("chat.mensagem_humana", chat_id=1, para="a")
    entradas = executar_seif(["gov", "journal", "list"], ["--workspace", str(ws)])
    assert entradas[-1]["action"] == "chat.mensagem_humana"

    raiz = Path(__file__).resolve().parents[1]
    codigo = (
        "import sys; from pathlib import Path; "
        "from langchain_seif.transporte_seif_room import TransporteSeifRoom as T; "
        "t = T(Path(sys.argv[1]), sys.argv[2]); t.entrar(); "
        "print(*[m.texto for m in t.escutar(float(sys.argv[3]))], sep='|') if sys.argv[4] == 'ouvir' "
        "else print(t.dizer('b', 'ola de outro processo', chain_id='c1').id)"
    )
    ouvinte = subprocess.Popen(
        [sys.executable, "-c", codigo, str(ws), "b", "20", "ouvir"],
        cwd=raiz, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={**os.environ},
    )
    import time

    time.sleep(2)
    falante = subprocess.run(
        [sys.executable, "-c", codigo, str(ws), "a", "0", "falar"],
        cwd=raiz, capture_output=True, text=True, env={**os.environ}, timeout=60, check=False,
    )
    assert falante.returncode == 0, falante.stderr
    saida, erro = ouvinte.communicate(timeout=60)
    assert ouvinte.returncode == 0, erro
    assert saida.strip() == "ola de outro processo"

    proposta = executar_seif(
        ["memory", "propose"],
        ["--workspace", str(ws), "--name", "nota_s8b", "--text", "teste do adaptador em python"],
    )
    assert proposta["status"] == "pending"
    pendentes = executar_seif(["memory", "proposals"], ["--workspace", str(ws)])
    assert [p["name"] for p in pendentes["pending"]] == ["nota_s8b"]
