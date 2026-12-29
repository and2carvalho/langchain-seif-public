"""S9a: construir release, verificar, carregar estrito e rodar a partir do release."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from helpers_agente import FakeChat, aprovar, cfg, chamada, fim
from helpers_release import RUNTIME_FIXO, gerar, montar_projeto_exemplo
from langchain_core.messages import HumanMessage
from sqlalchemy import select

from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.models import Comando, Equipe
from langchain_seif.projects import set_active_project
from langchain_seif.release import RuntimeRelease, calcular_digest_release
from langchain_seif.release_build import ReleaseRecusado, construir_release
from langchain_seif.runtime import (
    ReleaseAdulterado,
    ReleaseRecusadoNaCarga,
    ReleaseSemAncora,
    RuntimeIncompativel,
    carregar,
    verificar_release,
)
from langchain_seif.tools.python_provider import PythonToolProvider

RAIZ_REPO = Path(__file__).resolve().parents[1]
FIXTURE = RAIZ_REPO / "tests" / "fixtures" / "release-exemplo"


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


def construir(raiz: Path, equipe_id: int, destino: Path | None = None):
    with criar_sessao_local()() as sessao:
        return construir_release(sessao, raiz, equipe_id, destino=destino)


def provedores(despachos: list[str]):
    def fazer(nome):
        def funcao(input, flags=""):
            despachos.append(nome)
            return f"{nome}:ok"

        return funcao

    return {"python": PythonToolProvider({n: fazer(n) for n in ("consultar_pedido", "registrar_nota", "saude")})}


def regravar(pasta: Path, mudar) -> None:
    """Simula um atacante que altera o release e recalcula o digest do manifesto."""
    arquivo = pasta / "release.json"
    dados = json.loads(arquivo.read_text())
    mudar(dados)
    dados["digest"] = calcular_digest_release(dados)
    arquivo.write_text(json.dumps(dados, ensure_ascii=False, indent=2))


def regravar_artefato(pasta: Path, caminho: str, novo: bytes) -> None:
    (pasta / "artefatos" / caminho).write_bytes(novo)
    import hashlib

    def mudar(dados):
        for item in dados["artefatos"]:
            if item["caminho"] == caminho:
                item["sha256"] = "sha256:" + hashlib.sha256(novo).hexdigest()
                item["tamanho"] = len(novo)

    regravar(pasta, mudar)


# --------------------------------------------------------------------------- construir e rodar


def test_construir_carregar_e_rodar_com_o_contrato_de_execucao(exemplo, tmp_path):
    raiz, equipe_id = exemplo
    pasta, manifesto = construir(raiz, equipe_id)
    assert pasta == raiz / "releases" / manifesto.digest.removeprefix("sha256:")
    assert {t.nome for t in manifesto.tools} == {"consultar_pedido", "registrar_nota", "saude"}
    assert all(s.selecao.modo == "fixo" for s in manifesto.skills)
    caminhos = {a.caminho for a in manifesto.artefatos}
    assert {"equipe.json", "fluxos/verificar.yaml", "context/atendimento/responder/politica.md",
            "skills/ancoragem-do-workspace/SKILL.md"} <= caminhos
    texto = (pasta / "release.json").read_text() + (pasta / "artefatos" / "equipe.json").read_text()
    assert str(raiz) not in texto and str(tmp_path) not in texto

    set_active_project(None)  # o cliente não tem projeto aberto
    release = carregar(pasta, digest_esperado=manifesto.digest)
    despachos: list[str] = []
    modelos: list[FakeChat] = []

    def fabrica(_a):
        modelos.append(FakeChat(messages=iter([
            chamada("consultar_pedido", "c1"), chamada("registrar_nota", "w1"), fim("feito"),
        ])))
        return modelos[-1]

    agente = release.grafo(model_factory=fabrica, provedores=provedores(despachos))
    assert agente.durability == "sync"
    config = {**release.config_de_execucao(thread_id="t1"), **cfg("t1")}
    pausa = agente.invoke({"messages": [HumanMessage("oi")], "inputs": {"workspace": str(tmp_path)}}, config)
    assert despachos == ["saude", "consultar_pedido"]  # fluxo, depois a leitura
    assert pausa["__interrupt__"][0].value["action_requests"][0]["name"] == "registrar_nota"
    final = agente.invoke(aprovar(), config)
    assert despachos == ["saude", "consultar_pedido", "registrar_nota"]  # write exatamente uma vez
    assert final["messages"][-1].content == "feito"
    prompt = " ".join(str(m.content) for m in modelos[0].vistas)
    assert "três frases" in prompt and "Seja cordial." in prompt and "ancoragem-do-workspace" in prompt
    assert [f["caminho"] for f in final["context_ref"]["fontes"]] == [
        "context/_comum/glossario.md", "context/atendimento/responder/politica.md",
    ]
    assert config["metadata"]["release_digest"] == manifesto.digest
    verificar_release(pasta)  # rodar não altera o release
    assert {t.name for t in release.toolkit(provedores=provedores([]))} == {"consultar_pedido", "registrar_nota"}


def test_mesmo_conteudo_em_diretorios_diferentes_tem_o_mesmo_digest(exemplo, tmp_path):
    raiz, equipe_id = exemplo
    runtime = RuntimeRelease(**RUNTIME_FIXO)
    with criar_sessao_local()() as sessao:
        _, um = construir_release(sessao, raiz, equipe_id, destino=tmp_path / "a", runtime=runtime)
    fechar_engines_projeto(str(raiz))
    copia = (tmp_path / "outro-lugar" / "copia").resolve()
    shutil.copytree(raiz, copia, ignore=shutil.ignore_patterns("releases"))
    set_active_project(copia)
    try:
        with criar_sessao_local()() as sessao:
            equipe = sessao.scalar(select(Equipe).where(Equipe.nome == "atendimento"))
            _, dois = construir_release(sessao, copia, equipe.id, destino=tmp_path / "b", runtime=runtime)
    finally:
        fechar_engines_projeto(str(copia))
        set_active_project(raiz)
    assert um.digest == dois.digest
    assert gerar(tmp_path / "ref").name == "ref"
    assert json.loads((tmp_path / "ref" / "release.json").read_text())["digest"] == um.digest


def test_construir_de_novo_e_idempotente(exemplo):
    raiz, equipe_id = exemplo
    pasta1, m1 = construir(raiz, equipe_id)
    pasta2, m2 = construir(raiz, equipe_id)
    assert pasta1 == pasta2 and m1.digest == m2.digest


# --------------------------------------------------------------------------- recusas na construção


def test_construir_recusa_tool_em_quarentena(exemplo):
    raiz, equipe_id = exemplo
    with criar_sessao_local()() as sessao:
        sessao.scalar(select(Comando).where(Comando.nome_tool == "registrar_nota")).liberacao = "quarentena"
        sessao.commit()
        with pytest.raises(ReleaseRecusado) as erro:
            construir_release(sessao, raiz, equipe_id)
    assert any(a["codigo"] == "TOOL_NAO_LIBERADA" for a in erro.value.achados)
    assert not any((raiz / "releases").glob("*")) if (raiz / "releases").exists() else True


def test_construir_recusa_segredo_no_conteudo(exemplo):
    raiz, equipe_id = exemplo
    (raiz / "context" / "atendimento" / "responder" / "chave.md").write_text("api_key=sk-1234567890abcdefghij")
    with pytest.raises(ReleaseRecusado, match="segredo"):
        construir(raiz, equipe_id)


def test_construir_recusa_fluxo_sem_aceite(exemplo):
    raiz, equipe_id = exemplo
    (raiz / "fluxos" / "verificar.yaml").write_text(
        "id: verificar\npassos:\n  - {id: outro, capacidade: verificar_saude}\n"
    )
    with pytest.raises(ReleaseRecusado):
        construir(raiz, equipe_id)


# --------------------------------------------------------------------------- recusas na carga


@pytest.fixture
def release(exemplo, tmp_path):
    raiz, equipe_id = exemplo
    pasta, _ = construir(raiz, equipe_id)
    copia = tmp_path / "rel"
    shutil.copytree(pasta, copia)
    return copia


def test_um_byte_adulterado_e_recusado(release):
    alvo = release / "artefatos" / "context" / "atendimento" / "responder" / "politica.md"
    dados = bytearray(alvo.read_bytes())
    dados[0] ^= 1
    alvo.write_bytes(bytes(dados))
    with pytest.raises(ReleaseAdulterado, match="politica.md"):
        carregar(release, confiar_no_digest_proprio=True)


def test_release_json_adulterado_sem_recalcular_digest_e_recusado(release):
    arquivo = release / "release.json"
    arquivo.write_text(arquivo.read_text().replace('"max_chamadas": 1', '"max_chamadas": 9'))
    with pytest.raises(ReleaseAdulterado, match="digest"):
        verificar_release(release)


def test_arquivo_a_mais_ou_symlink_e_recusado(release, tmp_path):
    (release / "artefatos" / "extra.md").write_text("x")
    with pytest.raises(ReleaseAdulterado, match="a mais"):
        verificar_release(release)
    (release / "artefatos" / "extra.md").unlink()
    (tmp_path / "fora.md").write_text("x")
    (release / "artefatos" / "elo.md").symlink_to(tmp_path / "fora.md")
    with pytest.raises(ReleaseAdulterado, match="symlink"):
        verificar_release(release)


def test_skill_por_rotulo_e_recusada_mesmo_em_desenvolvimento(release, monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("LANGCHAIN_SEIF_AMBIENTE", "desenvolvimento")
    get_settings.cache_clear()

    def para_rotulo(dados):
        dados["skills"][0]["selecao"] = {"modo": "rotulo", "rotulo": "production"}

    regravar(release, para_rotulo)
    with pytest.raises(ReleaseAdulterado, match="fixo"):
        carregar(release, confiar_no_digest_proprio=True)
    get_settings.cache_clear()


def test_tool_em_quarentena_no_conteudo_e_recusada(release):
    equipe = json.loads((release / "artefatos" / "equipe.json").read_text())
    for comando in equipe["comandos"]:
        if comando["nome_tool"] == "registrar_nota":
            comando["liberacao"] = "quarentena"
    regravar_artefato(release, "equipe.json", json.dumps(equipe).encode())
    verificar_release(release)  # íntegro: o atacante recalculou tudo
    with pytest.raises(ReleaseRecusadoNaCarga, match="não liberada"):
        carregar(release, confiar_no_digest_proprio=True)


def test_tool_fora_de_tools_do_manifesto_e_recusada(release):
    regravar(release, lambda d: d["tools"].pop())
    with pytest.raises(ReleaseRecusadoNaCarga, match="tools"):
        carregar(release, confiar_no_digest_proprio=True)


def test_skill_embutida_diferente_do_pin_e_recusada(release):
    regravar_artefato(release, "skills/ancoragem-do-workspace/SKILL.md",
                      b"---\nname: ancoragem-do-workspace\ndescription: outra\n---\nmudou\n")
    with pytest.raises(Exception, match="(?i)digest|diverge"):
        carregar(release, confiar_no_digest_proprio=True)


def test_runtime_incompativel_e_recusado(release):
    def futuro(dados):
        dados["runtime"]["langgraph"] = "9.0.0"

    regravar(release, futuro)
    with pytest.raises(RuntimeIncompativel, match="langgraph"):
        carregar(release, confiar_no_digest_proprio=True)
    assert carregar(release, confiar_no_digest_proprio=True, conferir_versoes=False).manifesto.runtime.langgraph == "9.0.0"


def test_runtime_compativel_vira_aviso(release):
    from langchain_seif.release import runtime_atual

    atual = runtime_atual().langgraph.split(".")
    regravar(release, lambda d: d["runtime"].__setitem__("langgraph", f"{atual[0]}.{atual[1]}.9999"))
    assert any("langgraph" in a for a in carregar(release, confiar_no_digest_proprio=True).avisos)


# --------------------------------------------------------------------------- referência e cliente


def test_release_sintetico_de_referencia_confere_e_e_reproduzivel(tmp_path):
    manifesto = verificar_release(FIXTURE)
    assert manifesto.runtime.model_dump() == RUNTIME_FIXO
    novo = gerar(tmp_path / "regerado")
    assert json.loads((novo / "release.json").read_text())["digest"] == manifesto.digest, (
        "o formato ou o exemplo mudou: rode 'uv run python -m scripts.gerar_release_exemplo'"
    )
    assert carregar(FIXTURE, digest_esperado=manifesto.digest, conferir_versoes=False).agentes() == {"atendente": ["responder"]}


def test_cliente_de_exemplo_so_importa_carregar(exemplo, tmp_path):
    raiz, equipe_id = exemplo
    pasta, manifesto = construir(raiz, equipe_id)
    copia = tmp_path / "entregue"
    shutil.copytree(pasta, copia)
    cliente = RAIZ_REPO / "tests" / "cliente_exemplo" / "cliente.py"
    fonte = cliente.read_text()
    importacoes = [linha for linha in fonte.splitlines() if linha.startswith(("import ", "from "))]
    assert [i for i in importacoes if "langchain_seif" in i] == ["from langchain_seif.runtime import carregar"]
    vazio = tmp_path / "cwd"
    vazio.mkdir()
    saida = subprocess.run(
        [sys.executable, str(cliente), str(copia), manifesto.digest], cwd=vazio, capture_output=True, text=True,
        timeout=120, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(RAIZ_REPO / "src")},
    )
    assert saida.returncode == 0, saida.stderr
    resultado = json.loads(saida.stdout.strip().splitlines()[-1])
    assert resultado["resposta"] == "Olá! Pedido localizado."
    assert resultado["release"] == manifesto.digest and resultado["modulos_proibidos"] == []
    assert "context/atendimento/responder/politica.md" in resultado["contexto"]
    assert list(vazio.iterdir()) == []  # nada gravado fora do release
    verificar_release(copia)


def test_contrato_a_partir_do_release_limite_por_tool_e_call_id_repetido(release, tmp_path):
    import itertools

    set_active_project(None)
    carregado = carregar(release, confiar_no_digest_proprio=True)
    despachos: list[str] = []

    def laco():
        for n in itertools.count():
            yield chamada("consultar_pedido", f"c{n}")

    agente = carregado.grafo(
        model_factory=lambda _a: FakeChat(messages=laco()), provedores=provedores(despachos),
    )
    agente.invoke({"messages": [HumanMessage("oi")], "inputs": {"workspace": str(tmp_path)}}, cfg("l1"))
    assert despachos.count("consultar_pedido") == 3  # max_chamadas=3 do release

    despachos.clear()
    repetido = carregado.grafo(
        model_factory=lambda _a: FakeChat(messages=iter([
            chamada("registrar_nota", "mesmo"), chamada("registrar_nota", "mesmo"), fim(),
        ])),
        provedores=provedores(despachos),
    )
    repetido.invoke({"messages": [HumanMessage("oi")], "inputs": {"workspace": str(tmp_path)}}, cfg("r1"))
    repetido.invoke(aprovar(), cfg("r1"))
    assert despachos.count("registrar_nota") == 1


def test_cli_release_construir_e_verificar(exemplo, tmp_path):
    from typer.testing import CliRunner

    from langchain_seif.cli import app

    _raiz, equipe_id = exemplo
    resultado = CliRunner().invoke(app, ["release", "construir", "--equipe", str(equipe_id)])
    assert resultado.exit_code == 0, resultado.output
    dados, _ = json.JSONDecoder().raw_decode(resultado.output[resultado.output.index("{"):])
    assert dados["tools"] == 3 and Path(dados["pasta"]).is_dir()
    ancora = CliRunner().invoke(app, ["release", "ancora", dados["pasta"]])
    assert ancora.exit_code == 0, ancora.output
    referencia = json.loads(ancora.stdout)
    assert referencia == {"caminho": f"releases/{dados['digest'][7:]}", "digest_esperado": dados["digest"]}
    verificado = CliRunner().invoke(app, ["release", "verificar", dados["pasta"], "--digest", dados["digest"]])
    assert verificado.exit_code == 0 and '"ancorado": true' in verificado.output
    assert f'digest_esperado="{dados["digest"]}"' in resultado.output  # o pin impresso ao operador
    outro = "sha256:" + "0" * 64
    assert CliRunner().invoke(app, ["release", "verificar", dados["pasta"], "--digest", outro]).exit_code == 1
    sem = CliRunner().invoke(app, ["release", "verificar", dados["pasta"]])
    assert sem.exit_code == 0 and '"ancorado": false' in sem.output
    alvo = Path(dados["pasta"]) / "artefatos" / "fluxos" / "verificar.yaml"
    alvo.write_bytes(alvo.read_bytes() + b" ")
    falhou = CliRunner().invoke(app, ["release", "verificar", dados["pasta"]])
    assert falhou.exit_code == 1 and "adulterado" in falhou.output


def test_release_forjado_consistente_e_recusado_com_a_ancora(release):
    """A sonda da revisão: write vira aprovacao nenhuma e max_chamadas 20, tudo recalculado."""
    original = json.loads((release / "release.json").read_text())["digest"]
    equipe = json.loads((release / "artefatos" / "equipe.json").read_text())
    for comando in equipe["comandos"]:
        if comando["nome_tool"] == "registrar_nota":
            comando["aprovacao"], comando["max_chamadas"] = "nenhuma", 20
    regravar_artefato(release, "equipe.json", json.dumps(equipe).encode())
    def ajustar_tools(dados):
        for tool in dados["tools"]:
            if tool["nome"] == "registrar_nota":
                tool["aprovacao"], tool["max_chamadas"] = "nenhuma", 20
    regravar(release, ajustar_tools)
    verificar_release(release)  # consistente: a integridade interna não percebe
    with pytest.raises(ReleaseAdulterado, match="digest esperado"):
        carregar(release, digest_esperado=original)
    with pytest.raises(ReleaseSemAncora):
        carregar(release)  # sem âncora e sem opt-in, recusa
    assert carregar(release, confiar_no_digest_proprio=True)  # o risco é explícito


def test_digest_esperado_malformado_e_recusado(release):
    with pytest.raises(ReleaseSemAncora, match="sha256"):
        carregar(release, digest_esperado="abc")


def test_serializacao_da_equipe_preserva_cinco_relacoes(exemplo):
    from sqlalchemy import select

    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import Comando, Equipe, Relacao
    from langchain_seif.release_conteudo import serializar_equipe

    _, equipe_id = exemplo
    tipos = {"fluxo", "contem", "depende", "complementa", "substitui"}
    with criar_sessao_local()() as sessao:
        comandos = list(sessao.scalars(select(Comando).where(
            Comando.nome_tool.in_(["consultar_pedido", "registrar_nota"]))))
        assert len(comandos) == 2
        for tipo in tipos:
            sessao.add(Relacao(origem_id=comandos[0].id, destino_id=comandos[1].id, tipo=tipo))
        sessao.flush()
        documento = serializar_equipe(sessao, sessao.get(Equipe, equipe_id), comandos, [])
        assert {item["tipo"] for item in documento["relacoes"]} == tipos
