"""S22: aprovador com credencial própria, aprovação por ação, digest e consumo único.

A biblioteca (``aprovacoes``, ``aprovadores``) é testada sem FastAPI; depois a API, o fluxo do
chat (pausa, decisão, despacho) e os contratos do MCP. Nenhum token é fixo: os do aprovador
nascem em cada teste.
"""

from __future__ import annotations

import json
import os
import re
import stat
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from helpers_agente import Cenario, FakeChat, chamada, fim
from helpers_aprovacao import novo_aprovador
from langchain_core.messages import AIMessage
from sqlalchemy import select, update
from typer.testing import CliRunner

from langchain_seif import aprovacoes as ap
from langchain_seif import mcp_server
from langchain_seif.aceites import (
    ARQUIVO_APROVADORES,
    arquivos_pendentes,
    registrar_aceite,
    registrar_aceites_iniciais,
)
from langchain_seif.api import get_model_factory, get_provedores
from langchain_seif.api_aprovacoes import _relogio
from langchain_seif.aprovadores import (
    adicionar_aprovador,
    exigir_tokens_distintos,
    hash_token,
    ler_aprovadores,
    remover_aprovador,
)
from langchain_seif.auditoria import AuditoriaArquivo
from langchain_seif.cli import app as cli
from langchain_seif.config import get_settings
from langchain_seif.database import criar_sessao_local, get_db
from langchain_seif.main import app
from langchain_seif.models import Aprovacao, ChamadaTool, Chat, Equipe
from langchain_seif.security import validar_aprovadores_na_partida

OPERADOR, CONSUMIDOR = "token-operador-s22", "token-consumidor-s22"
T0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


class Relogio:
    """Relógio injetável: o teste decide que horas são."""

    def __init__(self, agora: datetime = T0):
        self.agora = agora

    def __call__(self) -> datetime:
        return self.agora

    def avancar(self, **delta: float) -> None:
        self.agora += timedelta(**delta)


def novo_chat(sessao) -> Chat:
    equipe = Equipe(nome=f"eq-{os.urandom(3).hex()}")
    sessao.add(equipe)
    sessao.flush()
    chat = Chat(equipe_id=equipe.id, objetivo="o", thread_id=os.urandom(16).hex(),
                snapshot_digest="sha256:" + "0" * 64, snapshot={})
    sessao.add(chat)
    sessao.commit()
    return chat


def pedir(sessao, chat, call_id="c1", tool="gravar", args=None, **kw):
    return ap.solicitar(sessao, chat_id=chat.id, thread_id=chat.thread_id, call_id=call_id, tool=tool,
                        args={"input": "x"} if args is None else args, **kw)


def conferir(sessao, chat, call_id="c1", tool="gravar", args=None, **kw):
    return ap.consumir(sessao, chat_id=chat.id, call_id=call_id, tool=tool,
                       args={"input": "x"} if args is None else args, **kw)


def codigo_de(chamada_falha) -> str:
    with pytest.raises(ap.ConferenciaRecusada) as erro:
        chamada_falha()
    return erro.value.codigo


# --------------------------------------------------------------------------- estados e transições


def test_estados_e_transicoes(sessao):
    chat = novo_chat(sessao)
    relogio = Relogio()
    a = pedir(sessao, chat, relogio=relogio)
    assert a.estado == ap.PENDENTE and a.aprovador_id is None and a.decidida_em is None
    assert a.expira_em - a.criada_em.replace(tzinfo=a.expira_em.tzinfo) == timedelta(hours=24)
    assert pedir(sessao, chat, relogio=relogio).id == a.id  # repetir o pedido não duplica

    assert codigo_de(lambda: conferir(sessao, chat, relogio=relogio)) == ap.AUSENTE  # pendente não executa
    decidida = ap.decidir(sessao, a.id, aprovador="ana", decisao="aprovar", motivo="ok", relogio=relogio)
    assert (decidida.estado, decidida.aprovador_id, decidida.motivo) == (ap.APROVADA, "ana", "ok")
    assert decidida.decidida_em is not None
    with pytest.raises(ap.AprovacaoJaDecidida):  # uma decisão por ação
        ap.decidir(sessao, a.id, aprovador="bia", decisao="recusar", relogio=relogio)

    consumida = conferir(sessao, chat, relogio=relogio)
    assert consumida.estado == ap.CONSUMIDA and consumida.consumida_em is not None
    assert codigo_de(lambda: conferir(sessao, chat, relogio=relogio)) == ap.AUSENTE  # só uma vez

    b = pedir(sessao, chat, call_id="c2", relogio=relogio)
    recusada = ap.decidir(sessao, b.id, aprovador="ana", decisao="recusar", motivo="não", relogio=relogio)
    assert recusada.estado == ap.RECUSADA
    assert codigo_de(lambda: conferir(sessao, chat, call_id="c2", relogio=relogio)) == ap.AUSENTE
    assert [x.estado for x in ap.listar(sessao, chat_id=chat.id)] == [ap.CONSUMIDA, ap.RECUSADA]
    assert [x.id for x in ap.listar(sessao, estado=ap.RECUSADA)] == [b.id]
    with pytest.raises(ap.AprovacaoInexistente):
        ap.obter(sessao, 9999)
    with pytest.raises(ap.DecisaoInvalida):
        ap.decidir(sessao, a.id, aprovador="ana", decisao="talvez")
    with pytest.raises(ap.DecisaoInvalida):
        ap.listar(sessao, estado="QUALQUER")


def test_payload_e_digest(sessao):
    chat = novo_chat(sessao)
    args = {"b": 2, "a": {"z": 1, "y": [1, 2]}, "api_key": "valor-da-chave", "nota": "sk-abcdefghijklmnop123"}
    a = pedir(sessao, chat, args=args)
    # payload completo, com segredos mascarados; o digest cobre os argumentos reais
    assert a.payload == {"args": {"b": 2, "a": {"z": 1, "y": [1, 2]}, "api_key": "[removido]",
                                  "nota": "[removido]"}}
    assert a.payload_digest == ap.digest_da_acao(chat.id, "c1", "gravar", args)
    base = ap.digest_da_acao(1, "c1", "t", {"a": 1, "b": 2})
    assert base == ap.digest_da_acao(1, "c1", "t", {"b": 2, "a": 1})  # JCS: ordem não importa
    assert len({base, ap.digest_da_acao(2, "c1", "t", {"a": 1, "b": 2}),
                ap.digest_da_acao(1, "c2", "t", {"a": 1, "b": 2}),
                ap.digest_da_acao(1, "c1", "u", {"a": 1, "b": 2}),
                ap.digest_da_acao(1, "c1", "t", {"a": 1, "b": 3})}) == 5
    assert base.startswith("sha256:") and ap.digest_da_acao(1, "c", "t", {"x": 1.5})  # float não quebra


def test_digest_diferente_recusa_e_nao_consome(sessao):
    chat = novo_chat(sessao)
    a = pedir(sessao, chat, args={"input": "valor aprovado"})
    ap.decidir(sessao, a.id, aprovador="ana", decisao="aprovar", payload_digest=a.payload_digest)
    assert codigo_de(lambda: conferir(sessao, chat, args={"input": "outro valor"})) == ap.DESATUALIZADA
    assert codigo_de(lambda: conferir(sessao, chat, tool="outra")) == ap.DESATUALIZADA
    assert ap.obter(sessao, a.id).estado == ap.APROVADA  # a tentativa divergente não gasta a aprovação
    assert conferir(sessao, chat, args={"input": "valor aprovado"}).estado == ap.CONSUMIDA
    # o aprovador também pode declarar o digest que viu
    b = pedir(sessao, chat, call_id="c2")
    with pytest.raises(ap.DigestDivergente):
        ap.decidir(sessao, b.id, aprovador="ana", decisao="aprovar", payload_digest="sha256:" + "a" * 64)
    assert ap.obter(sessao, b.id).estado == ap.PENDENTE


def test_expiracao_com_relogio_injetavel(sessao, monkeypatch):
    chat = novo_chat(sessao)
    relogio = Relogio()
    a = pedir(sessao, chat, relogio=relogio, ttl_horas=2)
    assert ap.obter(sessao, a.id, relogio=relogio).estado == ap.PENDENTE
    relogio.avancar(hours=2, seconds=1)
    assert ap.obter(sessao, a.id, relogio=relogio).estado == ap.EXPIRADA
    with pytest.raises(ap.AprovacaoVencida):
        ap.decidir(sessao, a.id, aprovador="ana", decisao="aprovar", relogio=relogio)

    # decidida a tempo, vencida antes do despacho: APROVACAO_EXPIRADA e não executa
    relogio = Relogio()
    b = pedir(sessao, chat, call_id="c2", relogio=relogio, ttl_horas=1)
    ap.decidir(sessao, b.id, aprovador="ana", decisao="aprovar", relogio=relogio)
    relogio.avancar(hours=1)
    assert codigo_de(lambda: conferir(sessao, chat, call_id="c2", relogio=relogio)) == ap.EXPIRADA_NO_DESPACHO
    assert ap.obter(sessao, b.id, relogio=relogio).estado == ap.EXPIRADA

    # o prazo padrão é de 24 h e vem de APROVACAO_TTL_HORAS
    monkeypatch.setenv("APROVACAO_TTL_HORAS", "3")
    get_settings.cache_clear()
    try:
        c = pedir(sessao, chat, call_id="c3", relogio=Relogio())
        assert c.expira_em.replace(tzinfo=UTC) - T0 == timedelta(hours=3)
    finally:
        monkeypatch.delenv("APROVACAO_TTL_HORAS")
        get_settings.cache_clear()
    # uma aprovação expirada permite novo pedido para a mesma chamada
    novo = pedir(sessao, chat, call_id="c2", relogio=Relogio(T0 + timedelta(days=2)))
    assert novo.id != b.id and novo.estado == ap.PENDENTE


def test_consumo_unico_com_duas_sessoes_ao_mesmo_tempo(sessao):
    chat = novo_chat(sessao)
    a = pedir(sessao, chat)
    chat_id, aprovacao_id = chat.id, a.id  # as threads não tocam nos objetos da sessão do teste
    ap.decidir(sessao, aprovacao_id, aprovador="ana", decisao="aprovar")
    largada = threading.Barrier(8)
    resultados: list[str] = []
    trava = threading.Lock()

    def tentar():
        with criar_sessao_local()() as propria:
            largada.wait()
            try:
                ap.consumir(propria, chat_id=chat_id, call_id="c1", tool="gravar", args={"input": "x"})
                saida = "consumida"
            except ap.ConferenciaRecusada as exc:
                saida = exc.codigo
        with trava:
            resultados.append(saida)

    fios = [threading.Thread(target=tentar) for _ in range(8)]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join()
    assert sorted(resultados) == ["APROVACAO_AUSENTE"] * 7 + ["consumida"]
    assert ap.obter(sessao, aprovacao_id).estado == ap.CONSUMIDA


def test_payload_truncado_e_recusado(sessao):
    chat = novo_chat(sessao)
    grande = pedir(sessao, chat, args={"input": "x" * (ap.LIMITE_PAYLOAD_BYTES + 10)})
    assert grande.truncado is True and grande.estado == ap.RECUSADA
    assert grande.payload.get("truncado") is True and "args" not in grande.payload
    assert grande.payload_digest == ap.digest_da_acao(chat.id, "c1", "gravar",
                                                      {"input": "x" * (ap.LIMITE_PAYLOAD_BYTES + 10)})
    with pytest.raises(ap.AprovacaoTruncada):  # aprovar texto truncado é proibido
        ap.decidir(sessao, grande.id, aprovador="ana", decisao="aprovar")
    with pytest.raises(ap.AprovacaoJaDecidida):
        ap.decidir(sessao, grande.id, aprovador="ana", decisao="recusar")
    assert codigo_de(lambda: conferir(sessao, chat, args={"input": "x" * (ap.LIMITE_PAYLOAD_BYTES + 10)})) == ap.AUSENTE
    # mesmo que a linha fosse reaberta à força, aprovar texto truncado continua proibido
    sessao.execute(update(Aprovacao).where(Aprovacao.id == grande.id).values(estado=ap.PENDENTE))
    sessao.commit()
    with pytest.raises(ap.AprovacaoTruncada):
        ap.decidir(sessao, grande.id, aprovador="ana", decisao="aprovar")
    limite = pedir(sessao, chat, call_id="c2", args={"input": "y" * 1000})
    assert limite.truncado is False and limite.estado == ap.PENDENTE


def test_auditoria_sem_payload_e_sem_token(sessao, tmp_path, projeto_isolado):
    chat = novo_chat(sessao)
    auditoria = AuditoriaArquivo(tmp_path / "auditoria.jsonl")
    segredo = "CONTEUDO-CONFIDENCIAL-DO-PAYLOAD"
    token = novo_aprovador(projeto_isolado, "ana")
    a = pedir(sessao, chat, args={"input": segredo}, auditoria=auditoria)
    ap.decidir(sessao, a.id, aprovador="ana", decisao="aprovar", auditoria=auditoria)
    conferir(sessao, chat, args={"input": segredo}, auditoria=auditoria)
    codigo_de(lambda: conferir(sessao, chat, args={"input": segredo}, auditoria=auditoria))
    b = pedir(sessao, chat, call_id="c2", args={"input": segredo}, auditoria=auditoria)
    ap.decidir(sessao, b.id, aprovador="ana", decisao="recusar", motivo=f"{segredo} {token}", auditoria=auditoria)

    bruto = (tmp_path / "auditoria.jsonl").read_text()
    assert segredo not in bruto and token not in bruto
    linhas = [json.loads(linha) for linha in bruto.splitlines()]
    assert [e["evento"] for e in linhas] == [
        "aprovacao.solicitada", "aprovacao.decidida", "aprovacao.consumida", "aprovacao.recusada",
        "aprovacao.solicitada", "aprovacao.decidida",
    ]
    consumida = linhas[2]
    assert consumida["estado"] == ap.CONSUMIDA and consumida["aprovador_id"] == "ana"
    assert consumida["payload_digest"] == a.payload_digest and consumida["aprovacao_id"] == a.id
    assert linhas[3]["codigo"] == ap.AUSENTE
    assert not [e for e in linhas if e.get("campos_descartados")]  # nenhum campo fora da lista permitida


# --------------------------------------------------------------------------- aprovadores.yaml


def test_aprovadores_yaml_guarda_so_o_hash_e_exige_aceite(sessao, projeto_isolado):
    token = adicionar_aprovador(projeto_isolado, sessao, "ana")
    arquivo = projeto_isolado / ARQUIVO_APROVADORES
    conteudo = arquivo.read_text()
    assert token not in conteudo and hash_token(token) in conteudo
    assert yaml.safe_load(conteudo) == [{"id": "ana", "token_sha256": hash_token(token)}]
    assert stat.S_IMODE(arquivo.stat().st_mode) == 0o600
    assert [p.name for p in projeto_isolado.glob(".aprovadores*")] == []  # sem temporário esquecido
    assert len(token) >= 43  # token_urlsafe(32)
    with pytest.raises(ValueError, match="já existe"):
        adicionar_aprovador(projeto_isolado, sessao, "ana")
    with pytest.raises(ValueError):
        adicionar_aprovador(projeto_isolado, sessao, "../fora")
    assert [a.id for a in ler_aprovadores(projeto_isolado, sessao)] == ["ana"]

    # editado por fora (outra ferramenta, um merge): pendente de aceite, o papel deixa de valer
    arquivo.write_text(conteudo + "- id: intruso\n  token_sha256: " + "b" * 64 + "\n")
    assert [p["arquivo"] for p in arquivos_pendentes(projeto_isolado, sessao)] == [ARQUIVO_APROVADORES]
    with pytest.raises(ValueError, match="pendente de aceite"):
        ler_aprovadores(projeto_isolado, sessao)
    with pytest.raises(ValueError, match="pendente de aceite"):
        adicionar_aprovador(projeto_isolado, sessao, "outro")
    registrar_aceite(projeto_isolado, [ARQUIVO_APROVADORES], quem="op", motivo="revisado", sessao=sessao)
    assert {a.id for a in ler_aprovadores(projeto_isolado, sessao)} == {"ana", "intruso"}

    remover_aprovador(projeto_isolado, sessao, "intruso")
    assert [a.id for a in ler_aprovadores(projeto_isolado, sessao)] == ["ana"]
    with pytest.raises(ValueError, match="não existe"):
        remover_aprovador(projeto_isolado, sessao, "intruso")


def test_aprovadores_yaml_novo_nao_entra_no_aceite_inicial(sessao, projeto_isolado):
    (projeto_isolado / ARQUIVO_APROVADORES).write_text("- id: ana\n  token_sha256: " + "c" * 64 + "\n")
    assert ARQUIVO_APROVADORES not in registrar_aceites_iniciais(projeto_isolado, sessao=sessao)
    assert [p["arquivo"] for p in arquivos_pendentes(projeto_isolado, sessao)] == [ARQUIVO_APROVADORES]
    with pytest.raises(ValueError, match="pendente"):
        ler_aprovadores(projeto_isolado, sessao)


def test_aprovadores_yaml_link_simbolico_e_recusado(sessao, projeto_isolado, tmp_path):
    externo = tmp_path / "fora.yaml"
    externo.write_text("[]\n")
    (projeto_isolado / ARQUIVO_APROVADORES).symlink_to(externo)
    with pytest.raises(ValueError, match="arquivo regular"):
        ler_aprovadores(projeto_isolado, sessao)


def test_token_de_aprovador_distinto_de_consumidor_e_operador(sessao, projeto_isolado, monkeypatch):
    token = adicionar_aprovador(projeto_isolado, sessao, "ana")
    aprovadores = ler_aprovadores(projeto_isolado, sessao)
    exigir_tokens_distintos(aprovadores, consumidor=CONSUMIDOR, operador=OPERADOR)
    with pytest.raises(ValueError, match="consumidor"):
        exigir_tokens_distintos(aprovadores, consumidor=token, operador=OPERADOR)
    with pytest.raises(ValueError, match="operador"):
        exigir_tokens_distintos(aprovadores, consumidor=CONSUMIDOR, operador=token)

    # na partida do servidor
    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    get_settings.cache_clear()
    try:
        validar_aprovadores_na_partida()
        monkeypatch.setenv("CONSUMER_TOKEN", token)
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="consumidor"):
            validar_aprovadores_na_partida()
        monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
        monkeypatch.setenv("OPERATOR_TOKEN", token)
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="operador"):
            validar_aprovadores_na_partida()
    finally:
        get_settings.cache_clear()


def test_cli_projeto_aprovador(projeto_isolado, monkeypatch):
    # o .env do cwd não pode fornecer OPERATOR_TOKEN a este teste
    monkeypatch.chdir(projeto_isolado.parent)
    monkeypatch.setenv("LANGCHAIN_SEIF_PROJETO", str(projeto_isolado))
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    get_settings.cache_clear()
    corredor = CliRunner()
    sem_operador = corredor.invoke(cli, ["projeto", "aprovador", "adicionar", "ana"])
    assert sem_operador.exit_code != 0 and not (projeto_isolado / ARQUIVO_APROVADORES).exists()

    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    get_settings.cache_clear()
    criado = corredor.invoke(cli, ["projeto", "aprovador", "adicionar", "ana"])
    assert criado.exit_code == 0, criado.output
    dados = json.loads(criado.output)
    assert dados["id"] == "ana" and hash_token(dados["token"]) in (projeto_isolado / ARQUIVO_APROVADORES).read_text()
    listado = corredor.invoke(cli, ["projeto", "aprovador", "listar"])
    assert json.loads(listado.output) == {"aprovadores": ["ana"]}
    assert dados["token"] not in listado.output and hash_token(dados["token"]) not in listado.output
    assert corredor.invoke(cli, ["projeto", "aprovador", "adicionar", "ana"]).exit_code != 0
    removido = corredor.invoke(cli, ["projeto", "aprovador", "remover", "ana"])
    assert removido.exit_code == 0 and json.loads(corredor.invoke(
        cli, ["projeto", "aprovador", "listar"]).output) == {"aprovadores": []}
    get_settings.cache_clear()


# --------------------------------------------------------------------------- API e fluxo do chat


@pytest.fixture
def roteiros():
    return {}


@pytest.fixture
def api(projeto_isolado, monkeypatch, roteiros):
    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    get_settings.cache_clear()
    token = novo_aprovador(projeto_isolado, "ana")
    iteradores: dict[str, object] = {}

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    def fabrica():
        def criar(agente):
            if agente.nome not in iteradores:
                iteradores[agente.nome] = iter(roteiros.get(agente.nome, [fim("ok")]))
            return FakeChat(messages=iteradores[agente.nome])

        return criar

    app.dependency_overrides[get_db] = sessao_do_projeto
    app.dependency_overrides[get_model_factory] = fabrica
    cliente = TestClient(app)
    cliente.token_aprovador = token  # type: ignore[attr-defined]
    cliente.raiz = projeto_isolado  # type: ignore[attr-defined]
    try:
        yield cliente
    finally:
        for chave in (get_db, get_model_factory, get_provedores, _relogio):
            app.dependency_overrides.pop(chave, None)
        get_settings.cache_clear()


def cons(**extra):
    return {"X-Consumer-Token": CONSUMIDOR, **extra}


def op(**extra):
    return {"X-Operator-Token": OPERADOR, **extra}


def apr(api, **extra):
    return {"X-Approver-Token": api.token_aprovador, **extra}


def cenario(sessao, roteiro, roteiros, **tools):
    c = Cenario(sessao)
    c.tool("gravar", efeito="write")
    for nome in tools:
        c.tool(nome, efeito="write")
    sessao.commit()
    roteiros["agente"] = roteiro
    app.dependency_overrides[get_provedores] = c.provedores
    return c


def abrir_e_pausar(api, c, texto="grave"):
    chat = api.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"}, headers=cons()).json()
    resposta = api.post(f"/api/chats/{chat['id']}/mensagens", json={"texto": texto}, headers=cons())
    assert resposta.status_code == 200, resposta.text
    pendencia = resposta.json()["eventos"][-1]
    assert pendencia["tipo"] == "aguardando"
    return chat, pendencia["dados"]


def decidir(api, aprovacao_id, decisao="aprovar", **extra):
    return api.post(f"/api/aprovacoes/{aprovacao_id}/decidir", json={"decisao": decisao, **extra},
                    headers=apr(api))


def auditoria(raiz: Path) -> list[dict]:
    arquivo = raiz / ".langchain-seif" / "auditoria.jsonl"
    return [json.loads(x) for x in arquivo.read_text().splitlines()] if arquivo.exists() else []


def test_consumidor_e_operador_nao_decidem(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1"), fim("feito")], roteiros)
    _chat, pendencia = abrir_e_pausar(api, c)
    aprovacao_id = pendencia["acoes"][0]["aprovacao_id"]
    corpo = {"decisao": "aprovar"}
    url = f"/api/aprovacoes/{aprovacao_id}/decidir"

    como_consumidor = api.post(url, json=corpo, headers=cons())
    assert como_consumidor.status_code == 403 and como_consumidor.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    como_operador = api.post(url, json=corpo, headers=op())
    assert como_operador.status_code == 403 and como_operador.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    # o token de consumidor no cabeçalho do aprovador também não passa
    trocado = api.post(url, json=corpo, headers={"X-Approver-Token": CONSUMIDOR})
    assert trocado.status_code == 403
    assert api.post(url, json=corpo, headers={"X-Approver-Token": OPERADOR}).status_code == 403
    assert api.post(url, json=corpo).status_code == 401
    assert api.post(url, json=corpo, headers={"X-Approver-Token": "qualquer"}).status_code == 401
    assert c.despachos["gravar"] == 0
    assert api.get(f"/api/aprovacoes/{aprovacao_id}", headers=cons()).json()["estado"] == "PENDENTE"

    eventos = [e for e in auditoria(api.raiz) if e["evento"] == "aprovacao.autoaprovacao_recusada"]
    assert len(eventos) == 2 and {e["aprovacao_id"] for e in eventos} == {aprovacao_id}  # consumidor 2 vezes
    assert all(e["estado"] == "PENDENTE" and e["aprovador_id"] is None for e in eventos)
    assert CONSUMIDOR not in json.dumps(auditoria(api.raiz))

    ok = decidir(api, aprovacao_id)
    assert ok.status_code == 200 and ok.json()["estado"] == "APROVADA" and ok.json()["aprovador_id"] == "ana"
    assert decidir(api, aprovacao_id, "recusar").status_code == 409  # uma decisão por ação


def test_leitura_de_aprovacoes_aceita_consumidor_ou_aprovador(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1", input="conteudo completo"), fim("feito")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    aprovacao_id = pendencia["acoes"][0]["aprovacao_id"]
    for cabecalhos in (cons(), apr(api)):
        lista = api.get(f"/api/aprovacoes?chat_id={chat['id']}&estado=PENDENTE", headers=cabecalhos)
        assert lista.status_code == 200 and [a["id"] for a in lista.json()] == [aprovacao_id]
        assert "payload" not in lista.json()[0]
        um = api.get(f"/api/aprovacoes/{aprovacao_id}", headers=cabecalhos).json()
        assert um["payload"] == {"args": {"input": "conteudo completo"}}
        assert um["tool"] == "gravar" and um["call_id"] == "w1" and um["chat_id"] == chat["id"]
        assert um["payload_digest"].startswith("sha256:")
    assert api.get(f"/api/aprovacoes?chat_id={chat['id']}&estado=APROVADA", headers=cons()).json() == []
    assert api.get("/api/aprovacoes?estado=XYZ", headers=cons()).status_code == 422
    assert api.get("/api/aprovacoes").status_code == 401
    assert api.get("/api/aprovacoes", headers=op()).status_code == 401  # operador não lê por esta rota
    assert api.get("/api/aprovacoes/999", headers=cons()).status_code == 404
    assert pendencia["acoes"][0]["call_id"] == "w1" and pendencia["acoes"][0]["truncado"] is False


def test_retomar_com_pendentes_da_409_e_so_despacha_o_decidido(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1"), fim("gravado")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    aprovacao_id = pendencia["acoes"][0]["aprovacao_id"]
    url = f"/api/chats/{chat['id']}/retomar"
    pendente = api.post(url, json={}, headers=cons())
    assert pendente.status_code == 409
    assert pendente.json()["erro"]["codigo"] == "APROVACAO_PENDENTE"
    assert pendente.json()["erro"]["aprovacoes"] == [aprovacao_id]
    # o consumidor não decide pela retomada, com qualquer valor
    for corpo in ({"decisao": "approve"}, {"decisao": "reject", "mensagem": "não"}):
        negada = api.post(url, json=corpo, headers=cons())
        assert negada.status_code == 403 and negada.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    assert c.despachos["gravar"] == 0
    assert decidir(api, aprovacao_id).status_code == 200
    retomada = api.post(url, json={}, headers=cons())
    assert retomada.status_code == 200, retomada.text
    assert c.despachos["gravar"] == 1
    assert [e["tipo"] for e in retomada.json()["eventos"]] == ["mensagem", "fim"]
    assert api.get(f"/api/aprovacoes/{aprovacao_id}", headers=cons()).json()["estado"] == "CONSUMIDA"
    auditados = [e["evento"] for e in auditoria(api.raiz) if e["evento"].startswith("aprovacao.")
                 and e["evento"] != "aprovacao.autoaprovacao_recusada"]
    assert auditados == ["aprovacao.solicitada", "aprovacao.decidida", "aprovacao.consumida"]


def test_varias_acoes_todas_aparecem_e_cada_uma_tem_a_sua_decisao(api, sessao, roteiros):
    pedido_duplo = AIMessage(content="", tool_calls=[
        {"name": "gravar", "args": {"input": "primeira"}, "id": "w1"},
        {"name": "gravar", "args": {"input": "segunda"}, "id": "w2"},
    ])
    c = cenario(sessao, [pedido_duplo, fim("fim")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    acoes = pendencia["acoes"]
    assert [a["call_id"] for a in acoes] == ["w1", "w2"]  # nenhuma fica de fora
    primeira, segunda = (a["aprovacao_id"] for a in acoes)
    url = f"/api/chats/{chat['id']}/retomar"
    assert api.post(url, json={}, headers=cons()).json()["erro"]["aprovacoes"] == [primeira, segunda]
    decidir(api, primeira)
    assert api.post(url, json={}, headers=cons()).json()["erro"]["aprovacoes"] == [segunda]  # só a que falta
    decidir(api, segunda, "recusar", motivo="só a primeira")
    final = api.post(url, json={}, headers=cons())
    assert final.status_code == 200, final.text
    assert c.despachos["gravar"] == 1  # a recusada não executou
    estados = {a["call_id"]: a["estado"] for a in api.get(f"/api/aprovacoes?chat_id={chat['id']}", headers=cons()).json()}
    assert estados == {"w1": "CONSUMIDA", "w2": "RECUSADA"}


def test_recusada_volta_ao_agente_como_recusa(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1"), fim("não gravei")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    decidir(api, pendencia["acoes"][0]["aprovacao_id"], "recusar", motivo="fora do horário")
    retomada = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert retomada.status_code == 200 and c.despachos["gravar"] == 0
    assert [e["tipo"] for e in retomada.json()["eventos"]] == ["mensagem", "fim"]
    visto = api.get(f"/api/chats/{chat['id']}/eventos", headers=cons()).text
    assert "não gravei" in visto


def test_despacho_com_digest_diferente_nao_executa_e_registra_falha(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1", input="o que foi aprovado"), fim("fim")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    aprovacao_id = pendencia["acoes"][0]["aprovacao_id"]
    decidir(api, aprovacao_id)
    # alguém troca o que foi aprovado depois da decisão (digest de outra ação)
    with criar_sessao_local()() as s:
        s.execute(update(Aprovacao).where(Aprovacao.id == aprovacao_id).values(
            payload_digest=ap.digest_da_acao(chat["id"], "w1", "gravar", {"input": "outra coisa"})))
        s.commit()
    retomada = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert retomada.status_code == 200, retomada.text
    assert c.despachos["gravar"] == 0
    with criar_sessao_local()() as s:
        registro = s.scalar(select(ChamadaTool).where(ChamadaTool.call_id == "w1"))
        assert (registro.estado, registro.codigo) == ("falhou", "APROVACAO_DESATUALIZADA")
        assert s.get(Aprovacao, aprovacao_id).estado == "APROVADA"  # não foi gasta
    recusas = [e for e in auditoria(api.raiz) if e["evento"] == "aprovacao.recusada"]
    assert recusas and recusas[-1]["codigo"] == "APROVACAO_DESATUALIZADA"


def test_despacho_expirado_nao_executa_e_registra_falha(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1"), fim("fim")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    aprovacao_id = pendencia["acoes"][0]["aprovacao_id"]
    assert decidir(api, aprovacao_id).status_code == 200
    with criar_sessao_local()() as s:  # a validade acaba antes do despacho
        s.execute(update(Aprovacao).where(Aprovacao.id == aprovacao_id).values(
            expira_em=datetime.now(UTC) - timedelta(seconds=1)))
        s.commit()
    retomada = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert retomada.status_code == 200 and c.despachos["gravar"] == 0
    with criar_sessao_local()() as s:
        registro = s.scalar(select(ChamadaTool).where(ChamadaTool.call_id == "w1"))
        assert (registro.estado, registro.codigo) == ("falhou", "APROVACAO_EXPIRADA")


def test_despacho_de_aprovacao_ja_consumida_nao_executa(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w9"), fim("fim")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    aprovacao_id = pendencia["acoes"][0]["aprovacao_id"]
    assert decidir(api, aprovacao_id).status_code == 200
    with criar_sessao_local()() as s:  # outra sessão já gastou a aprovação
        s.execute(update(Aprovacao).where(Aprovacao.id == aprovacao_id).values(estado="CONSUMIDA"))
        s.commit()
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons()).status_code == 200
    assert c.despachos["gravar"] == 0
    with criar_sessao_local()() as s:
        registro = s.scalar(select(ChamadaTool).where(ChamadaTool.call_id == "w9"))
        assert (registro.estado, registro.codigo) == ("falhou", "APROVACAO_AUSENTE")


def test_argumentos_longos_aparecem_inteiros_na_aprovacao(api, sessao, roteiros):
    texto = "linha de conteudo " * 400  # 7.200 caracteres, acima da prévia de 2.000
    c = cenario(sessao, [chamada("gravar", "w1", input=texto), fim("fim")], roteiros)
    _chat, pendencia = abrir_e_pausar(api, c)
    acao = pendencia["acoes"][0]
    assert acao["truncado"] is True and len(acao["args"]) == 2000  # a prévia é só prévia
    completo = api.get(f"/api/aprovacoes/{acao['aprovacao_id']}", headers=apr(api)).json()
    assert completo["payload"]["args"]["input"] == texto and completo["truncado"] is False


def test_payload_acima_de_64kb_nasce_recusado_e_nao_executa(api, sessao, roteiros):
    enorme = "z" * (ap.LIMITE_PAYLOAD_BYTES + 1)
    c = cenario(sessao, [chamada("gravar", "w1", input=enorme), fim("recusado")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    acao = pendencia["acoes"][0]
    lido = api.get(f"/api/aprovacoes/{acao['aprovacao_id']}", headers=cons()).json()
    assert lido["truncado"] is True and lido["estado"] == "RECUSADA" and "z" * 100 not in json.dumps(lido)
    assert decidir(api, acao["aprovacao_id"]).status_code == 422  # APROVACAO_TRUNCADA
    retomada = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert retomada.status_code == 200 and c.despachos["gravar"] == 0


def test_chat_pausado_antes_da_s22_gera_novas_pendentes_e_da_409(api, sessao, roteiros):
    c = cenario(sessao, [chamada("gravar", "w1", input="legado"), fim("fim")], roteiros)
    chat, _pendencia = abrir_e_pausar(api, c)
    # simula o estado antigo: o evento não conhece aprovações e a tabela está vazia
    with criar_sessao_local()() as s:
        from langchain_seif.models import ChatEvento

        evento = s.scalar(select(ChatEvento).where(ChatEvento.chat_id == chat["id"],
                                                    ChatEvento.tipo == "aguardando"))
        evento.dados = {"tipo": "aprovar_escrita", "acoes": [{"tool": "gravar", "args": "{'input': 'legado'}"}]}
        s.query(Aprovacao).delete()
        s.commit()
    retomada = api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons())
    assert retomada.status_code == 409 and retomada.json()["erro"]["codigo"] == "APROVACAO_PENDENTE"
    novos = retomada.json()["erro"]["aprovacoes"]
    assert len(novos) == 1 and c.despachos["gravar"] == 0  # nunca aprova sozinho
    lida = api.get(f"/api/aprovacoes/{novos[0]}", headers=cons()).json()
    assert lida["estado"] == "PENDENTE" and lida["call_id"] == "w1" and lida["payload"]["args"] == {"input": "legado"}
    # repetir a retomada não cria outra aprovação: a nova pendência já aponta para a existente
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons()).json()["erro"]["aprovacoes"] == novos
    decidir(api, novos[0])
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons()).status_code == 200
    assert c.despachos["gravar"] == 1


def test_interrupt_sem_call_id_usa_a_chamada_do_modelo(api, sessao, roteiros, monkeypatch):
    """Pausa gravada por versão anterior: o ``call_id`` vem do subgrafo pausado."""
    from langchain.agents.middleware import HumanInTheLoopMiddleware

    from langchain_seif.graph import _HitlObservado

    monkeypatch.setattr(_HitlObservado, "_create_action_and_config",
                        HumanInTheLoopMiddleware._create_action_and_config)
    c = cenario(sessao, [chamada("gravar", "call-do-modelo", input="v"), fim("fim")], roteiros)
    chat, pendencia = abrir_e_pausar(api, c)
    assert pendencia["acoes"][0]["call_id"] == "call-do-modelo"
    decidir(api, pendencia["acoes"][0]["aprovacao_id"])
    assert api.post(f"/api/chats/{chat['id']}/retomar", json={}, headers=cons()).status_code == 200
    assert c.despachos["gravar"] == 1


def test_aprovadores_pendentes_de_aceite_tiram_o_papel(api, sessao, roteiros, projeto_isolado):
    c = cenario(sessao, [chamada("gravar", "w1"), fim("fim")], roteiros)
    _chat, pendencia = abrir_e_pausar(api, c)
    arquivo = projeto_isolado / ARQUIVO_APROVADORES
    arquivo.write_text(arquivo.read_text() + "- id: intruso\n  token_sha256: " + "d" * 64 + "\n")
    resposta = decidir(api, pendencia["acoes"][0]["aprovacao_id"])
    assert resposta.status_code == 503 and resposta.json()["erro"]["codigo"] == "configuracao_invalida"


def test_token_de_aprovador_igual_ao_de_consumidor_e_config_invalida(api, sessao, roteiros, monkeypatch):
    c = cenario(sessao, [chamada("gravar", "w1"), fim("fim")], roteiros)
    _chat, pendencia = abrir_e_pausar(api, c)
    monkeypatch.setenv("CONSUMER_TOKEN", api.token_aprovador)
    get_settings.cache_clear()
    resposta = api.post(f"/api/aprovacoes/{pendencia['acoes'][0]['aprovacao_id']}/decidir",
                        json={"decisao": "aprovar"}, headers=apr(api))
    assert resposta.status_code == 503 and resposta.json()["erro"]["codigo"] == "configuracao_invalida"


def test_conferencia_do_passo_de_fluxo_nao_executa_sem_aprovacao():
    """O passo ``write`` de um fluxo usa a mesma conferência: sem consumo autorizado, a tool não roda."""
    from langchain_core.tools import StructuredTool
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    from langchain_seif.fluxo import Fluxo
    from langchain_seif.fluxo_runtime import AlvoTool, AmbienteFluxo, compilar_fluxo

    chamadas: list[str] = []
    tool = StructuredTool.from_function(lambda input="": chamadas.append(input) or "ok", name="gravar",
                                        description="grava")

    class Comando:
        efeito = "write"
        input_schema = ("x",)

    class Conferencia:
        def __init__(self, codigo):
            self.codigo, self.pedidos = codigo, []

        def conferir(self, tool, call_id, args):
            self.pedidos.append((tool, call_id, args))
            return self.codigo

    fluxo = Fluxo.model_validate({"id": "f", "passos": [
        {"id": "g", "tipo": "tool", "tool": "gravar", "entrada": {"input": "v"}}]})
    for codigo, esperado in ((None, ["v"]), ("APROVACAO_AUSENTE", [])):
        chamadas.clear()
        conferencia = Conferencia(codigo)
        ambiente = AmbienteFluxo(raiz=Path("."), chave="resultados", aprovacoes=conferencia,
                                 resolver=lambda _p: AlvoTool(tool=tool, comando=Comando()))
        grafo = compilar_fluxo(fluxo, ambiente)
        from langgraph.graph import START, StateGraph

        from langchain_seif.estado import GrafoState

        externo = StateGraph(GrafoState)
        externo.add_node("fluxo", grafo)
        externo.add_edge(START, "fluxo")
        compilado = externo.compile(checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "t"}}
        pausa = compilado.invoke({"inputs": {"workspace": "."}}, config)
        pedido = pausa["__interrupt__"][0].value
        assert pedido["tipo"] == "aprovar_escrita" and pedido["call_id"]
        compilado.invoke(Command(resume={"decisions": [{"type": "approve"}]}), config)
        assert chamadas == esperado
        assert conferencia.pedidos == [("gravar", pedido["call_id"], {"input": "v"})]


# --------------------------------------------------------------------------- MCP e agente


def test_mcp_nao_expoe_nenhuma_decisao_de_aprovacao():
    tools = mcp_server.criar_servidor(transporte="stdio")
    import asyncio

    nomes = {t.name for t in asyncio.run(tools.list_tools())}
    assert nomes == mcp_server.FERRAMENTAS_PERMITIDAS
    assert not [n for n in nomes if re.search(r"aprov|decid|consum|recus", n)]
    fonte = Path(mcp_server.__file__).read_text(encoding="utf-8")
    assert "langchain_seif.aprovacoes" not in fonte and "langchain_seif.aprovadores" not in fonte
    assert "decidir" not in fonte


def test_agente_nao_tem_tool_para_decidir(sessao):
    from langchain_seif.graph import construir_agente

    c = Cenario(sessao)
    c.tool("gravar", efeito="write")
    sessao.commit()
    agente = construir_agente(c.agente.id, "o", sessao=sessao, model_factory=lambda _a: FakeChat(messages=iter([fim()])),
                              provedores=c.provedores())
    assert not [t for t in agente.tools if re.search(r"aprov|decid", t)]
    assert "gravar" in agente.tools
