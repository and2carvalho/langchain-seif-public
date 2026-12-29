"""F1: escritas REST só com operador em qualquer bind, Host/Origin e papel observador.

As 17 escritas do catálogo ficavam abertas em loopback. Aqui cada uma é testada sem token (401), com os
tokens de outros papéis (403) e com o de operador (passa a autenticação). Depois: ``PUT /comandos``
que muda o efeito, ``token_ref`` com allowlist, Host/Origin (DNS rebinding e CORS) e o papel
observador. Nenhum token é fixo fora do teste; todos nascem aqui.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers_aprovacao import novo_aprovador

from langchain_seif.config import get_settings
from langchain_seif.database import criar_sessao_local
from langchain_seif.main import app
from langchain_seif.models import Categoria, Comando, Equipe

OPERADOR, CONSUMIDOR, OBSERVADOR = "op-f1-teste", "co-f1-teste", "ob-f1-teste"

# As 17 escritas REST que não exigiam token em loopback (recon §3.1), com um corpo qualquer.
DEZESSETE = [
    ("POST", "/api/categorias", {"nome": "C", "super_grupo": "cli"}),
    ("POST", "/api/subgrupos", {"nome": "S", "categoria_id": 1}),
    ("POST", "/api/comandos", {"nome": "c", "categoria_id": 1}),
    ("PUT", "/api/comandos/1", {"descricao": "x"}),
    ("POST", "/api/relacoes", {"origem_id": 1, "destino_id": 2, "tipo": "fluxo"}),
    ("POST", "/api/equipes", {"nome": "E"}),
    ("PUT", "/api/equipes/1", {"descricao": "x"}),
    ("PUT", "/api/equipes/1/comandos/1", None),
    ("DELETE", "/api/equipes/1/comandos/1", None),
    ("POST", "/api/grupos", {"nome": "G"}),
    ("POST", "/api/agentes", {"equipe_id": 1, "nome": "a", "modelo": "m"}),
    ("POST", "/api/agentes/1/objetivos", {"nome": "o"}),
    ("POST", "/api/objetivos/1/comandos", {"comando_id": 1}),
    ("POST", "/api/capacidades", {"nome": "cap"}),
    ("POST", "/api/agentes/1/capacidades", {"capacidade_id": 1}),
    ("POST", "/api/invariantes", {"codigo": "INV-X", "descricao": "d"}),
    ("POST", "/api/equipes/1/invariantes", {"invariante_id": 1}),
]


@pytest.fixture
def servidor(monkeypatch, projeto_isolado):
    """Servidor com os papéis operador, consumidor, observador e um aprovador, todos diferentes."""
    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    monkeypatch.setenv("OBSERVER_TOKEN", OBSERVADOR)
    get_settings.cache_clear()
    cliente = TestClient(app)
    cliente.token_aprovador = novo_aprovador(projeto_isolado)
    yield cliente
    get_settings.cache_clear()


def _chamar(cliente: TestClient, metodo: str, caminho: str, corpo, **headers):
    return cliente.request(metodo, caminho, json=corpo, headers=headers)


def test_sao_exatamente_dezessete_operacoes():
    assert len({(m, c) for m, c, _ in DEZESSETE}) == 17


@pytest.mark.parametrize(("metodo", "caminho", "corpo"), DEZESSETE)
def test_escrita_sem_token_e_401(servidor, metodo, caminho, corpo):
    resposta = _chamar(servidor, metodo, caminho, corpo)
    assert resposta.status_code == 401, resposta.text
    assert resposta.json()["erro"]["codigo"] == "token_operador_invalido"
    resposta = _chamar(servidor, metodo, caminho, corpo, **{"X-Operator-Token": "errado"})
    assert resposta.status_code == 401


@pytest.mark.parametrize(("metodo", "caminho", "corpo"), DEZESSETE)
def test_escrita_com_token_de_outro_papel_e_403(servidor, metodo, caminho, corpo):
    for cabecalho, token in (("X-Consumer-Token", CONSUMIDOR), ("X-Observer-Token", OBSERVADOR),
                             ("X-Approver-Token", servidor.token_aprovador)):
        resposta = _chamar(servidor, metodo, caminho, corpo, **{cabecalho: token})
        assert resposta.status_code == 403, (cabecalho, resposta.text)
        assert resposta.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    # o token de consumidor no cabeçalho do operador também é papel trocado
    resposta = _chamar(servidor, metodo, caminho, corpo, **{"X-Operator-Token": CONSUMIDOR})
    assert resposta.status_code == 403


@pytest.mark.parametrize(("metodo", "caminho", "corpo"), DEZESSETE)
def test_escrita_com_operador_passa_da_autenticacao(servidor, metodo, caminho, corpo):
    resposta = _chamar(servidor, metodo, caminho, corpo, **{"X-Operator-Token": OPERADOR})
    assert resposta.status_code not in (401, 403, 503), resposta.text


def _dependencias(dependente) -> set:
    achadas = set()
    for sub in dependente.dependencies:
        achadas.add(sub.call)
        achadas |= _dependencias(sub)
    return achadas


def _rotas_da_api():
    """``(métodos, caminho, rota)`` de toda rota ``/api``, inclusive as dos roteadores incluídos."""
    for rota in app.routes:
        original = getattr(rota, "original_router", None)
        if original is None:
            if getattr(rota, "path", "").startswith("/api/"):
                yield getattr(rota, "methods", set()), rota.path, rota
            continue
        prefixo = rota.include_context.prefix
        for interna in original.routes:
            yield getattr(interna, "methods", set()), prefixo + interna.path, interna


def test_nenhuma_escrita_rest_fica_sem_credencial():
    """Toda rota POST/PUT/PATCH/DELETE da API exige um papel; só chats e decisão têm token próprio."""
    from langchain_seif import security

    com_papel = {security.verificar_token_operador, security.verificar_operador_de_escrita,
                 security.verificar_token_consumidor, security.verificar_token_aprovador}
    todas = list(_rotas_da_api())
    escritas = [(sorted(m & {"POST", "PUT", "PATCH", "DELETE"}), c, r) for m, c, r in todas if m & {"POST", "PUT", "PATCH", "DELETE"}]
    assert len(escritas) > 40, "a introspecção das rotas deixou de ver a API"
    sem_papel = [(m, c) for m, c, r in escritas
                 if not _dependencias(r.dependant) & com_papel and not c.endswith("/decidir")]
    # o preflight só lê (não grava nada); é a única escrita-por-POST que fica sem papel
    assert sem_papel == [(["POST"], "/api/agentes/{agente_id}/preflight")]


# --------------------------------------------------------------------------- PUT /comandos muda o efeito


def _comando_liberado(efeito: str = "read") -> int:
    with criar_sessao_local()() as sessao:
        categoria = Categoria(nome="Cat", super_grupo="cli")
        sessao.add(categoria)
        sessao.flush()
        comando = Comando(nome="ferramenta", nome_tool="ferramenta", categoria_id=categoria.id, efeito=efeito,
                          efeito_classificado=True, liberacao="liberado", executor="python")
        sessao.add(comando)
        sessao.commit()
        return comando.id


def test_put_que_muda_o_efeito_zera_a_classificacao_e_tira_da_liberacao(servidor):
    comando_id = _comando_liberado("read")
    operador = {"X-Operator-Token": OPERADOR}
    resposta = servidor.put(f"/api/comandos/{comando_id}", json={"efeito": "write"}, headers=operador)
    assert resposta.status_code == 200, resposta.text
    dados = resposta.json()
    assert dados["efeito"] == "write"
    assert dados["efeito_classificado"] is False and dados["liberacao"] == "quarentena"
    # o registro de liberação acompanha: a tool não volta liberada sozinha
    from langchain_seif.liberacoes import ler_liberacoes

    registro = next(r for r in ler_liberacoes() if r["nome"] == "ferramenta")
    assert registro["estado"] == "quarentena" and registro["efeito_classificado"] is False
    # só o PATCH do operador reclassifica e libera de novo
    reclassificado = servidor.patch(
        f"/api/comandos/{comando_id}", headers=operador,
        json={"efeito": "write", "efeito_classificado": True, "liberacao": "liberado", "aprovacao": "humana",
              "motivo": "revisado"},
    )
    assert reclassificado.status_code == 200, reclassificado.text
    assert reclassificado.json()["liberacao"] == "liberado"


def test_put_que_nao_muda_o_efeito_mantem_a_classificacao(servidor):
    comando_id = _comando_liberado("read")
    operador = {"X-Operator-Token": OPERADOR}
    for corpo in ({"efeito": "read", "descricao": "nova"}, {"descricao": "outra"}):
        resposta = servidor.put(f"/api/comandos/{comando_id}", json=corpo, headers=operador)
        assert resposta.status_code == 200, resposta.text
        assert resposta.json()["efeito_classificado"] is True and resposta.json()["liberacao"] == "liberado"


def test_put_do_efeito_nao_passa_por_cima_de_aceite_pendente(servidor, projeto_isolado: Path):
    comando_id = _comando_liberado("read")
    (projeto_isolado / "liberacoes.yaml").write_text("versao: 1\nliberacoes: []\n# editado por fora\n", encoding="utf-8")
    resposta = servidor.put(f"/api/comandos/{comando_id}", json={"efeito": "write"}, headers={"X-Operator-Token": OPERADOR})
    assert resposta.status_code == 409
    with criar_sessao_local()() as sessao:
        assert sessao.get(Comando, comando_id).efeito == "read"


# --------------------------------------------------------------------------- engine_url e token_ref


def _equipe() -> int:
    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="eq")
        sessao.add(equipe)
        sessao.commit()
        return equipe.id


def test_engine_url_e_token_ref_so_com_operador(servidor):
    equipe_id = _equipe()
    corpo = {"engine_url": "https://engine.exemplo.test", "token_ref": "env:SEIF_ENGINE_TOKEN"}
    assert servidor.put(f"/api/equipes/{equipe_id}", json=corpo).status_code == 401
    assert servidor.put(f"/api/equipes/{equipe_id}", json=corpo, headers={"X-Consumer-Token": CONSUMIDOR}).status_code == 403
    resposta = servidor.put(f"/api/equipes/{equipe_id}", json=corpo, headers={"X-Operator-Token": OPERADOR})
    assert resposta.status_code == 200 and resposta.json()["token_ref"] == "env:SEIF_ENGINE_TOKEN"


@pytest.mark.parametrize("nome", ["OPERATOR_TOKEN", "CONSUMER_TOKEN", "LLM_API_KEY", "HOME", "OBSERVER_TOKEN"])
def test_token_ref_env_fora_da_allowlist_e_422(servidor, nome):
    equipe_id = _equipe()
    operador = {"X-Operator-Token": OPERADOR}
    resposta = servidor.put(f"/api/equipes/{equipe_id}", json={"token_ref": f"env:{nome}"}, headers=operador)
    assert resposta.status_code == 422, resposta.text
    assert "lista permitida" in resposta.json()["erro"]["mensagem"]
    criada = servidor.post("/api/equipes", json={"nome": "nova", "token_ref": f"env:{nome}"}, headers=operador)
    assert criada.status_code == 422


def test_token_ref_allowlist_estende_por_configuracao(servidor, monkeypatch):
    equipe_id = _equipe()
    operador = {"X-Operator-Token": OPERADOR}
    corpo = {"token_ref": "env:ENGINE_DO_ACERVO"}
    assert servidor.put(f"/api/equipes/{equipe_id}", json=corpo, headers=operador).status_code == 422
    monkeypatch.setenv("TOKEN_REF_ENV_PERMITIDAS", '["ENGINE_DO_ACERVO"]')
    get_settings.cache_clear()
    assert servidor.put(f"/api/equipes/{equipe_id}", json=corpo, headers=operador).status_code == 200
    assert servidor.put(f"/api/equipes/{equipe_id}", json={"token_ref": "valor-direto"}, headers=operador).status_code == 422


def test_resolver_credencial_recusa_ref_antiga_fora_da_allowlist(monkeypatch):
    from types import SimpleNamespace

    from langchain_seif.services.catalogo import ServicoError, resolver_credencial

    monkeypatch.setenv("OPERATOR_TOKEN", "segredo-que-nao-sai")
    get_settings.cache_clear()
    with pytest.raises(ServicoError, match="lista permitida"):
        resolver_credencial(SimpleNamespace(engine_url=None, workspace_id=None, token_ref="env:OPERATOR_TOKEN"))
    monkeypatch.setenv("SEIF_ENGINE_TOKEN", "do-motor")
    get_settings.cache_clear()
    env = resolver_credencial(SimpleNamespace(engine_url=None, workspace_id=None, token_ref="env:SEIF_ENGINE_TOKEN"))
    assert env["SEIF_ENGINE_TOKEN"] == "do-motor"
    get_settings.cache_clear()


# --------------------------------------------------------------------------- Host e Origin


def test_dns_rebinding_host_estranho_nao_chega_na_api(servidor):
    for host in ("evil.example", "evil.example:8000", "127.0.0.1.evil.example:8000", "127.0.0.1:9999", "10.0.0.5:8000",
                 "localhost:80", "", "127.0.0.1:8000@evil.example", "[::1"):
        resposta = servidor.get("/api/projeto", headers={"Host": host})
        assert resposta.status_code == 421, (host, resposta.status_code)
        assert resposta.json()["erro"]["codigo"] == "host_invalido"
    # nem com o token certo: o Host vem antes da autenticação
    resposta = servidor.get("/api/projeto/descritor", headers={"Host": "evil.example:8000", "X-Operator-Token": OPERADOR})
    assert resposta.status_code == 421
    # documentação e OpenAPI também
    assert servidor.get("/openapi.json", headers={"Host": "evil.example:8000"}).status_code == 421


def test_host_de_loopback_com_a_porta_do_bind_passa(servidor):
    for host in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000", "LOCALHOST:8000"):
        assert servidor.get("/api/projeto", headers={"Host": host}).status_code == 200, host


def test_a_porta_do_bind_vem_da_configuracao(servidor, monkeypatch):
    monkeypatch.setenv("LANGCHAIN_SEIF_API_PORTA", "9100")
    get_settings.cache_clear()
    assert servidor.get("/api/projeto", headers={"Host": "127.0.0.1:9100"}).status_code == 200
    assert servidor.get("/api/projeto", headers={"Host": "127.0.0.1:8000"}).status_code == 421


def test_hosts_configurados_so_valem_com_o_servidor_exposto(servidor, monkeypatch):
    monkeypatch.setenv("LANGCHAIN_SEIF_API_HOSTS_PERMITIDOS", '["studio.exemplo.test", "outro.exemplo.test:9443"]')
    get_settings.cache_clear()
    assert servidor.get("/api/projeto", headers={"Host": "studio.exemplo.test:8000"}).status_code == 421
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()
    operador = {"X-Operator-Token": OPERADOR}
    assert servidor.get("/api/projeto", headers={"Host": "studio.exemplo.test:8000", **operador}).status_code == 200
    assert servidor.get("/api/projeto", headers={"Host": "outro.exemplo.test:9443", **operador}).status_code == 200
    assert servidor.get("/api/projeto", headers={"Host": "outro.exemplo.test:8000", **operador}).status_code == 421
    assert servidor.get("/api/projeto", headers={"Host": "evil.example:8000", **operador}).status_code == 421


def test_origin_fora_da_allowlist_e_403_e_a_lista_e_vazia_por_padrao(servidor):
    assert get_settings().API_ORIGENS_PERMITIDAS == []
    for origem in ("http://evil.example", "http://127.0.0.1:8000", "null", "http://localhost:5173", ""):
        resposta = servidor.get("/api/projeto", headers={"Origin": origem})
        assert resposta.status_code == 403, origem
        assert resposta.json()["erro"]["codigo"] == "origem_invalida"
        assert "access-control-allow-origin" not in resposta.headers
    # escrita de uma página qualquer: recusada antes do token
    resposta = servidor.post("/api/categorias", json={"nome": "x", "super_grupo": "cli"},
                             headers={"Origin": "http://evil.example", "X-Operator-Token": OPERADOR})
    assert resposta.status_code == 403
    # sem Origin (curl, cliente de servidor) segue para a autenticação
    assert servidor.get("/api/projeto").status_code == 200


def test_sem_cors_aberto_e_com_origem_configurada_so_ela_recebe_cabecalho(servidor, monkeypatch):
    sem_origem = servidor.get("/api/projeto")
    assert "access-control-allow-origin" not in sem_origem.headers
    monkeypatch.setenv("LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS", '["http://127.0.0.1:5173/"]')
    get_settings.cache_clear()
    ok = servidor.get("/api/projeto", headers={"Origin": "http://127.0.0.1:5173"})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert ok.headers["vary"] == "Origin" and "access-control-allow-credentials" not in ok.headers
    assert servidor.get("/api/projeto", headers={"Origin": "http://127.0.0.1:5174"}).status_code == 403
    pre = servidor.options("/api/categorias", headers={"Origin": "http://127.0.0.1:5173",
                                                       "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert "X-Operator-Token" in pre.headers["access-control-allow-headers"]
    pre_ruim = servidor.options("/api/categorias", headers={"Origin": "http://evil.example",
                                                            "Access-Control-Request-Method": "POST"})
    assert pre_ruim.status_code == 403
    # a origem permitida continua precisando de token
    assert servidor.post("/api/categorias", json={"nome": "z", "super_grupo": "cli"},
                         headers={"Origin": "http://127.0.0.1:5173"}).status_code == 401


# --------------------------------------------------------------------------- papel observador


LEITURAS = ("/api/projeto/descritor", "/api/projeto/grafo", "/api/execucoes", "/api/execucoes/nenhuma")


@pytest.mark.parametrize("caminho", LEITURAS)
def test_leitura_nunca_aberta(servidor, caminho):
    assert servidor.get(caminho).status_code == 401
    assert servidor.get(caminho, headers={"X-Observer-Token": "errado"}).status_code == 401
    assert servidor.get(caminho, headers={"X-Operator-Token": "errado"}).status_code == 401
    for cabecalho, token in (("X-Consumer-Token", CONSUMIDOR), ("X-Approver-Token", servidor.token_aprovador)):
        resposta = servidor.get(caminho, headers={cabecalho: token})
        assert resposta.status_code == 403, (cabecalho, resposta.text)
        assert resposta.json()["erro"]["codigo"] == "PAPEL_INVALIDO"


@pytest.mark.parametrize("caminho", LEITURAS[:3])
def test_leitura_com_operador_ou_observador(servidor, caminho):
    assert servidor.get(caminho, headers={"X-Operator-Token": OPERADOR}).status_code == 200
    assert servidor.get(caminho, headers={"X-Observer-Token": OBSERVADOR}).status_code == 200


def test_observador_nao_escreve_e_nao_le_o_resto(servidor):
    observador = {"X-Observer-Token": OBSERVADOR}
    assert servidor.post("/api/categorias", json={"nome": "x", "super_grupo": "cli"}, headers=observador).status_code == 403
    assert servidor.post("/api/aprovacoes/1/decidir", json={"decisao": "aprovar"}, headers=observador).status_code == 403
    # o token de observador não vale como operador nas rotas do operador
    assert servidor.get("/api/perfis", headers=observador).status_code in (401, 403)


# --------------------------------------------------------------------------- observador e aprovações


def _aprovacao_pendente() -> int:
    import os

    from langchain_seif import aprovacoes as servico
    from langchain_seif.models import Chat

    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome=f"eq-{os.urandom(3).hex()}")
        sessao.add(equipe)
        sessao.flush()
        chat = Chat(equipe_id=equipe.id, objetivo="o", thread_id=os.urandom(16).hex(),
                    snapshot_digest="sha256:" + "0" * 64, snapshot={})
        sessao.add(chat)
        sessao.commit()
        return servico.solicitar(sessao, chat_id=chat.id, thread_id=chat.thread_id, call_id="c1",
                                 tool="gravar", args={"x": 1}).id


def test_observador_le_a_lista_e_o_item_de_aprovacoes(servidor):
    aprovacao_id = _aprovacao_pendente()
    observador = {"X-Observer-Token": OBSERVADOR}
    lista = servidor.get("/api/aprovacoes", headers=observador)
    assert lista.status_code == 200 and [a["id"] for a in lista.json()] == [aprovacao_id]
    item = servidor.get(f"/api/aprovacoes/{aprovacao_id}", headers=observador)
    assert item.status_code == 200 and item.json()["estado"] == "PENDENTE"
    assert servidor.get("/api/aprovacoes/9999", headers=observador).status_code == 404


@pytest.mark.parametrize("caminho", ["/api/aprovacoes", "/api/aprovacoes/1"])
def test_leitura_de_aprovacoes_nunca_aberta_nem_com_token_errado(servidor, caminho):
    assert servidor.get(caminho).status_code == 401
    assert servidor.get(caminho, headers={"X-Observer-Token": "errado"}).status_code == 401
    # o token do operador não vale nesta leitura (papéis separados)
    assert servidor.get(caminho, headers={"X-Operator-Token": OPERADOR}).status_code == 401


def test_leitura_de_aprovacoes_pelo_observador_segue_valendo_com_servidor_exposto(servidor, monkeypatch):
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()
    assert servidor.get("/api/aprovacoes", headers={"X-Observer-Token": OBSERVADOR}).status_code == 200
    assert servidor.get("/api/aprovacoes").status_code == 401


def test_observador_igual_ao_do_operador_nao_le_aprovacoes(servidor, monkeypatch):
    monkeypatch.setenv("OBSERVER_TOKEN", OPERADOR)
    get_settings.cache_clear()
    assert servidor.get("/api/aprovacoes", headers={"X-Observer-Token": OPERADOR}).status_code == 503


def test_observador_nunca_decide_aprovacao(servidor):
    aprovacao_id = _aprovacao_pendente()
    for decisao in ("aprovar", "recusar"):
        resposta = servidor.post(f"/api/aprovacoes/{aprovacao_id}/decidir", json={"decisao": decisao},
                                 headers={"X-Observer-Token": OBSERVADOR})
        assert resposta.status_code == 403, resposta.text
        assert resposta.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    # também no cabeçalho do aprovador e com o do operador/consumidor trocado
    for cabecalho in ("X-Approver-Token", "X-Operator-Token"):
        resposta = servidor.post(f"/api/aprovacoes/{aprovacao_id}/decidir", json={"decisao": "aprovar"},
                                 headers={cabecalho: OBSERVADOR})
        assert resposta.status_code == 403, (cabecalho, resposta.text)
    # nada mudou: segue pendente, e o aprovador de verdade ainda decide
    assert servidor.get(f"/api/aprovacoes/{aprovacao_id}",
                        headers={"X-Observer-Token": OBSERVADOR}).json()["estado"] == "PENDENTE"
    decidida = servidor.post(f"/api/aprovacoes/{aprovacao_id}/decidir", json={"decisao": "aprovar"},
                             headers={"X-Approver-Token": servidor.token_aprovador})
    assert decidida.status_code == 200 and decidida.json()["estado"] == "APROVADA"


def test_operations_dizem_que_o_observador_le_aprovacoes_e_nao_decide():
    from langchain_seif.operacoes import operacoes_declaradas as operacoes

    por_id = {o["id"]: o for o in operacoes()}
    assert "observer" in por_id["aprovacao.listar"]["roles"] and "observer" in por_id["aprovacao.ler"]["roles"]
    assert por_id["aprovacao.decidir"]["roles"] == ["approver"]


def test_observador_igual_a_outro_papel_e_configuracao_invalida(servidor, monkeypatch):
    monkeypatch.setenv("OBSERVER_TOKEN", OPERADOR)
    get_settings.cache_clear()
    assert servidor.get("/api/projeto/descritor", headers={"X-Observer-Token": OPERADOR}).status_code == 503
    from langchain_seif.security import validar_aprovadores_na_partida

    with pytest.raises(ValueError, match="OBSERVER_TOKEN e OPERATOR_TOKEN"):
        validar_aprovadores_na_partida()
    monkeypatch.setenv("OBSERVER_TOKEN", CONSUMIDOR)
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="OBSERVER_TOKEN e CONSUMER_TOKEN"):
        validar_aprovadores_na_partida()


def test_observador_igual_ao_de_aprovador_e_recusado(servidor, monkeypatch):
    monkeypatch.setenv("OBSERVER_TOKEN", servidor.token_aprovador)
    get_settings.cache_clear()
    from langchain_seif.security import validar_aprovadores_na_partida

    with pytest.raises(ValueError, match="Token de aprovador igual ao de observador"):
        validar_aprovadores_na_partida()


def test_sem_nenhum_token_configurado_a_leitura_e_503(projeto_isolado, monkeypatch):
    # Settings lê o .env relativo ao cwd; não deixe config local do checkout influenciar este teste.
    monkeypatch.chdir(projeto_isolado)
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    monkeypatch.delenv("OBSERVER_TOKEN", raising=False)
    get_settings.cache_clear()
    cliente = TestClient(app)
    assert cliente.get("/api/projeto/descritor").status_code == 503
    get_settings.cache_clear()


def test_servidor_exposto_leitura_do_observador_continua_valendo(servidor, monkeypatch):
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()
    assert servidor.get("/api/projeto/grafo", headers={"X-Observer-Token": OBSERVADOR}).status_code == 200
    # o catálogo segue só com o operador
    assert servidor.get("/api/categorias", headers={"X-Observer-Token": OBSERVADOR}).status_code == 401
    assert servidor.get("/api/categorias", headers={"X-Operator-Token": OPERADOR}).status_code == 200


@pytest.mark.parametrize(
    ("metodo", "caminho", "corpo"),
    [
        ("PUT", "/api/capacidades/perfil", {"schema": "SEIF-ROLE-CAPABILITIES-v1", "roles": []}),
        ("POST", "/api/capacidades/solicitacoes", {"action": "tool:shell.read", "reason": "ler"}),
    ],
)
def test_capacidades_operador_exige_operador(servidor, fake_seif, metodo, caminho, corpo):
    assert _chamar(servidor, metodo, caminho, corpo).status_code == 401
    for cabecalho, token in (
        ("X-Consumer-Token", CONSUMIDOR),
        ("X-Observer-Token", OBSERVADOR),
        ("X-Approver-Token", servidor.token_aprovador),
    ):
        resp = _chamar(servidor, metodo, caminho, corpo, **{cabecalho: token})
        assert resp.status_code == 403 and resp.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    ok = _chamar(servidor, metodo, caminho, corpo, **{"X-Operator-Token": OPERADOR})
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize(
    ("sufixo", "corpo"),
    [
        ("aprovar", {"decision": "decision-owner", "owner": "owner"}),
        ("recusar", {"owner": "owner", "reason": "fora do escopo"}),
    ],
)
def test_capacidades_decisao_exige_aprovador(servidor, fake_seif, monkeypatch, sufixo, corpo):
    monkeypatch.setenv("SEIF_ROLE", "implementer")
    monkeypatch.setenv("SEIF_START_SESSION_ID", "session-1")
    monkeypatch.setenv("SEIF_EXECUTOR_ID", "agent-1")
    criada = servidor.post(
        "/api/capacidades/solicitacoes",
        json={"action": "tool:shell.read", "reason": "ler"},
        headers={"X-Operator-Token": OPERADOR},
    )
    assert criada.status_code == 200, criada.text
    req_id = criada.json()["id"]
    caminho = f"/api/capacidades/solicitacoes/{req_id}/{sufixo}"

    assert servidor.post(caminho, json=corpo).status_code == 401
    for cabecalho, token in (
        ("X-Operator-Token", OPERADOR),
        ("X-Consumer-Token", CONSUMIDOR),
        ("X-Observer-Token", OBSERVADOR),
    ):
        resp = servidor.post(caminho, json=corpo, headers={cabecalho: token})
        assert resp.status_code == 403 and resp.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    ok = servidor.post(caminho, json=corpo, headers={"X-Approver-Token": servidor.token_aprovador})
    assert ok.status_code == 200, ok.text
