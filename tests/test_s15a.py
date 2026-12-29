"""S15a: posição de recursos de contexto (E1) e seletor euclidiano que só reordena (E2)."""

from __future__ import annotations

import math

import pytest
import yaml
from helpers_agente import Cenario, FakeChat, cfg, entrada, fim

from langchain_seif.contexto import PastaResolver, Resolucao
from langchain_seif.contexto_testes import rodar_testes
from langchain_seif.database import criar_sessao_local
from langchain_seif.espacial import ler_posicao, pontuar, reordenar
from langchain_seif.graph import construir_agente

DICA = {"espacial": {"espaco": "contexto", "ator": {"x": 0, "z": 0}, "agente": {"x": 10, "z": 0}}}


def escrever(pasta, nome, texto, espacial=None):
    pasta.mkdir(parents=True, exist_ok=True)
    cabecalho = f"---\n{yaml.safe_dump({'espacial': espacial}).strip()}\n---\n" if espacial else ""
    (pasta / nome).write_text(cabecalho + texto, encoding="utf-8")


@pytest.fixture
def contexto(projeto_isolado):
    pasta = projeto_isolado / "context" / "guia" / "orientar"
    escrever(pasta, "a-longe.md", "# Longe\n", {"espaco": "contexto", "location": {"x": 30, "z": 0}, "gravity": 1})
    escrever(pasta, "b-sem-posicao.md", "# Sem posição\n")
    escrever(pasta, "c-perto.md", "# Perto\n")
    (pasta / ".espacial.yaml").write_text(yaml.safe_dump({"espaco": "contexto", "recursos": {
        "c-perto.md": {"location": {"x": 1, "z": 0}, "gravity": 1},
        "a-longe.md": {"location": {"x": 0, "z": 0}, "gravity": 9},  # o front matter vence
    }}))
    return projeto_isolado


def test_posicao_valida_e_invalida():
    assert ler_posicao({"espaco": "contexto", "location": {"x": 1, "z": 2}, "gravity": 1, "nexusId": "n1"}).nexus_id == "n1"
    for ruim in ({"location": {"x": 1, "z": 2}}, {"espaco": "c", "location": {"x": "1", "z": 2}},
                 {"espaco": "c", "location": {"x": math.nan, "z": 0}}, {"espaco": "c", "location": {"x": 0, "z": 0}, "gravity": -1},
                 {"espaco": "c", "location": {"x": True, "z": 0}}, "texto", None):
        assert ler_posicao(ruim) is None
    posicao = ler_posicao({"espaco": "c", "location": {"x": 3, "z": 4}, "gravity": 2, "magnetism": 1})
    assert pontuar(posicao, (0, 0), (3, 4)) == pytest.approx(2 / 6 + 1 / 1)


def test_pasta_le_posicoes_do_front_matter_e_do_arquivo_da_pasta(contexto):
    resolucao = PastaResolver(contexto).resolver_contexto("guia", "orientar", "")
    por_nome = {f["caminho"].rsplit("/", 1)[-1]: f.get("espacial") for f in resolucao.fontes}
    assert por_nome["a-longe.md"]["location"] == {"x": 30.0, "z": 0.0}  # front matter vence
    assert por_nome["c-perto.md"]["location"] == {"x": 1.0, "z": 0.0}
    assert por_nome["b-sem-posicao.md"] is None
    assert "espacial" not in resolucao.messages[0]["content"]  # posição não vira conteúdo do modelo


def test_seletor_so_reordena_os_posicionados_entre_si(contexto):
    resolucao = PastaResolver(contexto).resolver_contexto("guia", "orientar", "pergunta")
    antes = [f["caminho"] for f in resolucao.fontes]
    assert reordenar(resolucao, {}) is None and [f["caminho"] for f in resolucao.fontes] == antes  # sem dica
    evidencia = reordenar(resolucao, DICA)
    depois = [f["caminho"].rsplit("/", 1)[-1] for f in resolucao.fontes]
    assert depois == ["c-perto.md", "b-sem-posicao.md", "a-longe.md"]  # o sem posição não sai do lugar
    assert evidencia == {"aplicado": True, "formula": "g/(1+d_ator) + m/(1+d_agente)", "espaco": "contexto",
                         "reordenadas": 2, "fora_do_espaco": 0, "mudou": True}
    assert sorted(antes) == sorted(f["caminho"] for f in resolucao.fontes)  # nada entra nem sai
    assert resolucao.messages[-1]["content"] == "pergunta"  # a entrada do usuário fica por último
    assert "c-perto.md" in resolucao.messages[0]["content"] and resolucao.fontes[0]["espacial"]["score"] > 0


def test_empate_estavel_e_noop_com_dica_invalida():
    fontes = [{"caminho": n, "espacial": {"espaco": "contexto", "location": {"x": 1, "z": 0}, "gravity": 1}}
              for n in "xyz"]
    resolucao = Resolucao("OK", [{"role": "user", "content": n} for n in "xyz"], fontes, [])
    reordenar(resolucao, DICA)
    assert [f["caminho"] for f in resolucao.fontes] == ["x", "y", "z"]
    assert reordenar(resolucao, {"espacial": {"ator": {"x": 0}}}) is None
    sem_espaco = {"espacial": {k: v for k, v in DICA["espacial"].items() if k != "espaco"}}
    assert reordenar(resolucao, sem_espaco) is None


# --------------------------------------------------------------------------- S15a.1: espaço, nexus e limites


def _resolucao(*itens):
    fontes = [{"caminho": nome, "espacial": espacial} for nome, espacial in itens]
    return Resolucao("OK", [{"role": "user", "content": nome} for nome, _ in itens], fontes, [])


def _pos(espaco, x, gravity=1, nexus=None):
    bloco = {"espaco": espaco, "location": {"x": x, "z": 0}, "gravity": gravity}
    return {**bloco, "nexusId": nexus} if nexus else bloco


def test_dois_espacos_na_mesma_resolucao_nao_se_misturam():
    # "layout" está mais perto do ator, mas é outro espaço: não é pontuado nem se move.
    resolucao = _resolucao(("ctx-longe", _pos("contexto", 20)), ("layout-perto", _pos("layout", 0, gravity=50)),
                           ("ctx-perto", _pos("contexto", 1)))
    evidencia = reordenar(resolucao, DICA)
    assert [f["caminho"] for f in resolucao.fontes] == ["ctx-perto", "layout-perto", "ctx-longe"]
    assert evidencia["reordenadas"] == 2 and evidencia["fora_do_espaco"] == 1 and evidencia["espaco"] == "contexto"
    assert "score" not in resolucao.fontes[1]["espacial"]
    so_layout = reordenar(_resolucao(("a", _pos("contexto", 5)), ("b", _pos("contexto", 1))),
                          {"espacial": {**DICA["espacial"], "espaco": "layout"}})
    assert so_layout is None  # nenhum recurso do espaço pedido: no-op


def test_nexus_diferente_fica_fora_da_pontuacao():
    itens = (("n1-longe", _pos("contexto", 20, nexus="n1")), ("n2-perto", _pos("contexto", 0, gravity=50, nexus="n2")),
             ("n1-perto", _pos("contexto", 1, nexus="n1")), ("sem-nexus", _pos("contexto", 0, gravity=99)))
    resolucao = _resolucao(*itens)
    evidencia = reordenar(resolucao, {"espacial": {**DICA["espacial"], "nexusId": "n1"}})
    assert [f["caminho"] for f in resolucao.fontes] == ["n1-perto", "n2-perto", "n1-longe", "sem-nexus"]
    assert evidencia["nexusId"] == "n1" and evidencia["reordenadas"] == 2 and evidencia["fora_do_espaco"] == 2
    # Sem nexus na dica, só o recurso sem nexus é elegível: sozinho, nada muda de lugar.
    sem_nexus = _resolucao(*itens)
    evidencia = reordenar(sem_nexus, DICA)
    assert [f["caminho"] for f in sem_nexus.fontes] == [nome for nome, _ in itens]
    assert evidencia["reordenadas"] == 1 and evidencia["mudou"] is False


def test_limites_do_engine_na_posicao_nos_pesos_e_na_dica():
    assert ler_posicao(_pos("contexto", 100, gravity=100)) is not None
    for ruim in (_pos("contexto", 100.5), _pos("contexto", -101), _pos("contexto", 0, gravity=100.1),
                 {"espaco": "contexto", "location": {"x": 0, "z": 0}, "magnetism": 101}):
        assert ler_posicao(ruim) is None
    resolucao = _resolucao(("a", _pos("contexto", 5)), ("b", _pos("contexto", 1)))
    for ator in ({"x": 101, "z": 0}, {"x": 0, "z": -100.01}):
        assert reordenar(resolucao, {"espacial": {**DICA["espacial"], "ator": ator}}) is None
    assert reordenar(resolucao, {"espacial": {**DICA["espacial"], "nexusId": ""}}) is None
    assert [f["caminho"] for f in resolucao.fontes] == ["a", "b"]


def test_pesos_ausentes_valem_um_e_zero_e_preservado():
    bloco = {"espaco": "contexto", "location": {"x": 1, "z": 0}}
    posicao = ler_posicao(bloco)
    assert (posicao.gravity, posicao.magnetism) == (1, 1)
    posicao = ler_posicao({**bloco, "gravity": 0})
    assert (posicao.gravity, posicao.magnetism) == (0, 1)


@pytest.mark.parametrize("alteracao", [
    {"location": {"x": "inválido", "z": 0}},
    {"location": {"x": 10 ** 400, "z": 0}},
    {"magnetism": None},
])
def test_posicao_invalida_no_mesmo_escopo_preserva_a_resolucao(alteracao):
    dica = {"espacial": {**DICA["espacial"], "nexusId": "n1"}}
    invalida = {**_pos("contexto", 0, nexus="n1"), **alteracao}
    resolucao = _resolucao(("longe", _pos("contexto", 20, nexus="n1")),
                           ("perto", _pos("contexto", 1, nexus="n1")), ("invalida", invalida))
    fontes, mensagens = resolucao.fontes[:], resolucao.messages[:]
    assert reordenar(resolucao, dica) == {"aplicado": False, "motivo": "posicao_invalida"}
    assert resolucao.fontes == fontes and resolucao.messages == mensagens

    for outro_escopo in ({"espaco": "layout"}, {"nexusId": "n2"}):
        resolucao.fontes[-1] = {"caminho": "invalida", "espacial": {**invalida, **outro_escopo}}
        assert reordenar(resolucao, dica)["aplicado"]
        resolucao.fontes[:], resolucao.messages[:] = fontes, mensagens


@pytest.mark.parametrize("origem", ["front matter", "sidecar"])
def test_pasta_preserva_declaracao_invalida_ate_o_seletor(contexto, origem):
    pasta = contexto / "context" / "guia" / "orientar"
    if origem == "front matter":
        escrever(pasta, "a-longe.md", "# Longe\n", {"espaco": "contexto", "location": {"x": 101, "z": 0}})
    else:
        arquivo = pasta / ".espacial.yaml"
        dados = yaml.safe_load(arquivo.read_text())
        dados["recursos"]["c-perto.md"]["gravity"] = False
        arquivo.write_text(yaml.safe_dump(dados))
    resolucao = PastaResolver(contexto).resolver_contexto("guia", "orientar", "")
    assert "espacial" not in resolucao.fontes[1]
    assert reordenar(resolucao, DICA) == {"aplicado": False, "motivo": "posicao_invalida"}


def test_agente_aplica_a_dica_de_execucao_e_registra_a_evidencia(contexto):
    with criar_sessao_local()() as sessao:
        c = Cenario(sessao, consumer="guia")
        c.objetivo.nome = "orientar"
        c.tool("ler")
        sessao.commit()
        sem = construir_agente(c.agente.id, "orientar", sessao=sessao, model_factory=lambda _a: FakeChat(messages=iter([fim()])),
                               provedores=c.provedores()).invoke(entrada("oi"), cfg("e0"))
        assert "espacial" not in sem["context_ref"]
        com_entrada = {**entrada("oi"), "inputs": {"input": "oi", **DICA}}
        estado = construir_agente(c.agente.id, "orientar", sessao=sessao,
                                  model_factory=lambda _a: FakeChat(messages=iter([fim()])),
                                  provedores=c.provedores()).invoke(com_entrada, cfg("e1"))
    assert estado["context_ref"]["espacial"]["aplicado"] is True
    assert estado["context_ref"]["fontes"][0]["caminho"].endswith("c-perto.md")


def test_teste_de_contexto_com_caso_espacial(contexto):
    testes = contexto / "context" / "tests"
    testes.mkdir()
    (testes / "espacial.yaml").write_text(yaml.safe_dump({
        "consumer": "guia", "objetivo": "orientar", "espacial": DICA["espacial"],
        "ordem_esperada": ["c-perto.md", "a-longe.md"], "obrigatorio": True}))
    (testes / "sem-dica.yaml").write_text(yaml.safe_dump({
        "consumer": "guia", "objetivo": "orientar", "ordem_esperada": ["c-perto.md", "a-longe.md"]}))
    resultados = {r.arquivo.rsplit("/", 1)[-1]: r for r in rodar_testes(contexto, lambda _c: PastaResolver(contexto))}
    assert resultados["espacial.yaml"].ok, resultados["espacial.yaml"].falhas
    assert not resultados["sem-dica.yaml"].ok  # sem a dica, a ordem é a da pasta
    assert "ordem diferente" in resultados["sem-dica.yaml"].falhas[0]


def test_release_leva_a_posicao_do_recurso_e_nao_a_do_ator(tmp_path):
    from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo

    from langchain_seif.database import fechar_engines_projeto
    from langchain_seif.release import RuntimeRelease
    from langchain_seif.release_build import construir_release
    from langchain_seif.runtime import verificar_release

    raiz = (tmp_path / "exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    try:
        pasta_ctx = raiz / "context" / "atendimento" / "responder"
        (pasta_ctx / ".espacial.yaml").write_text(yaml.safe_dump({"espaco": "contexto", "recursos": {
            "politica.md": {"location": {"x": 0, "z": 0}, "gravity": 1}}}))
        with criar_sessao_local()() as sessao:
            pasta, manifesto = construir_release(sessao, raiz, equipe_id, destino=tmp_path / "rel",
                                                 runtime=RuntimeRelease(**RUNTIME_FIXO))
        assert "context/atendimento/responder/espacial.yaml" in {a.caminho for a in manifesto.artefatos}
        assert "ator" not in (pasta / "release.json").read_text()
        verificar_release(pasta)
        from langchain_seif.contexto import PastaResolver as Pasta

        fontes = Pasta(pasta / "artefatos").resolver_contexto("atendimento", "responder", "").fontes
        assert next(f for f in fontes if f["caminho"].endswith("politica.md"))["espacial"]["gravity"] == 1.0
    finally:
        fechar_engines_projeto(str(raiz))


@pytest.mark.parametrize("x", [2, 101])
def test_seif_files_le_a_posicao_do_front_matter(tmp_path, x):
    import shutil
    from pathlib import Path

    from langchain_seif.adaptadores.seif_files import SeifFilesResolver

    fixture = Path(__file__).resolve().parent / "fixtures" / "seif-files" / "kit-exemplo"
    kit = tmp_path / "kits" / "exemplo"
    shutil.copytree(fixture, kit)
    alvo = next(p for p in sorted((kit / "knowledge").rglob("*.md")))
    texto = alvo.read_text()
    meta, separador, corpo = texto[4:].partition("\n---\n") if texto.startswith("---\n") else ("", "", texto)
    dados = (yaml.safe_load(meta) or {}) if separador else {}
    dados["espacial"] = {"espaco": "contexto", "location": {"x": x, "z": 2}, "gravity": 1}
    alvo.write_text(f"---\n{yaml.safe_dump(dados)}---\n{corpo}")
    resolver = SeifFilesResolver(tmp_path, raiz="kits/exemplo")
    consumer, objetivos = next(iter(resolver.consumidores().items()))
    for objetivo in objetivos:
        resolucao = resolver.resolver_contexto(consumer, objetivo, "")
        fonte = next((f for f in resolucao.fontes if f["caminho"].endswith(alvo.name)), None)
        if fonte is not None:
            if x == 2:
                assert fonte["espacial"]["location"] == {"x": 2.0, "z": 2.0}
            else:
                assert reordenar(resolucao, DICA) == {"aplicado": False, "motivo": "posicao_invalida"}
            return
    pytest.skip("o arquivo alterado não entra em nenhum par do kit de exemplo")
