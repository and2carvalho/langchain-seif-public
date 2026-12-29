"""S14a: registro de execução ``execucao.json`` (só referências, nunca conteúdo)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers_agente import Cenario, FakeChat, aprovar, cfg, chamada, fim
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from langchain_core.messages import HumanMessage
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.execucao import (
    RegistroInvalido,
    chamadas_das_mensagens,
    digest_registro,
    montar_registro,
    verificar_registro,
)
from langchain_seif.projects import set_active_project
from langchain_seif.release import RuntimeRelease
from langchain_seif.release_build import construir_release
from langchain_seif.runtime import carregar
from langchain_seif.tools.python_provider import PythonToolProvider

SEGREDO = "pedido 4711 do cliente Fulano"


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


def provedores(despachos):
    def fazer(nome):
        def funcao(input, flags=""):
            despachos.append(nome)
            return f"{nome}: {SEGREDO}"

        return funcao

    return {"python": PythonToolProvider({n: fazer(n) for n in ("consultar_pedido", "registrar_nota", "saude")})}


def rodar_release(raiz, equipe_id, tmp_path):
    with criar_sessao_local()() as sessao:
        pasta, manifesto = construir_release(sessao, raiz, equipe_id, destino=tmp_path / "rel",
                                             runtime=RuntimeRelease(**RUNTIME_FIXO))
    set_active_project(None)
    release = carregar(pasta, digest_esperado=manifesto.digest)
    respostas = iter([chamada("consultar_pedido", "c1", input=SEGREDO), chamada("registrar_nota", "w1"),
                      fim(f"feito: {SEGREDO}")])
    agente = release.grafo(model_factory=lambda _a: FakeChat(messages=respostas), provedores=provedores([]))
    config = {**release.config_de_execucao(thread_id="exec-1"), **cfg("exec-1")}
    agente.invoke({"messages": [HumanMessage(SEGREDO)], "inputs": {"workspace": str(tmp_path)}}, config)
    final = agente.invoke(aprovar(), config)
    return pasta, manifesto, release, final


def test_release_registra_execucao_so_com_referencias(exemplo, tmp_path):
    raiz, equipe_id = exemplo
    pasta, manifesto, release, final = rodar_release(raiz, equipe_id, tmp_path)
    registro = release.registrar_execucao(final, thread_id="exec-1", funcoes_revisao="git:abc1234",
                                          trace_ref="langfuse:trace:t1", destino=tmp_path / "cliente",
                                          extensoes={"x-custo": {"tokens": 10}})
    assert registro["release_digest"] == manifesto.digest and registro["policy_digest"] == manifesto.policy_digest
    assert registro["snapshot_digest"] is None and registro["funcoes_revisao"] == "git:abc1234"
    assert {t["nome"] for t in registro["tools"]} == {"consultar_pedido", "registrar_nota"}
    contratos = release.contratos_das_tools()
    assert all(t["contrato_digest"] == contratos[t["nome"]]["contrato_digest"] for t in registro["tools"])
    assert [c["estado"] for c in registro["chamadas"]] == ["ok", "ok"]
    assert registro["resultado_digest"].startswith("sha256:")
    texto = json.dumps(registro, ensure_ascii=False)
    assert SEGREDO not in texto and "4711" not in texto  # nada de mensagem, argumento ou saída
    gravado = tmp_path / "cliente" / ".langchain-seif" / "execucoes" / "exec-1.json"
    assert json.loads(gravado.read_text()) == registro
    assert verificar_registro(registro, release=release) == []

    ok = CliRunner().invoke(app, ["execucao", "verificar", str(gravado), "--release", str(pasta),
                                  "--digest", manifesto.digest])
    assert ok.exit_code == 0, ok.output
    adulterado = {**registro, "tools": [{**registro["tools"][0], "contrato_digest": "sha256:" + "0" * 64},
                                        *registro["tools"][1:]]}
    adulterado["digest"] = digest_registro(adulterado)  # forjado de forma consistente
    assert any("difere do release" in p for p in verificar_registro(adulterado, release=release))
    gravado.write_text(json.dumps({**registro, "chamadas": []}))
    falha = CliRunner().invoke(app, ["execucao", "verificar", str(gravado)])
    assert falha.exit_code == 1 and "digest não confere" in falha.output


def test_registro_recusa_conteudo_e_campos_fora_do_formato():
    registro = montar_registro(execucao_id="e1", mensagens=[], tools={}, policy_digest=None,
                               snapshot_digest="sha256:" + "1" * 64)
    com_conteudo = {**registro, "mensagens": ["oi"]}
    com_conteudo["digest"] = digest_registro(com_conteudo)
    assert any("fora do formato" in p for p in verificar_registro(com_conteudo))
    with pytest.raises(RegistroInvalido):
        montar_registro(execucao_id="../fora", mensagens=[], tools={}, policy_digest=None, snapshot_digest="s")
    with pytest.raises(RegistroInvalido):
        montar_registro(execucao_id="e2", mensagens=[], tools={}, policy_digest=None)
    with pytest.raises(RegistroInvalido, match="namespace"):
        montar_registro(execucao_id="e3", mensagens=[], tools={}, policy_digest=None, snapshot_digest="s",
                        extensoes={"custo": 1})


def test_chamadas_lidas_do_envelope_dos_provedores():
    mensagens = [
        {"type": "tool", "name": "ler", "tool_call_id": "x", "content": json.dumps({"call_id": "c-1", "estado": "ok"})},
        {"type": "tool", "name": "gravar", "tool_call_id": "y", "content": "texto livre", "status": "error"},
        {"type": "ai", "content": "fim"},
    ]
    assert chamadas_das_mensagens(mensagens) == [
        {"call_id": "c-1", "tool": "ler", "estado": "ok", "nivel": "terminou"},
        {"call_id": "y", "tool": "gravar", "estado": "falhou", "nivel": "terminou"},
    ]


def test_chat_grava_o_registro_da_execucao(projeto_isolado):
    from langchain_seif.auditoria import AuditoriaArquivo
    from langchain_seif.services import chats

    (projeto_isolado / "context" / "atendimento" / "o").mkdir(parents=True)
    (projeto_isolado / "context" / "atendimento" / "o" / "r.md").write_text("# Regras\n")
    with criar_sessao_local()() as sessao:
        c = Cenario(sessao, consumer="atendimento")
        c.tool("ler", efeito="read", aprovacao="nenhuma")
        sessao.commit()
        respostas = iter([chamada("ler", "l1", input=SEGREDO), fim("respondido")])
        abrir = {"model_factory": lambda _a: FakeChat(messages=respostas), "provedores": c.provedores()}
        chat = chats.criar_chat(sessao, c.equipe.id, "o", raiz=projeto_isolado, **abrir)
        chats.enviar_mensagem(sessao, chat.id, f"@atendimento {SEGREDO}", **abrir)
        thread_id, snapshot = chat.thread_id, chat.snapshot_digest
    arquivo = Path(projeto_isolado) / ".langchain-seif" / "execucoes" / f"{thread_id}.json"
    registro = json.loads(arquivo.read_text())
    assert registro["snapshot_digest"] == snapshot and registro["release_digest"] is None
    assert [t["nome"] for t in registro["tools"]] == ["ler"] and registro["chamadas"][0]["estado"] == "ok"
    assert SEGREDO not in arquivo.read_text() and verificar_registro(registro) == []
    eventos = AuditoriaArquivo(Path(projeto_isolado) / ".langchain-seif" / "auditoria.jsonl").ler()
    assert any(e["evento"] == "execucao.registrada" and e["digest"] == registro["digest"] for e in eventos)


# --------------------------------------------------------------------------- níveis de observação


def _tool(nome, call_id, estado, **extra):
    return {"type": "tool", "name": nome, "tool_call_id": call_id,
            "content": json.dumps({"call_id": call_id, "estado": estado, **extra})}


def test_nivel_sai_do_estado_e_nunca_afirma_mais_do_que_o_observado():
    mensagens = [_tool("a", "c1", "pendente"), _tool("b", "c2", "desconhecido"), _tool("c", "c3", "ok"),
                 _tool("d", "c4", "falhou"), _tool("e", "c5", "ok", nivel="resultado-verificado")]
    niveis = {c["call_id"]: c["nivel"] for c in chamadas_das_mensagens(mensagens)}
    # a saída da tool não sobe o nível (c5 diz "resultado-verificado" no envelope)
    assert niveis == {"c1": "chamada-aceita", "c2": "iniciada", "c3": "terminou", "c4": "terminou", "c5": "terminou"}
    verificadas = {c["call_id"]: c["nivel"] for c in chamadas_das_mensagens(mensagens, verificadas={"c1", "c3", "c4"})}
    assert verificadas["c3"] == "resultado-verificado"
    assert verificadas["c1"] == "chamada-aceita" and verificadas["c4"] == "terminou"  # só ok é verificável


def test_registro_v2_tem_observado_por_e_recusa_nivel_inflado():
    registro = montar_registro(execucao_id="e1", mensagens=[_tool("a", "c1", "pendente"), _tool("b", "c2", "ok")],
                               tools={}, policy_digest=None, snapshot_digest="s", verificadas={"c2"})
    assert registro["formato"] == "langchain-seif.execucao.v1" and registro["observado_por"] == "langchain-seif"
    assert verificar_registro(registro) == []
    inflado = {**registro, "chamadas": [{**registro["chamadas"][0], "nivel": "terminou"}, registro["chamadas"][1]]}
    inflado["digest"] = digest_registro(inflado)
    assert any("afirma mais" in p for p in verificar_registro(inflado))
    sem_nivel = {**registro, "chamadas": [{k: v for k, v in c.items() if k != "nivel"} for c in registro["chamadas"]]}
    sem_nivel["digest"] = digest_registro(sem_nivel)
    assert any("malformada" in p for p in verificar_registro(sem_nivel))
    sem_observador = {k: v for k, v in registro.items() if k != "observado_por"}
    sem_observador["digest"] = digest_registro(sem_observador)
    assert any("observado_por" in p for p in verificar_registro(sem_observador))


def test_observado_por_externo_so_em_namespace():
    externo = montar_registro(execucao_id="e1", mensagens=[], tools={}, policy_digest=None, snapshot_digest="s",
                              observado_por="x-trinity")
    assert verificar_registro(externo) == []
    for invalido in ("trinity", "", "X-Trinity"):
        with pytest.raises(RegistroInvalido, match="observado_por"):
            montar_registro(execucao_id="e1", mensagens=[], tools={}, policy_digest=None, snapshot_digest="s",
                            observado_por=invalido)


def test_registro_v1_antigo_recusado():
    v1 = {"formato": "seif.execucao.v1", "execucao_id": "e1", "registrado_em": "2026-01-01T00:00:00+00:00",
          "release_digest": None, "snapshot_digest": "s", "policy_digest": None, "tools": [{"nome": "a"}],
          "funcoes_revisao": None, "trace_ref": None, "resultado_digest": None, "extensoes": {},
          "chamadas": [{"call_id": "c1", "tool": "a", "estado": "ok"}]}
    v1["digest"] = digest_registro(v1)
    assert any("formato diferente" in p for p in verificar_registro(v1))
    com_campo_novo = {**v1, "observado_por": "langchain-seif"}
    com_campo_novo["digest"] = digest_registro(com_campo_novo)
    assert any("formato diferente" in p for p in verificar_registro(com_campo_novo))
