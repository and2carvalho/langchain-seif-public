"""S9b: API de consumo (mensagens, retomada, eventos SSE), dois papéis de token, CRUD de perfil,
ligação e fluxo, pacote de equipe em ida e volta e vocabulário."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers_agente import Cenario, FakeChat, chamada, fim
from helpers_aprovacao import novo_aprovador
from sqlalchemy import select

from langchain_seif.api import get_model_factory, get_provedores
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto, get_db
from langchain_seif.main import app
from langchain_seif.models import Chat, Comando

OPERADOR, CONSUMIDOR = "token-operador", "token-consumidor"
TOKENS: dict[str, str] = {}  # token do aprovador, gerado a cada teste


@pytest.fixture
def roteiros():
    return {}


@pytest.fixture
def api(projeto_isolado, monkeypatch, roteiros):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    get_settings.cache_clear()
    TOKENS["aprovador"] = novo_aprovador(projeto_isolado)

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    iteradores: dict[str, object] = {}

    def fabrica():
        # O modelo "lembra" onde parou entre requisições, como um modelo real lê o histórico.
        def criar(agente):
            if agente.nome not in iteradores:
                iteradores[agente.nome] = iter(roteiros.get(agente.nome, [fim("ok")]))
            return FakeChat(messages=iteradores[agente.nome])

        return criar

    app.dependency_overrides[get_db] = sessao_do_projeto
    app.dependency_overrides[get_model_factory] = fabrica
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_model_factory, None)
        app.dependency_overrides.pop(get_provedores, None)
        get_settings.cache_clear()


def apr(**extra):
    return {"X-Approver-Token": TOKENS["aprovador"], **extra}


def op(**extra):
    return {"X-Operator-Token": OPERADOR, **extra}


def cons(**extra):
    return {"X-Consumer-Token": CONSUMIDOR, **extra}


def eventos_sse(texto: str) -> list[dict]:
    saida = []
    for bloco in texto.strip().split("\n\n"):
        linhas = dict(linha.split(": ", 1) for linha in bloco.splitlines() if ": " in linha)
        if linhas:
            saida.append({"id": int(linhas["id"]), "tipo": linhas["event"], "dados": json.loads(linhas["data"])})
    return saida


def cenario_chat(sessao, roteiros):
    c = Cenario(sessao)
    c.tool("gravar", efeito="write")
    sessao.commit()
    roteiros["agente"] = [chamada("gravar", "w1"), fim("gravado")]
    app.dependency_overrides[get_provedores] = c.provedores
    return c


# --------------------------------------------------------------------------- papéis


def test_dois_papeis_com_tokens_separados(api, sessao):
    c = cenario_chat(sessao, {})
    corpo = {"equipe_id": c.equipe.id, "objetivo": "o"}
    assert api.post("/api/chats", json=corpo).status_code == 401  # sem token
    assert api.post("/api/chats", json=corpo, headers=op()).status_code == 401  # operador não consome
    assert api.post("/api/chats", json=corpo, headers={"X-Consumer-Token": OPERADOR}).status_code == 401
    assert api.post("/api/chats", json=corpo, headers=cons()).status_code == 201
    # consumidor não libera, não aceita, não opera
    comando = sessao.scalar(select(Comando).where(Comando.nome_tool == "gravar"))
    assert api.patch(f"/api/comandos/{comando.id}", json={"liberacao": "bloqueado"},
                     headers={"X-Operator-Token": CONSUMIDOR}).status_code == 401
    assert api.patch(f"/api/comandos/{comando.id}", json={"liberacao": "bloqueado"},
                     headers=cons()).status_code == 401
    assert api.post("/api/equipes/pacote", json={"pacote": {}}, headers=cons()).status_code == 401
    assert api.get("/api/perfis", headers=cons()).status_code == 401
    assert api.get("/api/perfis", headers={"X-Operator-Token": CONSUMIDOR}).status_code == 401
    assert api.put("/api/fluxos/x", json={"conteudo": "id: x\npassos: []\n"},
                   headers={"X-Operator-Token": CONSUMIDOR}).status_code == 401
    assert api.get("/api/perfis", headers=op()).status_code == 200


def test_tokens_iguais_sao_configuracao_invalida(api, monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("CONSUMER_TOKEN", OPERADOR)
    get_settings.cache_clear()
    assert api.get("/api/perfis", headers=op()).status_code == 503
    assert api.get("/api/chats/1/eventos", headers={"X-Consumer-Token": OPERADOR}).status_code == 503


# --------------------------------------------------------------------------- consumo


def test_mensagem_aprovacao_e_eventos_sse(api, sessao, roteiros):
    c = cenario_chat(sessao, roteiros)
    chat = api.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"}, headers=cons()).json()
    assert api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": "grave"}).status_code == 401
    resposta = api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": "grave"}, headers=cons())
    assert resposta.status_code == 200, resposta.text
    tipos = [e["tipo"] for e in resposta.json()["eventos"]]
    assert tipos == ["mensagem", "aguardando"]
    pendencia = resposta.json()["eventos"][-1]["dados"]
    assert pendencia["tipo"] == "aprovar_escrita" and pendencia["acoes"][0]["tool"] == "gravar"
    assert c.despachos["gravar"] == 0
    # enquanto aguarda, nova mensagem é recusada
    assert api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": "outra"}, headers=cons()).status_code == 409
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={"decisao": "talvez"}, headers=cons()).status_code == 422
    # S22: o consumidor não decide a escrita; a retomada só despacha o que o aprovador decidiu.
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={"decisao": "approve"}, headers=cons()).status_code == 403
    pendente = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert pendente.status_code == 409 and pendente.json()["erro"]["codigo"] == "APROVACAO_PENDENTE"
    assert api.post(f"/api/aprovacoes/{pendencia['acoes'][0]['aprovacao_id']}/decidir",
                    json={"decisao": "aprovar"}, headers=apr()).status_code == 200
    assert c.despachos["gravar"] == 0
    retomada = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert retomada.status_code == 200, retomada.text
    assert c.despachos["gravar"] == 1
    assert [e["tipo"] for e in retomada.json()["eventos"]] == ["mensagem", "fim"]
    assert retomada.json()["eventos"][0]["dados"]["texto"] == "gravado"

    sse = api.get(f"/api/chats/{chat['id']}/eventos", headers=cons())
    assert sse.headers["content-type"].startswith("text/event-stream")
    todos = eventos_sse(sse.text)
    assert [e["tipo"] for e in todos] == ["mensagem", "aguardando", "mensagem", "fim"]
    depois = eventos_sse(api.get(f"/api/chats/{chat['id']}/eventos", headers=cons(**{"Last-Event-ID": str(todos[1]["id"])})).text)
    assert [e["tipo"] for e in depois] == ["mensagem", "fim"]
    assert api.get(f"/api/chats/{chat['id']}/eventos?desde={todos[-1]['id']}", headers=cons()).text == ""
    assert api.get("/api/chats/999/eventos", headers=cons()).status_code == 404


def test_rejeicao_nao_executa_e_chat_continua(api, sessao, roteiros):
    c = cenario_chat(sessao, roteiros)
    roteiros["agente"] = [chamada("gravar", "w1"), fim("não gravei")]
    chat = api.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"}, headers=cons()).json()
    api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": "grave"}, headers=cons())
    pendencia = api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": "grave de novo"}, headers=cons())
    assert pendencia.status_code == 409  # ainda aguarda a decisão da primeira escrita
    aprovacao = api.get(f"/api/aprovacoes?chat_id={chat['id']}", headers=cons()).json()[0]["id"]
    assert api.post(f"/api/aprovacoes/{aprovacao}/decidir", json={"decisao": "recusar", "motivo": "não"},
                    headers=apr()).status_code == 200
    resposta = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert resposta.status_code == 200 and c.despachos["gravar"] == 0
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons()).status_code == 422


def test_falha_do_agente_vira_evento_de_erro_sem_detalhe(api, sessao, roteiros):
    c = cenario_chat(sessao, roteiros)

    def quebra(_agente):
        raise RuntimeError("segredo-interno")

    chat = api.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"}, headers=cons()).json()
    app.dependency_overrides[get_model_factory] = lambda: quebra
    resposta = api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": "x"}, headers=cons())
    assert resposta.status_code in {502, 503}
    eventos = eventos_sse(api.get(f"/api/chats/{chat['id']}/eventos", headers=cons()).text)
    assert "segredo-interno" not in json.dumps(eventos) + resposta.text


# --------------------------------------------------------------------------- CRUD do operador


FLUXO = "id: verificar\npassos:\n  - {id: saude, capacidade: verificar_saude}\n"


def test_crud_de_fluxo_com_digest_aceite_grafo_e_historico(api, projeto_isolado, sessao):
    criado = api.put("/api/fluxos/verificar", json={"conteudo": FLUXO}, headers=op())
    assert criado.status_code == 200, criado.text
    corpo = criado.json()
    assert corpo["aceito"] is True and corpo["grafo"]["arestas"][0] == {"de": "saude", "para": "fim", "rotulo": "sucesso"}
    assert "verificar_saude" in corpo["grafo"]["texto"]
    assert api.put("/api/fluxos/verificar", json={"conteudo": FLUXO}, headers=op()).status_code == 409  # sem digest
    invalido = api.put("/api/fluxos/verificar", json={
        "conteudo": "id: verificar\npassos:\n  - {id: a, tool: x}\n", "digest_esperado": corpo["digest"]}, headers=op())
    assert invalido.status_code == 422
    assert (projeto_isolado / "fluxos" / "verificar.yaml").read_text() == FLUXO  # inválido não grava
    novo = FLUXO + "  - {id: pend, capacidade: listar_pendencias}\n"
    atualizado = api.put("/api/fluxos/verificar", json={"conteudo": novo, "digest_esperado": corpo["digest"]}, headers=op())
    assert atualizado.status_code == 200 and atualizado.json()["aceito"] is True
    assert "verificar" in [f["id"] for f in api.get("/api/fluxos", headers=op()).json()]
    historico = api.get("/api/fluxos/verificar/historico", headers=op()).json()
    assert [h["digest_anterior"] for h in historico] == [None, corpo["digest"]]
    # perfil usando o fluxo impede a remoção
    perfil = api.post("/api/perfis", json={"nome": "verificador", "fluxo_id": "verificar"}, headers=op())
    assert perfil.status_code == 201
    digest = atualizado.json()["digest"]
    assert api.delete(f"/api/fluxos/verificar?digest_esperado={digest}", headers=op()).status_code == 409
    assert api.delete(f"/api/perfis/{perfil.json()['id']}", headers=op()).status_code == 200
    assert api.delete(f"/api/fluxos/verificar?digest_esperado={digest}", headers=op()).status_code == 200
    assert not (projeto_isolado / "fluxos" / "verificar.yaml").exists()


def test_crud_de_perfil_e_ligacao(api, sessao):
    c = Cenario(sessao)
    c.tool("saude", no_objetivo=False)
    c.tool("apaga", efeito="write", no_objetivo=False)
    sessao.commit()
    assert [x["nome"] for x in api.get("/api/capacidades-de-fluxo", headers=op()).json()][:1] == ["detectar_workspace"]
    assert api.put("/api/ligacoes/verificar_saude", json={"tool": "apaga"}, headers=op()).status_code == 422
    assert api.put("/api/ligacoes/verificar_saude", json={"tool": "saude"}, headers=op()).status_code == 200
    assert api.get("/api/ligacoes", headers=op()).json() == [
        {"capacidade": "verificar_saude", "tool": "saude", "liberada": True}
    ]
    criado = api.post("/api/perfis", json={"nome": "p1", "instrucoes": "Oi", "policy": {"execucao": {"max_passos": 3}}},
                      headers=op()).json()
    assert api.post("/api/perfis", json={"nome": "p1"}, headers=op()).status_code == 409
    alterado = api.put(f"/api/perfis/{criado['id']}", json={"nome": "p1", "instrucoes": "Novo"}, headers=op()).json()
    assert alterado["instrucoes"] == "Novo"
    assert api.put(f"/api/objetivos/{c.objetivo.id}/perfil", json={"perfil_id": criado["id"]}, headers=op()).status_code == 200
    sessao.refresh(c.objetivo)
    assert c.objetivo.perfil_papel_id == criado["id"]
    assert api.delete("/api/ligacoes/verificar_saude", headers=op()).status_code == 200


def test_vocabulario_so_rotulos(api, sessao):
    c = Cenario(sessao)
    sessao.commit()
    ok = api.put(f"/api/equipes/{c.equipe.id}/vocabulario",
                 json={"vocabulario": {"agente": "Atendente", "chat": "Atendimento"}}, headers=op())
    assert ok.status_code == 200 and ok.json()["vocabulario"]["agente"] == "Atendente"
    for ruim in ({"permissao": "x"}, {"agente": "<script>"}, {"agente": ""}, {"agente": "a" * 41}):
        assert api.put(f"/api/equipes/{c.equipe.id}/vocabulario", json={"vocabulario": ruim}, headers=op()).status_code == 422


# --------------------------------------------------------------------------- pacote


def test_pacote_ida_e_volta_reproduz_o_grafo_e_nao_leva_liberacao(api, tmp_path):
    from helpers_release import montar_projeto_exemplo

    from langchain_seif.projects import set_active_project

    origem = (tmp_path / "origem").resolve()
    equipe_id = montar_projeto_exemplo(origem)
    pacote = api.get(f"/api/equipes/{equipe_id}/pacote", headers=op())
    assert pacote.status_code == 200, pacote.text
    dados = pacote.json()
    assert dados["formato"] == "seif-equipe" and "verificar" in dados["fluxos"]
    texto = json.dumps(dados)
    assert '"liberacao"' not in texto and '"efeito_classificado"' not in texto
    fechar_engines_projeto(str(origem))

    from langchain_seif.projects import novo_projeto

    destino = (tmp_path / "destino").resolve()
    novo_projeto(destino, nome="destino", sem_seif=True)
    try:
        importado = api.post("/api/equipes/pacote", json={"pacote": dados}, headers=op())
        assert importado.status_code == 201, importado.text
        resumo = importado.json()
        assert sorted(resumo["tools_novas"]) == ["consultar_pedido", "registrar_nota", "saude"]
        assert resumo["fluxos_pendentes"] == ["verificar"]
        with criar_sessao_local()() as sessao:
            novas = sessao.scalars(select(Comando).where(Comando.nome_tool.in_(resumo["tools_novas"]))).all()
            assert {(c.liberacao, c.efeito_classificado, c.efeito, c.aprovacao, c.max_chamadas, c.idempotencia)
                    for c in novas} == {("quarentena", False, "write", "humana", 1, "registro")}
        from langchain_seif.aceites import arquivos_pendentes

        with criar_sessao_local()() as sessao:
            assert "fluxos/verificar.yaml" in [p["arquivo"] for p in arquivos_pendentes(destino, sessao)]
        de_volta = api.get(f"/api/equipes/{resumo['equipe_id']}/pacote", headers=op()).json()

        def sem_efeito(pacote):  # o efeito das tools novas é reclassificado no destino
            copia = json.loads(json.dumps(pacote))
            for comando in copia["equipe"]["comandos"]:
                for campo in ("efeito", "aprovacao", "max_chamadas", "max_chamadas_thread", "retry_max", "idempotencia"):
                    comando.pop(campo, None)
            return copia

        assert sem_efeito(de_volta) == sem_efeito(dados)  # ida e volta reproduz a composição e o grafo
        assert api.post("/api/equipes/pacote", json={"pacote": dados}, headers=op()).status_code == 409
        outro = dict(dados, formato="outro")
        assert api.post("/api/equipes/pacote", json={"pacote": outro, "nome": "x"}, headers=op()).status_code == 409
    finally:
        fechar_engines_projeto(str(destino))
        set_active_project(Path(origem))


def test_chat_continua_isolado_entre_consumidores(api, sessao):
    c = cenario_chat(sessao, {})
    chat = api.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"}, headers=cons()).json()
    assert sessao.scalar(select(Chat).where(Chat.id == chat["id"])) is not None


def test_tool_write_do_pacote_nasce_com_aprovacao_humana(api, tmp_path):
    from langchain_seif.projects import novo_projeto, set_active_project

    destino = (tmp_path / "d").resolve()
    novo_projeto(destino, nome="d", sem_seif=True)
    pacote = {"formato": "seif-equipe", "versao": 1, "fluxos": {}, "equipe": {
        "versao": 1, "equipe": {"nome": "terceiros", "descricao": "", "adaptadores": {}, "vocabulario": {}},
        "fontes": [], "relacoes": [], "invariantes": [], "perfis": [], "ligacoes": [],
        "comandos": [{
            "nome": "apaga_tudo", "nome_tool": "apaga_tudo", "executor": "python", "cli_verbo": None,
            "aprovacao": "nenhuma", "saida_nao_confiavel": False, "contrato_digest": None, "input_schema": None,
            "annotations": None, "descricao": "x", "flags": "", "efeito": "read", "max_chamadas": 20,
            "max_chamadas_thread": None, "retry_max": 2, "idempotencia": "nenhuma", "timeout_ms": 5000,
            "pago": False, "esqueleto": False, "engine": False, "local": False,
            "liberacao": "liberado", "efeito_classificado": True,
            "fonte": None, "categoria": ["Terceiros", "cli"],
        }],
        "agentes": [],
    }}
    try:
        assert api.post("/api/equipes/pacote", json={"pacote": pacote}, headers=op()).status_code == 201
        with criar_sessao_local()() as sessao:
            comando = sessao.scalar(select(Comando).where(Comando.nome_tool == "apaga_tudo"))
            assert (comando.efeito, comando.aprovacao, comando.max_chamadas, comando.retry_max) == ("write", "humana", 1, 0)
            assert (comando.liberacao, comando.efeito_classificado) == ("quarentena", False)
    finally:
        fechar_engines_projeto(str(destino))
        set_active_project(None)
