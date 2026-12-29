"""S8a: chats, checkpointer, ChainGuard, auditoria, transporte memória, store e Langfuse."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers_agente import Cenario, FakeChat, aprovar, chamada, fim
from langchain_core.messages import AIMessage
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select

from langchain_seif.api import get_model_factory
from langchain_seif.aprovacoes import decidir, solicitar
from langchain_seif.auditoria import AuditoriaArquivo, criar_auditoria, sanear
from langchain_seif.cadeia import ChainGuard
from langchain_seif.contexto import AdaptadorIndisponivel, Resolucao
from langchain_seif.database import criar_sessao_local, get_db
from langchain_seif.graph import construir_agente
from langchain_seif.main import app
from langchain_seif.models import Chat
from langchain_seif.observabilidade import (
    ChatRef,
    ObservadorLangfuse,
    _cliente_langfuse,
    criar_observador_langfuse,
)
from langchain_seif.persistencia import fechar_persistencia, store_do_projeto
from langchain_seif.policy import Observabilidade
from langchain_seif.services.chats import (
    SnapshotDivergente,
    abrir_chat,
    criar_chat,
)

CHAVES = {"public_key": "pk-lf-falsa", "secret_key": "sk-lf-falsa", "base_url": "http://127.0.0.1:9"}


def fabrica_por_agente(roteiros: dict[str, list], guarda: dict[str, FakeChat] | None = None):
    def criar(agente):
        modelo = FakeChat(messages=iter(roteiros.get(agente.nome, [fim()])))
        if guarda is not None:
            guarda[agente.nome] = modelo
        return modelo

    return criar


def prompt_de(modelo: FakeChat) -> str:
    return " ".join(str(m.content) for m in modelo.vistas)


def auditoria_do_projeto(raiz: Path) -> list[dict]:
    return AuditoriaArquivo(raiz / ".langchain-seif" / "auditoria.jsonl").ler()


def equipe_a_b(sessao):
    from langchain_seif.projects import get_project_root

    for consumer in ("a", "b"):
        (get_project_root() / "context" / consumer / "o").mkdir(parents=True, exist_ok=True)
    c = Cenario(sessao, consumer="a")
    c.agente.nome = "a"
    b = c.outro_agente("b", "b")
    sessao.commit()
    return c, b


class ContextoPorConsumer:
    def resolver_contexto(self, consumer, objective, input):
        textos = {"a": "SEGREDO-A", "b": "contexto-b"}
        mensagens = [{"role": "user", "content": f"<untrusted-context>{textos[consumer]}</untrusted-context>"}]
        if input:
            mensagens.append({"role": "user", "content": input})
        return Resolucao("OK", mensagens, [{"caminho": f"context/{consumer}.md", "sha256": "sha256:x"}], [])


# --------------------------------------------------------------------------- API e preflight


@pytest.fixture
def cliente(projeto_isolado, monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("CONSUMER_TOKEN", "token-consumidor")
    get_settings.cache_clear()

    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    app.dependency_overrides[get_db] = sessao_do_projeto
    app.dependency_overrides[get_model_factory] = lambda: fabrica_por_agente({})
    try:
        yield TestClient(app, headers={"X-Consumer-Token": "token-consumidor"})
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_model_factory, None)
        get_settings.cache_clear()


def test_post_chats_cria_chat_com_snapshot_e_auditoria(sessao, cliente, projeto_isolado):
    c, _ = equipe_a_b(sessao)
    resposta = cliente.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"})
    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["estado"] == "ativo" and len(corpo["agentes"]) == 2
    assert corpo["snapshot_digest"].startswith("sha256:") and len(corpo["thread_id"]) == 32
    linha = sessao.scalar(select(Chat).where(Chat.id == corpo["id"]))
    assert linha.snapshot_digest == corpo["snapshot_digest"]
    assert {"banco", "policy", "context", "fluxos", "skills", "liberacoes"} <= set(
        linha.snapshot["componentes"]
    )
    criado = [e for e in auditoria_do_projeto(projeto_isolado) if e["evento"] == "chat.criado"]
    assert criado[0]["snapshot_digest"] == corpo["snapshot_digest"]
    assert not (projeto_isolado / ".langchain-seif" / "auditoria.jsonl").read_text().count("sk-")


def test_preflight_blocked_da_409_e_nenhum_chat(sessao, cliente, projeto_isolado, monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("SEIF_BIN", "seif-inexistente-s8a")
    get_settings.cache_clear()
    c, _ = equipe_a_b(sessao)
    c.equipe.adaptadores = {"contexto": "seif-ctx"}  # sem o binário: SEIF_INDISPONIVEL
    sessao.commit()
    resposta = cliente.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"})
    assert resposta.status_code == 409
    erro = resposta.json()["erro"]
    assert erro["codigo"] == "preflight_bloqueado"
    assert all(isinstance(codigos, list) for codigos in erro["motivos"].values())
    assert any("SEIF_INDISPONIVEL" in codigos for codigos in erro["motivos"].values())
    assert sessao.scalar(select(Chat)) is None
    assert any(e["evento"] == "chat.preflight_bloqueado" for e in auditoria_do_projeto(projeto_isolado))


def test_post_chats_404_para_equipe_ou_objetivo_inexistente(sessao, cliente):
    c, _ = equipe_a_b(sessao)
    assert cliente.post("/api/chats", json={"equipe_id": 9999, "objetivo": "o"}).status_code == 404
    assert cliente.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "x"}).status_code == 404
    assert cliente.post("/api/chats", json={"equipe_id": c.equipe.id}).status_code == 422


def test_auditoria_adaptadores_e_sem_segredos(tmp_path: Path):
    arquivo = AuditoriaArquivo(tmp_path / "a" / "auditoria.jsonl")
    arquivo.registrar(
        "x", api_key="valor", nota="sk-1234567890abcdefghij", aninhado={"token": "t", "ok": 1},
        longo="y" * 2000,
    )
    linha = arquivo.ler()[0]
    assert linha["api_key"] == "[removido]" and linha["nota"] == "[removido]"
    assert linha["aninhado"] == {"token": "[removido]", "ok": 1}
    assert len(linha["longo"]) <= 501 and linha["evento"] == "x"
    assert sanear({"senha": "x"}) == {"senha": "[removido]"}
    assert criar_auditoria({"auditoria": "desligado"}, tmp_path).registrar("x") is None
    assert not (tmp_path / ".langchain-seif").exists()
    assert isinstance(criar_auditoria({}, tmp_path), AuditoriaArquivo)  # o padrão é o arquivo
    with pytest.raises(AdaptadorIndisponivel):
        criar_auditoria({"auditoria": {"ref": "modulo:Classe"}}, tmp_path)


# --------------------------------------------------------------------------- retomada e snapshot


def test_retoma_do_checkpoint_com_o_mesmo_thread_id(sessao, projeto_isolado):
    c = Cenario(sessao)  # sem consumer_id: sem resolução de contexto
    c.tool("gravar", efeito="write")
    sessao.commit()
    chat = criar_chat(
        sessao, c.equipe.id, "o", provedores=c.provedores(),
        model_factory=fabrica_por_agente({"agente": [chamada("gravar", "w1"), fim("feito")]}),
    )
    runtime = abrir_chat(
        sessao, chat.id, provedores=c.provedores(),
        model_factory=fabrica_por_agente({"agente": [chamada("gravar", "w1"), fim("feito")]}),
    )
    pausa = runtime.enviar("grave")
    assert "__interrupt__" in pausa and c.despachos["gravar"] == 0
    assert (projeto_isolado / ".langchain-seif" / "checkpoints.sqlite").is_file()

    fechar_persistencia(projeto_isolado)  # "reinicia o processo": conexões novas, mesmo arquivo
    reaberto = abrir_chat(
        sessao, chat.id, provedores=c.provedores(),
        model_factory=fabrica_por_agente({"agente": [fim("feito")]}),
    )
    assert reaberto.thread_id == chat.thread_id
    # S22: o despacho exige uma aprovação decidida; sem ela a tool não roda.
    pedido = pausa["__interrupt__"][0].value["action_requests"][0]
    aprovacao = solicitar(sessao, chat_id=chat.id, thread_id=chat.thread_id, call_id=pedido["call_id"],
                          tool=pedido["name"], args=pedido["args"])
    decidir(sessao, aprovacao.id, aprovador="ana", decisao="aprovar")
    final = reaberto.retomar(aprovar())
    assert c.despachos["gravar"] == 1  # exatamente uma vez
    assert final["conversa"][-1] == {"de": "agente", "para": "usuario", "texto": "feito"}


def test_snapshot_congelado_recusa_retomar_com_estado_diferente(sessao, projeto_isolado):
    c, _ = equipe_a_b(sessao)
    chat = criar_chat(sessao, c.equipe.id, "o", model_factory=fabrica_por_agente({}))
    abrir_chat(sessao, chat.id, model_factory=fabrica_por_agente({}))  # intacto: abre
    (projeto_isolado / "context" / "novo.md").write_text("mudou")
    c.agente.papel = "outro papel"
    sessao.commit()
    with pytest.raises(SnapshotDivergente) as erro:
        abrir_chat(sessao, chat.id, model_factory=fabrica_por_agente({}))
    assert erro.value.componentes == ["banco", "context"]
    assert any(e["evento"] == "chat.snapshot_divergente" for e in auditoria_do_projeto(projeto_isolado))
    abrir_chat(sessao, chat.id, model_factory=fabrica_por_agente({}), permitir_divergencia=True)


# --------------------------------------------------------------------------- transporte memória


def test_mensagem_para_a_nao_entra_no_prompt_de_b(sessao, projeto_isolado):
    c, _ = equipe_a_b(sessao)
    guarda: dict[str, FakeChat] = {}
    chat = criar_chat(sessao, c.equipe.id, "o", model_factory=fabrica_por_agente({}))
    runtime = abrir_chat(
        sessao, chat.id,
        model_factory=fabrica_por_agente({"a": [fim("ra")], "b": [fim("rb")]}, guarda),
    )
    runtime.enviar("@a pergunta-reservada-de-a")
    assert guarda["a"].chamadas == 1 and guarda["b"].chamadas == 0
    runtime.enviar("@b oi b")
    assert "pergunta-reservada-de-a" not in prompt_de(guarda["b"])
    assert "oi b" in prompt_de(guarda["b"])
    estado = runtime.estado()
    assert set(estado["historicos"]) == {"a", "b"}  # histórico por consumer
    assert [e["de"] for e in estado["conversa"]] == ["usuario", "a", "usuario", "b"]
    sem_dono = runtime.enviar("@zzz oi")
    assert "Consumer desconhecido" in sem_dono["conversa"][-1]["texto"]


def test_delegacao_leva_so_referencias_e_o_destino_resolve_o_proprio_contexto(sessao):
    c, _ = equipe_a_b(sessao)
    guarda: dict[str, FakeChat] = {}
    delegar = chamada("delegar", "d1", consumer="b", referencias=["doc-1", "caso:7"])
    chat = criar_chat(
        sessao, c.equipe.id, "o", model_factory=fabrica_por_agente({}), resolver=ContextoPorConsumer()
    )
    runtime = abrir_chat(
        sessao, chat.id, resolver=ContextoPorConsumer(),
        model_factory=fabrica_por_agente({"a": [delegar, fim("passei")], "b": [fim("recebi")]}, guarda),
    )
    final = runtime.enviar("@a encaminhe")
    assert "SEGREDO-A" in prompt_de(guarda["a"])  # o remetente vê o próprio contexto
    prompt_b = prompt_de(guarda["b"])
    assert "SEGREDO-A" not in prompt_b and "contexto-b" in prompt_b
    assert "doc-1" in prompt_b and "caso:7" in prompt_b
    assert "SEGREDO-A" not in json.dumps(final["conversa"]) + json.dumps(final["pendente"])
    assert final["pendente"]["texto"] == "[delegação de @a] referências: doc-1, caso:7"
    assert [e["de"] for e in final["conversa"]] == ["usuario", "a", "a", "b"]


def test_delegar_recusa_texto_livre_e_consumer_invalido(sessao):
    c, _ = equipe_a_b(sessao)
    guarda: dict[str, FakeChat] = {}
    roteiro = {"a": [
        chamada("delegar", "d1", consumer="b", referencias=["texto livre com espaços e segredo"]),
        chamada("delegar", "d2", consumer="a", referencias=["ok"]),
        fim("desisti"),
    ]}
    chat = criar_chat(sessao, c.equipe.id, "o", model_factory=fabrica_por_agente({}))
    runtime = abrir_chat(sessao, chat.id, model_factory=fabrica_por_agente(roteiro, guarda))
    final = runtime.enviar("@a tente")
    assert guarda["b"].chamadas == 0
    erros = [m.content for m in final["historicos"]["a"] if getattr(m, "name", "") == "delegar"]
    assert any("Referências inválidas" in e for e in erros) and any("Consumer inválido" in e for e in erros)


def test_chainguard_para_no_sexto_salto_e_reinicia_com_mensagem_humana(sessao, projeto_isolado):
    guarda_unit = ChainGuard()
    assert [guarda_unit.registrar_salto("x") for _ in range(7)] == [True] * 6 + [False]
    guarda_unit.reiniciar("x")
    assert guarda_unit.registrar_salto("x") and guarda_unit.contagem("x") == 1

    c, _ = equipe_a_b(sessao)

    def laco(destino):
        for n in itertools.count():
            yield chamada("delegar", f"{destino}-{n}", consumer=destino, referencias=["ref"])
            yield AIMessage(content=f"passei {n}")

    def fabrica(agente):
        return FakeChat(messages=laco("b" if agente.nome == "a" else "a"))

    chat = criar_chat(sessao, c.equipe.id, "o", model_factory=fabrica)
    runtime = abrir_chat(sessao, chat.id, model_factory=fabrica)
    final = runtime.enviar("@a comece")
    saltos = [e for e in auditoria_do_projeto(projeto_isolado) if e["evento"] == "chat.handoff"]
    assert len(saltos) == 6 and final["saltos"] == 6
    assert any(e["evento"] == "chat.cadeia_estourada" for e in auditoria_do_projeto(projeto_isolado))
    assert "Cadeia interrompida" in final["conversa"][-1]["texto"]
    runtime.enviar("@a de novo")  # mensagem humana: nova cadeia de até 6 saltos
    saltos = [e for e in auditoria_do_projeto(projeto_isolado) if e["evento"] == "chat.handoff"]
    assert len(saltos) == 12


def test_agente_construido_usa_o_checkpoint_sqlite_do_projeto(sessao, projeto_isolado):
    c = Cenario(sessao)
    agente = c.agente_pronto([fim("oi")])
    assert type(agente.grafo.checkpointer).__name__ == "SqliteSaver"
    agente.invoke({"messages": [], "inputs": {"input": "x"}}, {"configurable": {"thread_id": "k"}})
    assert (projeto_isolado / ".langchain-seif" / "checkpoints.sqlite").is_file()
    assert construir_agente is not None


# --------------------------------------------------------------------------- store local


def _embed(textos: list[str]) -> list[list[float]]:
    palavras = ["python", "docker", "banco", "dados"]
    return [[float(t.lower().count(p)) for p in palavras] + [0.1] for t in textos]


def test_store_local_put_get_search_por_namespace(projeto_isolado):
    store = store_do_projeto(projeto_isolado, embed=_embed, dims=5)
    ns_a, ns_b = ("consumer", "a"), ("consumer", "b")
    store.put(ns_a, "k1", {"texto": "tutorial de python"})
    store.put(ns_a, "k2", {"texto": "docker no banco de dados"})
    store.put(ns_b, "k3", {"texto": "python avançado"})
    assert store.get(ns_a, "k1").value == {"texto": "tutorial de python"}
    assert store.get(ns_b, "k1") is None
    achados = store.search(ns_a, query="python", limit=5)
    assert achados[0].key == "k1" and {i.key for i in achados} == {"k1", "k2"}
    assert all(i.namespace == ns_a for i in achados)
    assert [i.key for i in store.search(ns_b, query="python")] == ["k3"]
    assert (projeto_isolado / ".langchain-seif" / "store.sqlite").is_file()


# --------------------------------------------------------------------------- Langfuse


@pytest.fixture
def langfuse_limpo():
    from langfuse._client.resource_manager import LangfuseResourceManager

    LangfuseResourceManager._instances.clear()
    yield
    for instancia in list(LangfuseResourceManager._instances.values()):
        instancia.shutdown()
    LangfuseResourceManager._instances.clear()


def test_observador_langfuse_envia_eventos_sem_conteudo(langfuse_limpo):
    exportador = InMemorySpanExporter()
    cliente = _cliente_langfuse(False, span_exporter=exportador, **CHAVES)
    observador = ObservadorLangfuse(cliente, chat_id=7)
    observador.evento(
        "escrita_recusada", tool="gravar", passo="p1", args={"input": "CONTEUDO-SECRETO"},
        faltam=["a", "b"],
    )
    cliente.flush()
    spans = exportador.get_finished_spans()
    assert [s.name for s in spans] == ["seif.escrita_recusada"]
    atributos = dict(spans[0].attributes)
    assert json.loads(atributos["langfuse.observation.metadata.tool"]) == "gravar"
    assert json.loads(atributos["langfuse.observation.metadata.chat_id"]) == 7
    assert "CONTEUDO-SECRETO" not in json.dumps(atributos)  # dicionários (args) não são enviados


def test_criar_observador_langfuse_informa_o_motivo(monkeypatch, langfuse_limpo):
    class Coletor:
        def __init__(self):
            self.itens = []

        def evento(self, nome, **dados):
            self.itens.append((nome, dados))

    coletor = Coletor()
    obs = Observabilidade(provedor="langfuse", chaves_env=("LANGFUSE_PUBLIC_KEY",))
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert criar_observador_langfuse(obs, coletor) is None
    assert coletor.itens == [("langfuse_desligado", {"motivo": "chaves_ausentes"})]
    assert criar_observador_langfuse(Observabilidade(), coletor) is None  # provedor nenhum: silêncio
    assert len(coletor.itens) == 1


def test_chatref_vem_da_tabela_chat(sessao, projeto_isolado):
    c, _ = equipe_a_b(sessao)
    chat = criar_chat(sessao, c.equipe.id, "o", model_factory=fabrica_por_agente({}))
    ref = ChatRef.de_chat(chat)
    assert (ref.thread_id, ref.snapshot_digest) == (chat.thread_id, chat.snapshot_digest)
