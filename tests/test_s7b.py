"""S7b: rotina, perfil de papel, fluxo de ancoragem, condições e herança."""

from __future__ import annotations

import itertools
import subprocess
import sys
from pathlib import Path

import pytest
from helpers_agente import Cenario, aprovar, cfg, fabrica, fim, recusar
from langchain_core.messages import HumanMessage

from langchain_seif.aceites import arquivos_de_seguranca, arquivos_pendentes, registrar_aceite
from langchain_seif.ancoragem import carregar_achatado
from langchain_seif.condicoes import CondicaoInvalida, ContextoCondicao, avaliar
from langchain_seif.fluxo import (
    Fluxo,
    FluxoInvalido,
    FluxoSemAceite,
    achatar,
    carregar_fluxo,
    renderizar_texto,
)
from langchain_seif.graph import PreflightBloqueado, construir_agente
from langchain_seif.ligacoes import LigacaoInvalida, ligar_capacidade, sondar_workspace
from langchain_seif.models import Invariante, Relacao, ToolkitRecord, equipe_invariante
from langchain_seif.release import (
    FluxoSemPin,
    calcular_digest,
    criar_release_manifest,
    referencias_fluxos,
    runtime_atual,
)
from langchain_seif.rotina import RotinaInvalida
from langchain_seif.services.perfis import (
    associar_perfil_objetivo,
    criar_perfil_papel,
    politica_do_objetivo,
)
from langchain_seif.services.preflight import preflight

ANCORAGEM = """\
id: ancoragem
passos:
  - id: verificar-store
    tipo: verificacao
    verifica: {existe: ".seif"}
    em_sucesso: governanca
    em_falha: verificar-lite
  - id: governanca
    capacidade: ler_regras_de_governanca
    grava_em: regras
    em_sucesso: fim
  - id: verificar-lite
    tipo: verificacao
    verifica: {existe: ".seif-lite"}
    em_sucesso: estrutura
    em_falha: propor
  - id: estrutura
    capacidade: garantir_estrutura
    em_sucesso: fim
  - id: propor
    capacidade: propor_init
    em_sucesso: fim
"""


def publicar_fluxo(sessao, raiz: Path, fluxo_id: str, texto: str, *, aceitar: bool = True) -> None:
    (raiz / "fluxos").mkdir(exist_ok=True)
    (raiz / "fluxos" / f"{fluxo_id}.yaml").write_text(texto, encoding="utf-8")
    if aceitar:
        registrar_aceite(
            raiz, [f"fluxos/{fluxo_id}.yaml"], quem="teste", motivo="fixture", sessao=sessao
        )


def cenario_ancoragem(sessao, raiz: Path, *, aceitar: bool = True, texto: str = ANCORAGEM):
    c = Cenario(sessao)
    for nome, efeito in (("gov", "read"), ("estr", "write"), ("prop", "write")):
        c.tool(nome, efeito=efeito, no_objetivo=False)
    c.tool("conversa")  # a única tool que o modelo enxerga
    ligar_capacidade(sessao, "ler_regras_de_governanca", "gov")
    ligar_capacidade(sessao, "garantir_estrutura", "estr")
    ligar_capacidade(sessao, "propor_init", "prop")
    perfil = criar_perfil_papel(sessao, nome="ancorado", fluxo_id="ancoragem", instrucoes="Seja breve.")
    associar_perfil_objetivo(sessao, c.objetivo.id, perfil.id)
    sessao.commit()
    publicar_fluxo(sessao, raiz, "ancoragem", texto, aceitar=aceitar)
    return c


def workspace(tmp_path: Path, tipo: str) -> Path:
    pasta = tmp_path / f"ws-{tipo}"
    pasta.mkdir()
    if tipo == "store":
        (pasta / ".seif").mkdir()
    elif tipo == "lite":
        (pasta / ".seif-lite").mkdir()
    return pasta


def executar(agente, pasta: Path, thread="a1"):
    return agente.invoke(
        {"messages": [HumanMessage("oi")], "inputs": {"workspace": str(pasta)}}, cfg(thread)
    )


# --------------------------------------------------------------------------- condições


def test_condicoes_fechadas_e_confinadas(tmp_path: Path):
    (tmp_path / ".seif").mkdir()
    (tmp_path / "a.md").write_text("x")
    ctx = ContextoCondicao(tmp_path, perfil="p", papel="r", capacidades=frozenset({"c"}))
    assert avaliar({"existe": ".seif"}, ctx)
    assert not avaliar({"existe": ".seif-lite"}, ctx)
    assert avaliar({"glob": "*.md"}, ctx)
    assert avaliar({"perfil": "p"}, ctx) and not avaliar({"perfil": "q"}, ctx)
    assert avaliar({"papel": "r"}, ctx)
    assert avaliar({"capacidade_presente": "c"}, ctx)
    assert avaliar({"nao": {"existe": ".seif-lite"}}, ctx)
    assert avaliar([{"existe": ".seif"}, {"perfil": "p"}], ctx)
    for ruim in (
        {"existe": "../fora"}, {"existe": "/etc"}, {"glob": "../*"}, {"python": "1+1"},
        {"existe": "a", "glob": "b"}, [], "texto", {"perfil": ""},
    ):
        with pytest.raises(CondicaoInvalida):
            avaliar(ruim, ctx)


def test_sondagem_padrao_de_detectar_workspace(tmp_path: Path):
    assert sondar_workspace(workspace(tmp_path, "store")) == "store"
    assert sondar_workspace(workspace(tmp_path, "lite")) == "lite"
    (tmp_path / "ws-store" / "sub").mkdir()
    assert sondar_workspace(tmp_path / "ws-store" / "sub") == "store"  # sobe os diretórios
    vazio = workspace(tmp_path, "vazio")
    assert sondar_workspace(vazio) in {"nenhum", "store", "lite"}  # depende dos pais de /tmp


# --------------------------------------------------------------------------- fluxo


def _arquivos(raiz: Path, **fluxos: str) -> None:
    (raiz / "fluxos").mkdir(exist_ok=True)
    for nome, texto in fluxos.items():
        (raiz / "fluxos" / f"{nome}.yaml").write_text(texto, encoding="utf-8")


PAI = """\
id: pai
passos:
  - {id: a, capacidade: verificar_saude, fixo: true}
  - {id: b, capacidade: listar_pendencias}
"""


def test_extends_herda_substitui_e_remove(projeto_isolado):
    _arquivos(
        projeto_isolado, pai=PAI,
        filho="id: filho\nextends: pai\nremover: [b]\npassos:\n  - {id: c, capacidade: registrar_decisao}\n",
        outro="id: outro\nextends: pai\npassos:\n  - {id: b, capacidade: verificar_saude}\n",
    )
    assert [p.id for p in carregar_fluxo(projeto_isolado, "filho").passos] == ["a", "c"]
    outro = carregar_fluxo(projeto_isolado, "outro")
    assert [p.id for p in outro.passos] == ["a", "b"]
    assert outro.passos[1].capacidade == "verificar_saude"


def test_filho_nao_remove_nem_altera_passo_fixo_do_pai(projeto_isolado):
    _arquivos(
        projeto_isolado, pai=PAI,
        remove="id: remove\nextends: pai\nremover: [a]\n",
        altera="id: altera\nextends: pai\npassos:\n  - {id: a, capacidade: listar_pendencias}\n",
    )
    for nome in ("remove", "altera"):
        with pytest.raises(FluxoInvalido, match="fixo"):
            carregar_fluxo(projeto_isolado, nome)


def test_fluxo_invalido_ciclo_alvo_e_caminho(projeto_isolado):
    _arquivos(
        projeto_isolado,
        x="id: x\nextends: y\n", y="id: y\nextends: x\n",
        volta="id: volta\npassos:\n  - {id: a, capacidade: verificar_saude}\n"
              "  - {id: b, capacidade: verificar_saude, em_sucesso: a}\n",
        tipo="id: tipo\npassos:\n  - {id: a, tipo: skill, capacidade: verificar_saude}\n",
        tool="id: tool\npassos:\n  - {id: a, tool: gravar}\n  - {id: b, capacidade: verificar_saude}\n",
    )
    for nome in ("x", "volta", "tipo", "tool"):
        with pytest.raises(FluxoInvalido):
            carregar_fluxo(projeto_isolado, nome)
    with pytest.raises(FluxoInvalido):
        carregar_fluxo(projeto_isolado, "../x")


def test_subfluxo_vira_passos_prefixados(projeto_isolado):
    _arquivos(
        projeto_isolado,
        sub="id: sub\npassos:\n  - {id: s1, capacidade: verificar_saude}\n  - {id: s2, capacidade: listar_pendencias}\n",
        topo="id: topo\npassos:\n  - {id: p1, tipo: subfluxo, subfluxo: sub, em_falha: p2}\n"
             "  - {id: p2, capacidade: registrar_decisao}\n",
        ciclo="id: ciclo\npassos:\n  - {id: c, tipo: subfluxo, subfluxo: ciclo}\n",
    )
    achatado = achatar(carregar_fluxo(projeto_isolado, "topo"), lambda i: carregar_fluxo(projeto_isolado, i))
    assert [p.id for p in achatado.passos] == ["p1.s1", "p1.s2", "p2"]
    assert achatado.passos[0].em_sucesso == "p1.s2"
    assert achatado.passos[0].em_falha == "p2"  # falha do subfluxo vai ao em_falha do passo
    assert achatado.passos[1].em_sucesso == "p2"  # fim do subfluxo segue o próximo da lista
    with pytest.raises(FluxoInvalido):
        achatar(carregar_fluxo(projeto_isolado, "ciclo"), lambda i: carregar_fluxo(projeto_isolado, i))


def test_texto_de_instrucoes_vem_do_mesmo_fluxo(projeto_isolado):
    _arquivos(projeto_isolado, ancoragem=ANCORAGEM)
    texto = renderizar_texto(carregar_fluxo(projeto_isolado, "ancoragem"))
    assert "[governanca]" in texto and "ler_regras_de_governanca" in texto
    assert texto.startswith("Fluxo 'ancoragem'")


# --------------------------------------------------------------------------- ancoragem


def test_fluxo_de_ancoragem_escolhe_o_ramo_certo(sessao, projeto_isolado, tmp_path):
    c = cenario_ancoragem(sessao, projeto_isolado)
    agente = c.agente_pronto([fim("a"), fim("b"), fim("c")])
    # store: só a governança, sem escrita
    r = executar(agente, workspace(tmp_path, "store"), "t-store")
    assert c.ordem == ["gov"] and "regras" in r["ancoragem"]
    assert r["trilha"][:2] == ["verificar-store:ok", "governanca:ok"]
    assert r["messages"][-1].content == "a"
    # lite: garantir estrutura pede aprovação antes de despachar
    pausa = executar(agente, workspace(tmp_path, "lite"), "t-lite")
    assert "__interrupt__" in pausa and c.ordem == ["gov"]
    assert pausa["__interrupt__"][0].value["tool"] == "estr"
    agente.invoke(aprovar(), cfg("t-lite"))
    assert c.ordem == ["gov", "estr"]
    # nenhum: propõe init; recusado não executa
    vazio = tmp_path / "vazio" / "a" / "b"
    vazio.mkdir(parents=True)
    pausa = executar(agente, vazio, "t-nada")
    assert pausa["__interrupt__"][0].value["tool"] == "prop"
    agente.invoke(recusar(), cfg("t-nada"))
    assert c.despachos["prop"] == 0
    # o modelo só enxergou a tool "conversa" (e as de skills), nunca as do fluxo
    assert c.despachos["conversa"] == 0


def test_modelo_nao_ve_as_tools_do_fluxo_e_recebe_texto_do_fluxo(sessao, projeto_isolado, tmp_path):
    c = cenario_ancoragem(sessao, projeto_isolado)
    guarda = []
    c.sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()], guarda),
        provedores=c.provedores(),
    )
    executar(agente, workspace(tmp_path, "store"))
    assert guarda[0].ligadas.count("conversa") == 1
    assert not {"gov", "estr", "prop"} & set(guarda[0].ligadas)


def test_trocar_a_ligacao_nao_edita_o_fluxo(sessao, projeto_isolado, tmp_path):
    c = cenario_ancoragem(sessao, projeto_isolado)
    c.tool("gov2", no_objetivo=False)
    antes = (projeto_isolado / "fluxos" / "ancoragem.yaml").read_bytes()
    ligar_capacidade(sessao, "ler_regras_de_governanca", "gov2")
    agente = c.agente_pronto([fim()])
    executar(agente, workspace(tmp_path, "store"))
    assert c.ordem == ["gov2"]
    assert (projeto_isolado / "fluxos" / "ancoragem.yaml").read_bytes() == antes
    assert not arquivos_pendentes(projeto_isolado, sessao)


def test_fluxo_forjado_sem_aceite_nao_executa(sessao, projeto_isolado, tmp_path):
    c = cenario_ancoragem(sessao, projeto_isolado, aceitar=False)
    resultado = preflight(c.agente.id, sessao=sessao)
    assert resultado["status"] == "BLOCKED"
    assert any(a["codigo"] == "FLUXO_SEM_ACEITE" for a in resultado["achados"])
    with pytest.raises(PreflightBloqueado):
        c.agente_pronto([fim()])
    with pytest.raises(FluxoSemAceite):  # mesmo sem preflight, nada executa
        c.agente_pronto([fim()], exigir_preflight=False)
    assert c.ordem == []


def test_edicao_depois_do_aceite_exige_novo_aceite(sessao, projeto_isolado):
    c = cenario_ancoragem(sessao, projeto_isolado)
    c.agente_pronto([fim()])  # aceito: constrói
    (projeto_isolado / "fluxos" / "ancoragem.yaml").write_text(ANCORAGEM + "\n# editado\n")
    with pytest.raises(FluxoSemAceite):
        c.agente_pronto([fim()], exigir_preflight=False)
    assert [p["arquivo"] for p in arquivos_pendentes(projeto_isolado, sessao)] == ["fluxos/ancoragem.yaml"]


def test_fluxo_que_chama_tool_em_quarentena_da_blocked(sessao, projeto_isolado):
    c = cenario_ancoragem(sessao, projeto_isolado)
    c.comandos["gov"].liberacao = "quarentena"
    sessao.commit()
    resultado = preflight(c.agente.id, sessao=sessao)
    assert resultado["status"] == "BLOCKED"
    assert any(a["codigo"] == "TOOL_NAO_LIBERADA" and a.get("tool") == "gov" for a in resultado["achados"])


def test_preflight_confere_ligacao_e_contrato(sessao, projeto_isolado):
    texto = (
        "id: ancoragem\npassos:\n"
        "  - {id: a, capacidade: verificar_saude}\n"
        "  - {id: b, capacidade: ler_regras_de_governanca, entrada: {inexistente: 1}}\n"
        "  - {id: c, capacidade: capacidade_que_nao_existe}\n"
    )
    c = cenario_ancoragem(sessao, projeto_isolado, texto=texto)
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert {"CAPACIDADE_SEM_LIGACAO", "CONTRATO_INVALIDO", "CAPACIDADE_DESCONHECIDA"} <= codigos


def test_ligacao_recusa_efeito_maior_que_o_da_capacidade(sessao):
    c = Cenario(sessao)
    c.tool("escreve", efeito="write", no_objetivo=False)
    with pytest.raises(LigacaoInvalida, match="write"):
        ligar_capacidade(sessao, "verificar_saude", "escreve")
    with pytest.raises(LigacaoInvalida):
        ligar_capacidade(sessao, "capacidade_x", "escreve")
    with pytest.raises(LigacaoInvalida):
        ligar_capacidade(sessao, "verificar_saude", "nao_existe")


def test_invariante_do_perfil_vale_para_tools_do_fluxo(sessao, projeto_isolado):
    c = cenario_ancoragem(sessao, projeto_isolado)
    inv = Invariante(
        codigo="INV-PERFIL", enunciado="Perfil somente leitura", status="RATIFIED",
        regras=[{"tipo": "efeito_maximo", "efeito": "read"}],
    )
    sessao.add(inv)
    sessao.flush()
    perfil = c.objetivo.perfil_papel
    perfil.invariantes.append(inv)
    sessao.commit()
    achados = preflight(c.agente.id, sessao=sessao)["achados"]
    assert any(a["codigo"] == "INVARIANTE_VIOLADA" and a.get("tool") in {"estr", "prop"} for a in achados)
    assert equipe_invariante is not None


def test_toolkit_exigido_pelo_perfil_precisa_estar_na_equipe(sessao, projeto_isolado):
    c = cenario_ancoragem(sessao, projeto_isolado)
    toolkit = ToolkitRecord(nome="extra")
    sessao.add(toolkit)
    sessao.flush()
    c.objetivo.perfil_papel.toolkits.append(toolkit)
    sessao.commit()
    achados = preflight(c.agente.id, sessao=sessao)["achados"]
    assert any(a["codigo"] == "PERFIL_TOOLKIT_AUSENTE" for a in achados)
    c.equipe.toolkits.append(toolkit)
    sessao.commit()
    achados = preflight(c.agente.id, sessao=sessao)["achados"]
    assert not any(a["codigo"] == "PERFIL_TOOLKIT_AUSENTE" for a in achados)


def test_policy_do_perfil_so_estreita(sessao):
    c = Cenario(sessao, agente={"execucao": {"max_passos": 8}})
    perfil = criar_perfil_papel(sessao, nome="curto", policy={"execucao": {"max_passos": 3}})
    associar_perfil_objetivo(sessao, c.objetivo.id, perfil.id)
    assert politica_do_objetivo(c.agente, c.objetivo).execucao.max_passos == 3
    largo = criar_perfil_papel(sessao, nome="largo", policy={"execucao": {"max_passos": 50}})
    associar_perfil_objetivo(sessao, c.objetivo.id, largo.id)
    sessao.refresh(c.objetivo)
    assert politica_do_objetivo(c.agente, c.objetivo).execucao.max_passos == 8


def test_falha_do_fluxo_vai_ao_bloqueio_sem_chamar_o_modelo(sessao, projeto_isolado, tmp_path):
    texto = "id: ancoragem\npassos:\n  - {id: v, tipo: verificacao, verifica: {existe: .seif}}\n"
    c = cenario_ancoragem(sessao, projeto_isolado, texto=texto)
    guarda = []
    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()], guarda),
        provedores=c.provedores(),
    )
    r = executar(agente, workspace(tmp_path, "lite"))
    assert guarda[0].chamadas == 0
    assert "o fluxo falhou" in r["messages"][-1].content and r["fluxo_status"] == "falhou"


def test_passos_humano_e_skill(sessao, projeto_isolado, tmp_path):
    pasta = projeto_isolado / "skills" / "estrutura"
    pasta.mkdir(parents=True)
    (pasta / "SKILL.md").write_text(
        "---\nname: estrutura\ndescription: Cria notas\n---\nCORPO-DA-SKILL", encoding="utf-8"
    )
    texto = (
        "id: ancoragem\npassos:\n"
        "  - {id: pergunta, tipo: humano, mensagem: 'Qual pasta?', grava_em: pasta}\n"
        "  - {id: ativar, tipo: skill, skill: estrutura}\n"
    )
    c = cenario_ancoragem(sessao, projeto_isolado, texto=texto)
    guarda = []
    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()], guarda),
        provedores=c.provedores(),
    )
    pausa = executar(agente, workspace(tmp_path, "store"))
    assert pausa["__interrupt__"][0].value["mensagem"] == "Qual pasta?"
    from langgraph.types import Command

    final = agente.invoke(Command(resume="docs/"), cfg("a1"))
    assert final["ancoragem"]["pasta"] == "docs/"
    assert final["skills_ativas"] == ["estrutura"]
    assert guarda[0].chamadas == 1  # o modelo recebeu o corpo da skill ativada no prompt
    prompt = " ".join(str(m.content) for m in guarda[0].vistas)
    assert "CORPO-DA-SKILL" in prompt and "Seja breve." in prompt and "Fluxo 'ancoragem'" in prompt


# --------------------------------------------------------------------------- rotina


def cenario_rotina(sessao, efeito="read"):
    c = Cenario(sessao)
    c.objetivo.modo = "rotina"
    nomes = ["init", "key_generate", "sign"]
    for n in nomes:
        c.tool(n, efeito=efeito)
    for origem, destino in itertools.pairwise(nomes):
        sessao.add(Relacao(origem_id=c.comandos[origem].id, destino_id=c.comandos[destino].id, tipo="fluxo"))
    sessao.flush()
    return c


def test_rotina_executa_em_ordem_topologica(sessao):
    c = cenario_rotina(sessao)
    agente = c.agente_pronto([])
    r = agente.invoke({"messages": [HumanMessage("vai")], "inputs": {}}, cfg())
    assert c.ordem == ["init", "key_generate", "sign"]
    assert set(r["resultados"]) == {"init", "key_generate", "sign"}
    assert r["fluxo_status"] == "ok"
    assert r["trilha"] == ["01-init:ok", "02-key_generate:ok", "03-sign:ok"]
    assert r["messages"][-1].content.startswith("Rotina ok")


def test_rotina_write_aprova_antes_de_despachar_e_recusa_para(sessao):
    c = cenario_rotina(sessao, efeito="write")
    agente = c.agente_pronto([])
    assert agente.durability == "sync"
    pausa = agente.invoke({"messages": [HumanMessage("vai")], "inputs": {}}, cfg())
    assert pausa["__interrupt__"][0].value["tool"] == "init" and c.ordem == []
    agente.invoke(aprovar(), cfg())
    assert c.ordem == ["init"]  # parou no segundo write, aguardando
    r = agente.invoke(recusar(), cfg())
    assert c.ordem == ["init"] and r["fluxo_status"] == "recusado"
    assert "02-key_generate:recusado" in r["trilha"] and c.despachos["sign"] == 0


def test_rotina_recusa_ciclo_e_mais_de_uma_raiz(sessao):
    c = cenario_rotina(sessao)
    sessao.add(Relacao(origem_id=c.comandos["sign"].id, destino_id=c.comandos["init"].id, tipo="fluxo"))
    sessao.commit()
    achados = preflight(c.agente.id, sessao=sessao)["achados"]
    assert any(a["codigo"] == "ROTINA_INVALIDA" for a in achados)
    with pytest.raises(RotinaInvalida, match="ciclo"):
        c.agente_pronto([], exigir_preflight=False)


def test_rotina_com_duas_raizes_falha(sessao):
    c = cenario_rotina(sessao)
    c.tool("solta")
    sessao.commit()
    with pytest.raises(RotinaInvalida, match="raiz"):
        c.agente_pronto([], exigir_preflight=False)


def test_rotina_nao_pula_tool_em_quarentena(sessao):
    c = cenario_rotina(sessao)
    c.comandos["key_generate"].liberacao = "quarentena"
    sessao.commit()
    with pytest.raises(PermissionError, match="key_generate"):
        c.agente_pronto([], exigir_preflight=False)


def test_rotina_falha_de_passo_encerra(sessao):
    c = cenario_rotina(sessao)
    sessao.commit()

    def quebra(input, flags=""):
        raise RuntimeError("falhou")

    from langchain_seif.tools.python_provider import PythonToolProvider

    provedores = c.provedores()
    provedores["python"].registrar("key_generate", quebra)
    assert isinstance(provedores["python"], PythonToolProvider)
    agente = construir_agente(c.agente.id, "o", sessao=sessao, provedores=provedores)
    r = agente.invoke({"messages": [HumanMessage("vai")], "inputs": {}}, cfg())
    assert c.ordem == ["init"] and r["fluxo_status"] == "falhou"
    assert r["trilha"] == ["01-init:ok", "02-key_generate:falhou"]


# --------------------------------------------------------------------------- aceite e release


def test_fluxos_entram_no_aceite_e_no_digest_do_projeto(sessao, projeto_isolado):
    assert "fluxos/x.yaml" not in arquivos_de_seguranca(projeto_isolado, sessao)
    antes = calcular_digest(projeto_isolado)
    publicar_fluxo(sessao, projeto_isolado, "x", "id: x\npassos: []\n", aceitar=False)
    assert "fluxos/x.yaml" in arquivos_de_seguranca(projeto_isolado, sessao)
    assert [p["arquivo"] for p in arquivos_pendentes(projeto_isolado, sessao)] == ["fluxos/x.yaml"]
    assert calcular_digest(projeto_isolado) != antes
    (projeto_isolado / "fluxos" / "x.yaml").write_text("id: x\npassos: [] # y\n")
    assert calcular_digest(projeto_isolado) != antes


def test_projeto_novo_traz_o_fluxo_de_exemplo_aceito(tmp_path):
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.projects import novo_projeto

    raiz = tmp_path / "novo"
    novo_projeto(raiz, nome="Novo", sem_seif=True)
    with criar_sessao_local()() as sessao:
        assert (raiz / "fluxos" / "ancoragem.yaml").is_file()
        assert not arquivos_pendentes(raiz.resolve(), sessao)
        fluxo = carregar_achatado(raiz.resolve(), "ancoragem", sessao)
    assert fluxo.passos[0].id == "verificar-store"


def _release(**extra):
    return {
        "projeto": "p", "equipe": "e", "policy_digest": "sha256:" + "2" * 64,
        "runtime": runtime_atual(seif="1"), **extra,
    }


def test_release_recusa_fluxo_sem_pin_e_pin_divergente(projeto_isolado):
    _arquivos(projeto_isolado, ancoragem=ANCORAGEM)
    with pytest.raises(FluxoSemPin, match="sem pin"):
        criar_release_manifest(projeto_dir=projeto_isolado, **_release())
    refs = [r.model_dump(mode="json") for r in referencias_fluxos(projeto_isolado)]
    manifesto = criar_release_manifest(projeto_dir=projeto_isolado, **_release(fluxos=refs))
    assert manifesto.fluxos[0].id == "ancoragem"
    (projeto_isolado / "fluxos" / "ancoragem.yaml").write_text(ANCORAGEM.replace("verificar-store", "verificar-base"))
    with pytest.raises(FluxoSemPin, match="divergente"):
        criar_release_manifest(projeto_dir=projeto_isolado, **_release(fluxos=refs))
    with pytest.raises(ValueError):
        criar_release_manifest(**_release(fluxos=[{"id": "x", "pin": {"tipo": "commit", "valor": "abcdef0"}}]))


def test_modelo_do_fluxo_e_validado():
    assert Fluxo(id="x", passos=[]).passos == []
    with pytest.raises(ValueError):
        Fluxo(id="X maiusculo", passos=[])


# --------------------------------------------------------------------------- demo


def test_demo_grafo_termina_com_codigo_zero():
    raiz = Path(__file__).resolve().parents[1]
    r = subprocess.run(
        [sys.executable, "-m", "scripts.demo_grafo"], cwd=raiz, capture_output=True, text=True,
        timeout=120, check=False,
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.index("seif_init") < r.stdout.index("seif_key_generate") < r.stdout.index("seif_sign")


def test_condicoes_nao_seguem_symlink_para_fora_do_workspace(tmp_path: Path):
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "fora.txt").write_text("x")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "dentro.txt").write_text("x")
    (ws / "elo.txt").symlink_to(fora / "fora.txt")
    (ws / "dir_elo").symlink_to(fora, target_is_directory=True)
    (ws / "elo_interno.txt").symlink_to(ws / "dentro.txt")
    ctx = ContextoCondicao(ws)
    assert not avaliar({"existe": "elo.txt"}, ctx)
    assert not avaliar({"existe": "dir_elo"}, ctx)
    assert not avaliar({"existe": "dir_elo/fora.txt"}, ctx)
    assert not avaliar({"glob": "dir_elo/*"}, ctx)
    assert not avaliar({"glob": "elo.txt"}, ctx)
    # Símbolo para dentro do workspace continua valendo; e o glob recursivo acha só o interno.
    assert avaliar({"existe": "elo_interno.txt"}, ctx)
    assert avaliar({"glob": "**/*.txt"}, ctx)
    (ws / "dentro.txt").unlink()
    (ws / "elo_interno.txt").unlink()
    assert not avaliar({"glob": "**/*.txt"}, ctx)  # só sobraram os que apontam para fora


def test_recusa_humana_vai_a_unknowns_e_ao_texto_de_instrucoes(sessao, projeto_isolado, tmp_path):
    c = cenario_ancoragem(sessao, projeto_isolado)
    guarda = []
    sessao.commit()
    agente = construir_agente(
        c.agente.id, "o", sessao=sessao, model_factory=fabrica([fim()], guarda),
        provedores=c.provedores(),
    )
    pausa = executar(agente, workspace(tmp_path, "lite"))
    assert pausa["__interrupt__"][0].value["tool"] == "estr"
    final = agente.invoke(recusar(), cfg("a1"))
    aviso = "O passo 'estrutura' do fluxo 'ancoragem' foi recusado pelo operador."
    assert c.despachos["estr"] == 0 and final["fluxo_status"] == "recusado"
    assert aviso in final["unknowns"]
    assert guarda[0].chamadas == 1  # a recusa não bloqueia: o modelo roda, mas sabe do aviso
    assert aviso in " ".join(str(m.content) for m in guarda[0].vistas)
