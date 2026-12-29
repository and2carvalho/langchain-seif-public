"""Fatia G: views do projeto (``seif.view.v1``), exportação ``seif.view-app.v1`` e source types do langchain-seif.

Cobre o validador do servidor (R1 a R7, R12, R14, R15), a rota ``PUT /api/projeto/views/{id}``, o descritor, o aceite
local da view que declara exposição de evidências, a exportação (CLI e HTTP) e os quatro source types.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from helpers_aprovacao import novo_aprovador
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from typer.testing import CliRunner

from langchain_seif import views as V
from langchain_seif import views_export as E
from langchain_seif import views_source_types as T
from langchain_seif.cli import app as cli
from langchain_seif.config import get_settings
from langchain_seif.database import (
    criar_sessao_local,
    fechar_engines_projeto,
    sessao_somente_leitura,
)
from langchain_seif.descritor import descrever_projeto
from langchain_seif.grafo_recursos import grafo_de_recursos
from langchain_seif.main import app
from langchain_seif.operacoes import operacoes_declaradas, rotas_http_declaradas

RAIZ_REPO = Path(__file__).resolve().parents[1]
PASTA_SCHEMAS = RAIZ_REPO / "src" / "langchain_seif" / "contratos" / "view" / "v1"
OPERADOR, OBSERVADOR, CONSUMIDOR = "op-g-teste", "ob-g-teste", "co-g-teste"
REF = "project:lcs:exemplo"  # o projeto de exemplo se chama "exemplo"
runner = CliRunner()


def _sha(caminho: Path) -> str:
    return "sha256:" + hashlib.sha256(caminho.read_bytes()).hexdigest()


def manifesto(**mudancas) -> dict:
    """Uma view válida do projeto de exemplo: grafo da equipe e uma nota."""
    base = {
        "schema": "seif.view.v1", "id": "visao-geral", "version": 1, "title": "Visão geral",
        "compat": {"renderer": "1.0.0", "components": {"resource-graph": "1.0.0", "text": "1.0.0"}},
        "project": {"ref": "project:lcs:exemplo"},
        "sources": {"grafo": {"type": T.ID_GRAFO, "binding": "exemplo-lcs"}},
        "views": [{"id": "principal", "title": "Principal", "layout": {"columns": 24, "items": [
            {"panel": "grafo-da-equipe", "col": 0, "row": 0, "width": 16, "height": 8},
            {"panel": "nota", "col": 16, "row": 0, "width": 8, "height": 8}]}}],
        "panels": [
            {"id": "grafo-da-equipe", "title": "Equipe", "component": "resource-graph", "version": "1.0.0",
             "source": "grafo", "output": "graph", "options": {"layout": "layered"}},
            {"id": "nota", "title": "Nota", "component": "text", "version": "1.0.0",
             "options": {"content": "Leitura do projeto."}}],
    }
    base.update(mudancas)
    return base


def codigos(m) -> set[str]:
    return {v["codigo"] for v in V.validar_manifesto(m)}


# --------------------------------------------------------------------------- contrato vendorizado


def test_schemas_vendorizados_batem_com_o_digest_registrado():
    registro = json.loads((PASTA_SCHEMAS / "DIGESTS.json").read_text(encoding="utf-8"))
    arquivos = {p.name for p in PASTA_SCHEMAS.glob("*.schema.json")}
    assert arquivos == set(registro["arquivos"]) == set(V.ARQUIVOS_DE_SCHEMA)
    for nome, entrada in registro["arquivos"].items():
        assert _sha(PASTA_SCHEMAS / nome) == entrada["sha256"], f"{nome} mudou: atualize DIGESTS.json de propósito"
        if entrada["sha256"] != entrada["origem_sha256"]:
            assert entrada["alteracao"]


def _sem_description(valor):
    """O schema sem nenhum ``description``: o que validação nenhuma lê."""
    if isinstance(valor, dict):
        return {k: _sem_description(v) for k, v in valor.items() if k != "description"}
    if isinstance(valor, list):
        return [_sem_description(v) for v in valor]
    return valor


def test_schemas_vendorizados_batem_com_a_origem_quando_ela_existe():
    """Opt-in: ``SEIF_SCHEMA_VIEW_DIR`` aponta para ``seif-schema/experiments/view``. Sem ela não confere a origem."""
    variavel = os.environ.get("SEIF_SCHEMA_VIEW_DIR")
    if not variavel or not (Path(variavel) / "view-v1.schema.json").is_file():
        pytest.skip("SEIF_SCHEMA_VIEW_DIR não aponta para seif-schema/experiments/view")
    pasta = Path(variavel)
    registro = json.loads((PASTA_SCHEMAS / "DIGESTS.json").read_text(encoding="utf-8"))
    for nome, entrada in registro["arquivos"].items():
        if _sha(pasta / nome) != entrada["origem_sha256"]:
            pytest.skip(f"a origem avançou desde o commit {registro['commit']}: {nome}")
        if entrada["sha256"] == entrada["origem_sha256"]:
            continue
        copia = json.loads((PASTA_SCHEMAS / nome).read_text(encoding="utf-8"))
        origem = json.loads((pasta / nome).read_text(encoding="utf-8"))
        assert _sem_description(copia) == _sem_description(origem), nome  # só texto de description difere


def test_schemas_vao_no_pacote_instalavel():
    pyproject = (RAIZ_REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert "contratos/view/v1/*.json" in pyproject
    assert '"jsonschema"' in pyproject.split("[dependency-groups]")[0]


# --------------------------------------------------------------------------- leitura (R1, R2, R3)


def test_yaml_e_json_do_mesmo_valor_tem_o_mesmo_digest():
    m = manifesto()
    como_yaml = V.ler_arquivo_de_view(V.texto_yaml(m).encode(), "a.view.yaml")
    como_json = V.ler_arquivo_de_view(json.dumps(m).encode(), "a.view.json")
    assert como_yaml == como_json == m
    assert V.digest_do_valor(como_yaml) == V.digest_do_valor(como_json)
    assert V.digest_do_valor({"b": 1, "a": [True, None, "é"]}) == V.digest_do_valor({"a": [True, None, "é"], "b": 1})


@pytest.mark.parametrize(("numero", "texto"), [
    (1.0, "1"), (0.5, "0.5"), (100.0, "100"), (1e21, "1e+21"), (1.5e-7, "1.5e-7"), (0.000001, "0.000001"),
    (-2.5, "-2.5"), (1e22, "1e+22"), (123456789012345680000.0, "123456789012345680000"),
])
def test_jcs_escreve_numeros_como_o_ecmascript(numero, texto):
    assert V.jcs({"n": numero}) == ('{"n":' + texto + "}").encode()


@pytest.mark.parametrize("texto", [
    "a: 1\na: 2\n", "a: &x 1\nb: *x\n", "a: !!str 1\n", "<<: {a: 1}\n", "1: a\n", "a: .inf\n", "a: 1\n---\nb: 2\n",
    "on: 1\n", "Yes: 1\n", "a:\n  n: 1\n", "a: 9007199254740993\n", "a: 1e-999\n",
])
def test_leitura_estrita_recusa(texto):
    with pytest.raises(V.ViewInvalida) as exc:
        V.ler_arquivo_de_view(texto.encode(), "a.view.yaml")
    assert {v["codigo"] for v in exc.value.violacoes} == {"R1"}


def test_leitura_yaml_12_e_json():
    assert V.ler_yaml("a: yes\nb: 2026-12-05\nc: 010\nd: 0o10\ne: 0x1F\nf: null\ng: ~\nh: 1.5\n") == {
        "a": "yes", "b": "2026-12-05", "c": 10, "d": 8, "e": 31, "f": None, "g": None, "h": 1.5}
    with pytest.raises(V.ViewInvalida):
        V.ler_arquivo_de_view(b'{"a": 1, "a": 2}', "a.view.json")
    with pytest.raises(V.ViewInvalida):
        V.ler_arquivo_de_view(b"\xef\xbb\xbf{}", "a.view.json")
    with pytest.raises(V.ViewInvalida):
        V.ler_arquivo_de_view(b'{"a": NaN}', "a.view.json")
    with pytest.raises(V.ViewInvalida) as exc:
        V.ler_arquivo_de_view(b"x" * (V.LIMITE_ARQUIVO + 1), "a.view.yaml")
    assert exc.value.violacoes[0]["codigo"] == "R2"


# --------------------------------------------------------------------------- R7 (os casos da spec)

INERTES = ["x < 5", "Treino - etapa 2", "Custo -5%", "pré-treino", "P&D", "node", "Python", "project:lcs:exemplo-2",
           "Visão geral", "Leitura do projeto.", "Grafo (equipe)"]
NAO_INERTES = ["https://exemplo.com", "javascript:alert(1)", "Base data: 2026", "/etc/passwd", "~/x", "C:\\x", "a/../b",
               "ls; rm", "a | b", "x && y", "`id`", "$(id)", "${HOME}", "a > b", "node -e 1", "Modo -rápido", "deno eval x",
               "Node pool", "<script>", "<!-- x", "a\x07b", "#!/bin/sh\nx", "ver /" + "Users/a/b", "CMD /c dir"]


@pytest.mark.parametrize("texto", INERTES)
def test_r7_texto_inerte(texto):
    assert V.motivo_de_texto_nao_inerte(texto) is None, texto


@pytest.mark.parametrize("texto", NAO_INERTES)
def test_r7_texto_nao_inerte(texto):
    assert V.motivo_de_texto_nao_inerte(texto) is not None, texto


def test_r7_em_expressao_regular_a_barra_vertical_e_alternancia():
    assert V.motivo_de_texto_nao_inerte("^(a|b)$") is not None
    assert V.motivo_de_texto_nao_inerte("^(a|b)$", expressao_regular=True) is None


def test_r7_chave_de_credencial_e_texto_em_options():
    assert codigos(manifesto(sources={"grafo": {"type": T.ID_GRAFO, "binding": "x", "params": {"api_key": "x"}}})) == {"R7"}
    m = manifesto()
    m["panels"][1]["options"]["content"] = "veja https://exemplo.com"
    assert codigos(m) == {"R7"}


# --------------------------------------------------------------------------- R4, R5, R6, R12, R14, R15


def test_manifesto_valido_passa():
    assert V.validar_manifesto(manifesto()) == []


def test_schema_recusa_e_para():
    m = manifesto()
    m["views"][0]["layout"]["columns"] = 12
    assert codigos(m) == {"SCHEMA"}
    assert codigos("texto") == {"SCHEMA"}


def _com(mudanca) -> dict:
    m = copy.deepcopy(manifesto())
    mudanca(m)
    return m


@pytest.mark.parametrize(("regra", "mudanca"), [
    ("R4", lambda m: m["panels"].append(copy.deepcopy(m["panels"][1]))),
    ("R5", lambda m: m["panels"][0].update(source="inexistente")),
    ("R5", lambda m: m["views"][0]["layout"]["items"].append({"panel": "fantasma", "col": 0, "row": 8, "width": 1, "height": 1})),
    ("R5", lambda m: m["panels"].append({"id": "solto", "component": "text", "version": "1.0.0", "options": {"content": "x"}})),
    ("R5", lambda m: m.update(perspectives=[{"id": "p", "title": "P", "views": ["nada"]}])),
    ("R5", lambda m: m.update(operations=[{"id": "op", "ref": {"source": "nada", "id": "projeto.grafo.ler"}}])),
    ("R6", lambda m: m["views"][0]["layout"]["items"][1].update(col=10)),
    ("R6", lambda m: m["views"][0]["layout"]["items"][1].update(col=20)),
    ("R6", lambda m: m["views"][0]["layout"].update(tabs=[{"id": "t", "title": "T"}])),
    ("R12", lambda m: m["compat"]["components"].pop("text")),
    ("R12", lambda m: m["compat"]["components"].update(text="1.2.0")),
    ("R14", lambda m: m.update(variables=[{"id": "v", "type": "enum", "options": ["a", "b"], "default": "c"}])),
    ("R15", lambda m: m.update(interactions=[
        {"id": "i1", "panel": "grafo-da-equipe", "trigger": "select", "do": "select", "target": "grafo-da-equipe"}])),
])
def test_regras_semanticas(regra, mudanca):
    assert regra in codigos(_com(mudanca))


# --------------------------------------------------------------------------- projeto de exemplo, API e aceite


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "pasta-exemplo").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


@pytest.fixture
def servidor(monkeypatch, exemplo):
    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("OBSERVER_TOKEN", OBSERVADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    get_settings.cache_clear()
    cliente = TestClient(app)
    cliente.raiz = exemplo[0]
    cliente.token_aprovador = novo_aprovador(exemplo[0])
    yield cliente
    get_settings.cache_clear()


def _put(cliente, view_id, corpo, token=OPERADOR):
    cabecalhos = {"X-Operator-Token": token} if token else {}
    return cliente.put(f"/api/projeto/views/{view_id}", json=corpo, headers=cabecalhos)


def _erro(resposta) -> dict:
    corpo = resposta.json()
    return corpo["detail"]["erro"] if "detail" in corpo else corpo["erro"]


def _descritor(cliente) -> dict:
    resposta = cliente.get("/api/projeto/descritor?preflight=false", headers={"X-Observer-Token": OBSERVADOR})
    assert resposta.status_code == 200, resposta.text
    return resposta.json()


def test_put_view_exige_operador(servidor):
    corpo = {"manifesto": manifesto(), "digest_esperado": None}
    assert _put(servidor, "visao-geral", corpo, token=None).status_code == 401
    assert _put(servidor, "visao-geral", corpo, token="errado").status_code == 401
    for outro in (OBSERVADOR, CONSUMIDOR, servidor.token_aprovador):
        resposta = _put(servidor, "visao-geral", corpo, token=outro)
        assert resposta.status_code == 403 and resposta.json()["erro"]["codigo"] == "PAPEL_INVALIDO"
    assert not (servidor.raiz / "views").exists()


def test_put_view_grava_yaml_e_o_descritor_le(servidor):
    m = manifesto()
    resposta = _put(servidor, "visao-geral", {"manifesto": m, "digest_esperado": None})
    assert resposta.status_code == 200, resposta.text
    dados = resposta.json()
    assert dados["arquivo"] == "views/visao-geral.view.yaml" and dados["digest"] == V.digest_do_valor(m)
    assert dados["aceite_pendente"] is False and dados["comando_de_aceite"] is None
    arquivo = servidor.raiz / "views" / "visao-geral.view.yaml"
    assert V.ler_arquivo_de_view(arquivo.read_bytes(), arquivo.name) == m
    descritor = _descritor(servidor)
    [item] = descritor["views"]
    assert item["id"] == "visao-geral" and item["valida"] and item["digest"] == dados["digest"]
    assert item["manifesto"] == m and item["aceite_local"] is False and item["codigos"] == []
    assert "views/visao-geral.view.yaml" not in descritor["aceites"]["pendentes"]
    assert any(op["id"] == "view.salvar" for op in descritor["operations"])
    auditoria = (servidor.raiz / ".langchain-seif" / "auditoria.jsonl").read_text(encoding="utf-8")
    assert "view.gravada" in auditoria and "visao-geral" in auditoria


def test_put_view_recusa_invalida_sem_gravar(servidor):
    ruim = manifesto()
    ruim["panels"][1]["options"]["content"] = "ls; rm -rf x"
    resposta = _put(servidor, "visao-geral", {"manifesto": ruim, "digest_esperado": None})
    assert resposta.status_code == 422
    erro = resposta.json()["detail"]["erro"] if "detail" in resposta.json() else resposta.json()["erro"]
    assert erro["codigo"] == "view_invalida" and {v["codigo"] for v in erro["violacoes"]} == {"R7"}
    assert not (servidor.raiz / "views").exists()
    outro_id = _put(servidor, "outra", {"manifesto": manifesto(), "digest_esperado": None})
    assert outro_id.status_code == 422 and not (servidor.raiz / "views").exists()
    assert _put(servidor, "Maiuscula", {"manifesto": manifesto(id="Maiuscula"), "digest_esperado": None}).status_code == 422
    assert _put(servidor, "visao-geral", {"manifesto": manifesto(), "digest_esperado": None, "x": 1}).status_code == 422


def test_put_view_conflito_e_versao(servidor):
    primeira = _put(servidor, "visao-geral", {"manifesto": manifesto(), "digest_esperado": None}).json()
    # criar de novo sem o digest lido
    assert _put(servidor, "visao-geral", {"manifesto": manifesto(version=2), "digest_esperado": None}).status_code == 409
    # digest velho
    assert _put(servidor, "visao-geral", {"manifesto": manifesto(version=2), "digest_esperado": "sha256:" + "0" * 64}).status_code == 409
    # mesma versão com outro conteúdo
    mudou = manifesto(title="Outro título")
    assert _put(servidor, "visao-geral", {"manifesto": mudou, "digest_esperado": primeira["digest"]}).status_code == 409
    # versão que diminui
    segunda = _put(servidor, "visao-geral", {"manifesto": manifesto(version=3, title="Outro"), "digest_esperado": primeira["digest"]})
    assert segunda.status_code == 200 and segunda.json()["digest_anterior"] == primeira["digest"]
    menor = _put(servidor, "visao-geral", {"manifesto": manifesto(version=2), "digest_esperado": segunda.json()["digest"]})
    assert menor.status_code == 409
    # regravar o mesmo conteúdo é idempotente
    de_novo = _put(servidor, "visao-geral", {"manifesto": manifesto(version=3, title="Outro"),
                                             "digest_esperado": segunda.json()["digest"]})
    assert de_novo.status_code == 200 and de_novo.json()["digest"] == segunda.json()["digest"]


def test_view_com_exposicao_de_evidencias_e_arquivo_de_seguranca(servidor):
    resposta = _put(servidor, "evidencias", {"manifesto": manifesto(id="evidencias", exposure={"evidence": "summary"}),
                                              "digest_esperado": None})
    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["aceite_local"] and dados["aceite_pendente"] is True
    assert dados["comando_de_aceite"] == (
        'langchain-seif projeto aceitar --arquivo views/evidencias.view.yaml --motivo "<motivo>"')
    descritor = _descritor(servidor)
    assert "views/evidencias.view.yaml" in descritor["aceites"]["pendentes"]
    assert any(p["tipo"] == "aceite" and p["ref"] == "views/evidencias.view.yaml" for p in descritor["pendente"])
    # exposure none não é exposição: arquivo comum, sem aceite
    sem = _put(servidor, "sem-evidencias", {"manifesto": manifesto(id="sem-evidencias", exposure={"evidence": "none"}),
                                             "digest_esperado": None}).json()
    assert sem["aceite_local"] is False and sem["aceite_pendente"] is False


def test_aceite_local_da_view_vai_pela_cli_e_fecha_a_pendencia(servidor):
    from langchain_seif.aceites import registrar_aceite

    _put(servidor, "evidencias", {"manifesto": manifesto(id="evidencias", exposure={"evidence": "full"}),
                                  "digest_esperado": None})
    with criar_sessao_local()() as sessao:
        registrar_aceite(servidor.raiz, ["views/evidencias.view.yaml"], quem="teste", motivo="revisada", sessao=sessao)
    assert "views/evidencias.view.yaml" not in _descritor(servidor)["aceites"]["pendentes"]
    novo = manifesto(id="evidencias", exposure={"evidence": "full"}, version=2, title="Evidências")
    digest = V.digest_do_valor(manifesto(id="evidencias", exposure={"evidence": "full"}))
    resposta = _put(servidor, "evidencias", {"manifesto": novo, "digest_esperado": digest})
    assert resposta.json()["aceite_pendente"] is True  # editar de novo volta a exigir o aceite


def test_o_arquivo_de_view_nao_entra_no_release(exemplo):
    from langchain_seif.release import RuntimeRelease
    from langchain_seif.release_build import construir_release

    raiz, equipe_id = exemplo
    with criar_sessao_local()() as sessao:
        _, manifesto1 = construir_release(sessao, raiz, equipe_id, runtime=RuntimeRelease(**RUNTIME_FIXO))
    V.gravar_view(raiz, "visao-geral", manifesto(), None, project_ref=REF)
    with criar_sessao_local()() as sessao:
        pasta2, manifesto2 = construir_release(sessao, raiz, equipe_id, runtime=RuntimeRelease(**RUNTIME_FIXO))
    assert manifesto1.digest == manifesto2.digest
    assert not list(Path(pasta2).rglob("*.view.*"))


def test_descritor_lista_view_ilegivel_com_codigos(exemplo):
    raiz, _ = exemplo
    (raiz / "views").mkdir()
    (raiz / "views" / "a.view.yaml").write_text("a: 1\na: 2\n", encoding="utf-8")
    (raiz / "views" / "b.view.yaml").write_text(V.texto_yaml(manifesto(id="b")), encoding="utf-8")
    (raiz / "views" / "c.txt").write_text("fora", encoding="utf-8")
    with sessao_somente_leitura(raiz) as sessao:
        descritor = descrever_projeto(sessao, raiz, {"nome": "exemplo", "formato_versao": 1}, com_preflight=False)
    ruim, boa = descritor["views"]
    assert ruim["valida"] is False and ruim["codigos"] == ["R1"] and ruim["id"] is None and "manifesto" not in ruim
    assert boa["valida"] and boa["id"] == "b"


def test_descritor_e_grafo_continuam_validando_nos_schemas(exemplo):
    from jsonschema import Draft202012Validator

    raiz, _ = exemplo
    V.gravar_view(raiz, "visao-geral", manifesto(), None, project_ref=REF)
    with sessao_somente_leitura(raiz) as sessao:
        descritor = descrever_projeto(sessao, raiz, {"nome": "exemplo", "formato_versao": 1}, com_preflight=True)
    esquema = json.loads((RAIZ_REPO / "docs" / "ProjectDescriptor.v2.schema.json").read_text(encoding="utf-8"))
    assert not list(Draft202012Validator(esquema).iter_errors(descritor))
    assert descritor["views"]


def test_operacoes_de_view_estao_declaradas_e_existem_no_openapi():
    declaradas = {o["id"]: o for o in operacoes_declaradas()}
    assert declaradas["view.salvar"]["effect"] == "write_local" and declaradas["view.salvar"]["roles"] == ["operator"]
    assert declaradas["view.pacote.ler"]["effect"] == "read" and declaradas["view.pacote.ler"]["roles"] == ["operator", "observer"]
    assert declaradas["view.pacote.exportar"]["surface"] == "langchain-seif projeto views exportar"
    caminhos = app.openapi()["paths"]
    assert ("PUT", "/api/projeto/views/{view_id}") in rotas_http_declaradas()
    assert "put" in caminhos["/api/projeto/views/{view_id}"] and "get" in caminhos["/api/projeto/views/pacote"]


def test_cors_do_studio_so_com_a_origem_na_allowlist(monkeypatch, servidor):
    origem = "http://127.0.0.1:5173"
    cabecalhos = {"Origin": origem, "Access-Control-Request-Method": "PUT"}
    assert servidor.options("/api/projeto/views/x", headers=cabecalhos).status_code == 403
    monkeypatch.setenv("LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS", json.dumps([origem]))
    get_settings.cache_clear()
    resposta = servidor.options("/api/projeto/views/x", headers=cabecalhos)
    assert resposta.status_code == 204
    assert resposta.headers["access-control-allow-origin"] == origem and "PUT" in resposta.headers["access-control-allow-methods"]
    assert "X-Operator-Token" in resposta.headers["access-control-allow-headers"]
    assert servidor.options("/api/projeto/views/x", headers={**cabecalhos, "Origin": "http://127.0.0.1:9999"}).status_code == 403


# --------------------------------------------------------------------------- source types


def test_source_types_publicados_sao_os_que_o_codigo_gera():
    pasta = RAIZ_REPO / "docs" / "view" / "source-types"
    esperados = {f"{i}.source-type.json" for i in T.IDS}
    assert {p.name for p in pasta.iterdir()} == esperados
    for identificador, definicao in T.definicoes().items():
        texto = (pasta / f"{identificador}.source-type.json").read_text(encoding="utf-8")
        assert texto == json.dumps(definicao, indent=2, ensure_ascii=False) + "\n", (
            "rode scripts/export_source_types.py")


def test_source_types_validam_no_schema_e_nas_regras():
    for identificador, definicao in T.definicoes().items():
        assert V.validar_source_type(definicao) == [], identificador
        assert definicao["schema"] == "seif.view-source-type.v1" and definicao["producer"] == {
            "name": "langchain-seif", "adapter": "http-json"}
        assert identificador.endswith(f".v{definicao['version'].split('.')[0]}")


def test_source_types_nao_levam_endereco_nem_credencial():
    for definicao in T.definicoes().values():
        texto = json.dumps({k: v for k, v in definicao.items() if k != "operations"})  # ids de operação citam "token"
        assert "://" not in texto and "/" + "Users/" not in texto and "token" not in texto.lower()
        assert not [x for x in V.violacoes_de_textos(definicao)]


def test_operations_dos_source_types_vem_da_tabela_do_descritor():
    tabela = {o["id"]: o for o in operacoes_declaradas()}
    descritor = T.definicoes()[T.ID_DESCRITOR]
    assert {o["id"] for o in descritor["operations"]} == set(tabela)
    for tipo in T.definicoes().values():
        for op in tipo["operations"]:
            origem = tabela[op["id"]]
            esperado = "write_local" if origem["effect"] == "approve" else origem["effect"]
            assert op["effect"] == esperado
            assert ("gate" in op) == (origem["effect"] != "read")
            if "gate" in op:
                assert op["gate"] == origem["gate"]
    aprovacoes = {o["id"]: o for o in T.definicoes()[T.ID_APROVACOES]["operations"]}
    assert aprovacoes["aprovacao.decidir"]["gate"] == "approver" and "gate" not in aprovacoes["aprovacao.listar"]
    assert T.definicoes()[T.ID_GRAFO]["operations"][0]["id"] == "projeto.grafo.ler"


ROTAS_DOS_SOURCE_TYPES = {
    T.ID_GRAFO: "/api/projeto/grafo", T.ID_DESCRITOR: "/api/projeto/descritor",
    T.ID_EXECUCOES: "/api/execucoes", T.ID_APROVACOES: "/api/aprovacoes",
}


def _tipo_da_query(esquema: dict) -> str:
    return next(c["type"] for c in esquema.get("anyOf", [esquema]) if c.get("type") != "null")


def test_params_dos_source_types_sao_a_query_das_rotas_reais():
    """O adaptador ``http-json`` manda ``params`` como query string: nomes, tipos e limites são os da rota."""
    caminhos = app.openapi()["paths"]
    assert set(ROTAS_DOS_SOURCE_TYPES) == set(T.IDS)
    for identificador, definicao in T.definicoes().items():
        rota = ROTAS_DOS_SOURCE_TYPES[identificador]
        query = {p["name"]: p["schema"] for p in caminhos[rota]["get"]["parameters"] if p["in"] == "query"}
        params = definicao["params"]["properties"]
        assert set(params) == set(query), identificador
        for nome, esquema in params.items():
            assert esquema["type"] == _tipo_da_query(query[nome]), (identificador, nome)
            for limite in ("minimum", "maximum"):
                if limite in query[nome]:
                    assert esquema[limite] == query[nome][limite], (identificador, nome, limite)
        assert ("GET", rota) in rotas_http_declaradas()


def test_documentacao_do_binding_http_json():
    texto = (RAIZ_REPO / "docs" / "view" / "README.md").read_text(encoding="utf-8")
    assert "seif view binding add" in texto and "--loopback-url http://127.0.0.1:8000/api/projeto/grafo" in texto
    assert "--header-from-file X-Observer-Token=" in texto
    for rota in ROTAS_DOS_SOURCE_TYPES.values():
        assert rota in texto


def test_requisito_tem_id_versao_e_digest_da_definicao():
    for definicao in T.definicoes().values():
        assert T.requisito(definicao) == {"id": definicao["id"], "version": definicao["version"],
                                          "digest": V.digest_do_valor(definicao)}


def _esquema_em(esquema: dict, caminho: str) -> dict:
    atual = esquema
    for segmento in caminho.split("."):
        proximo = next(c["properties"][segmento] for c in V._candidatos(atual, esquema)
                       if segmento in c.get("properties", {}))
        atual = proximo
    return atual


def test_outputs_apontam_para_campos_declarados_da_resposta():
    for definicao in T.definicoes().values():
        resposta = definicao["response"]["schema"]
        for nome, saida in definicao["outputs"].items():
            raiz = _esquema_em(resposta, saida["path"]) if "path" in saida else resposta
            campos = saida.get("fields", {})
            if saida["shape"] == "graph":
                for papel in ("nodes", "edges"):
                    assert V.caminho_declarado(raiz, campos[papel]), (definicao["id"], nome, papel)
                for papel in ("id", "kind", "label"):
                    assert V.caminho_declarado(_esquema_em(raiz, campos["nodes"]), campos[papel])
                for papel in ("edge_from", "edge_to", "edge_relation"):
                    assert V.caminho_declarado(_esquema_em(raiz, campos["edges"]), campos[papel])
            else:
                for papel, caminho in campos.items():
                    assert V.caminho_declarado(raiz, caminho), (definicao["id"], nome, papel, caminho)


def test_respostas_reais_validam_no_schema_embutido(servidor, exemplo):
    from jsonschema import Draft202012Validator

    raiz, _ = exemplo
    V.gravar_view(raiz, "visao-geral", manifesto(), None, project_ref=REF)
    with sessao_somente_leitura(raiz) as sessao:
        grafo = grafo_de_recursos(sessao, raiz, max_nos=500, formato="v2")
    cabecalhos = {"X-Observer-Token": OBSERVADOR}
    descritor = servidor.get("/api/projeto/descritor", headers=cabecalhos).json()
    execucoes = servidor.get("/api/execucoes", headers=cabecalhos).json()
    from langchain_seif.api_aprovacoes import AprovacaoResumo

    aprovacao = AprovacaoResumo(id=1, chat_id=1, thread_id="t", call_id="c", tool="registrar_nota",
                                payload_digest="sha256:" + "a" * 64, truncado=False, estado="pendente",
                                criada_em="2026-12-05T10:00:00Z", expira_em="2026-12-05T11:00:00Z")
    casos = {T.ID_GRAFO: grafo, T.ID_DESCRITOR: descritor, T.ID_EXECUCOES: execucoes,
             T.ID_APROVACOES: [aprovacao.model_dump(mode="json")]}
    for identificador, definicao in T.definicoes().items():
        esquema = definicao["response"]["schema"]
        Draft202012Validator.check_schema(esquema)
        erros = [f"{list(e.path)}: {e.message}" for e in Draft202012Validator(esquema).iter_errors(casos[identificador])]
        assert not erros, (identificador, erros[:3])
    assert grafo["nodes"] and descritor["views"]


# --------------------------------------------------------------------------- exportação


def _gravar(raiz: Path, **mudancas) -> dict:
    m = manifesto(**mudancas)
    V.gravar_view(raiz, m["id"], m, None, project_ref=REF)
    return m


def test_pacote_exportado_e_um_seif_view_app_v1_valido(exemplo):
    raiz, _ = exemplo
    m = _gravar(raiz)
    arquivos = E.montar_pacote(raiz, "exemplo", versao=3)
    assert sorted(arquivos) == ["seif-app.json", "source-types/langchain-seif.project-graph.v2.source-type.json",
                                "views/visao-geral.view.yaml"]
    indice = json.loads(arquivos["seif-app.json"])
    assert V.violacoes_de_schema(indice, "view-app-v1.schema.json") == []
    assert indice["id"] == "exemplo.app" and indice["version"] == 3 and indice["project"] == {"ref": "project:lcs:exemplo"}
    assert indice["views"] == [{"path": "views/visao-geral.view.yaml", "digest": V.digest_do_valor(m)}]
    definicao = T.definicoes()[T.ID_GRAFO]
    assert indice["source_types"] == [{**T.requisito(definicao),
                                       "proposal": "source-types/langchain-seif.project-graph.v2.source-type.json"}]
    assert json.loads(arquivos[indice["source_types"][0]["proposal"]]) == definicao
    assert E.digest_do_pacote(arquivos) == V.digest_do_valor(indice)
    assert "provenance" in indice and "generated_at" not in indice["provenance"]


def test_pacote_nao_leva_credencial_nem_caminho_absoluto(exemplo):
    raiz, _ = exemplo
    _gravar(raiz)
    (raiz / ".env").write_text("OPERATOR_TOKEN=segredo-do-teste\n", encoding="utf-8")
    texto = "\n".join(E.montar_pacote(raiz, "exemplo").values())
    for proibido in (str(raiz), "/" + "Users/", "/tm" + "p/", "segredo-do-teste", "http://", "https://", "operator-token"):
        assert proibido not in texto
    assert not V.violacoes_de_textos(json.loads(E.montar_pacote(raiz, "exemplo")["seif-app.json"]))


def test_pacote_e_reproduzivel_e_nao_leva_comentario_do_arquivo(exemplo):
    raiz, _ = exemplo
    _gravar(raiz)
    arquivo = raiz / "views" / "visao-geral.view.yaml"
    arquivo.write_text("# comentário privado do autor\n" + arquivo.read_text(encoding="utf-8"), encoding="utf-8")
    um = E.montar_pacote(raiz, "exemplo")
    assert um == E.montar_pacote(raiz, "exemplo")
    assert "comentário privado" not in um["views/visao-geral.view.yaml"]


def test_pacote_relido_do_disco_confere_r23(exemplo, tmp_path):
    raiz, _ = exemplo
    _gravar(raiz)
    _gravar(raiz, id="segunda", title="Segunda")
    saida = tmp_path / "pacote"
    E.gravar_pacote(E.montar_pacote(raiz, "exemplo"), saida)
    indice = json.loads((saida / "seif-app.json").read_text(encoding="utf-8"))
    no_disco = {p.relative_to(saida).as_posix() for p in saida.rglob("*") if p.is_file()}
    assert no_disco == {"seif-app.json"} | {v["path"] for v in indice["views"]} | {s["proposal"] for s in indice["source_types"]}
    for entrada in indice["views"]:
        arquivo = saida / entrada["path"]
        valor = V.ler_arquivo_de_view(arquivo.read_bytes(), arquivo.name)
        assert V.digest_do_valor(valor) == entrada["digest"] and V.validar_manifesto(valor) == []
        assert valor["project"]["ref"] == indice["project"]["ref"]
    assert sum(p.stat().st_size for p in saida.rglob("*") if p.is_file()) <= E.LIMITE_PACOTE
    with pytest.raises(E.ExportacaoRecusada, match="não está vazia"):
        E.gravar_pacote(E.montar_pacote(raiz, "exemplo"), saida)


def test_exportacao_recusa_em_vez_de_omitir(exemplo):
    raiz, _ = exemplo
    with pytest.raises(E.ExportacaoRecusada, match="não tem views"):
        E.montar_pacote(raiz, "exemplo")
    _gravar(raiz)
    (raiz / "views" / "quebrada.view.yaml").write_text("a: 1\na: 2\n", encoding="utf-8")
    with pytest.raises(E.ExportacaoRecusada, match=r"quebrada.view.yaml: inválida \(R1\)"):
        E.montar_pacote(raiz, "exemplo")
    (raiz / "views" / "quebrada.view.yaml").unlink()
    # a rota recusa view de outro projeto; um arquivo posto por fora ainda precisa ser recusado na exportação
    de_fora = manifesto(id="outro-projeto", project={"ref": "project:lcs:outro"})
    (raiz / "views" / "outro-projeto.view.yaml").write_text(V.texto_yaml(de_fora), encoding="utf-8")
    with pytest.raises(E.ExportacaoRecusada, match="projetos diferentes"):
        E.montar_pacote(raiz, "exemplo")


def test_exportacao_recusa_view_com_evidencias_pendente_de_aceite(exemplo):
    raiz, _ = exemplo
    _gravar(raiz, id="evidencias", exposure={"evidence": "summary"})
    with pytest.raises(E.ExportacaoRecusada, match="pendente de aceite"):
        E.montar_pacote(raiz, "exemplo", pendentes={"views/evidencias.view.yaml"})
    assert "views/evidencias.view.yaml" in E.montar_pacote(raiz, "exemplo", pendentes=set())


def test_exportacao_recusa_source_type_desconhecido_e_aceita_o_fornecido(exemplo):
    raiz, _ = exemplo
    desconhecido = {"type": "acme.graph.v2", "binding": "local"}
    _gravar(raiz, sources={"grafo": {"type": T.ID_GRAFO, "binding": "x"}, "ambiente": desconhecido})
    with pytest.raises(E.ExportacaoRecusada, match=r"acme\.graph\.v2, que esta exportação não conhece"):
        E.montar_pacote(raiz, "exemplo")
    definicao = {**copy.deepcopy(T.definicoes()[T.ID_GRAFO]), "id": "acme.graph.v2"}  # uma definição válida de terceiros
    assert V.validar_source_type(definicao) == []
    arquivos = E.montar_pacote(raiz, "exemplo", definicoes_extras={definicao["id"]: definicao})
    indice = json.loads(arquivos["seif-app.json"])
    assert {s["id"] for s in indice["source_types"]} == {T.ID_GRAFO, "acme.graph.v2"}
    adulterada = {**definicao, "version": "1.0.1"}
    with pytest.raises(E.ExportacaoRecusada, match="definição inválida"):
        E.montar_pacote(raiz, "exemplo", definicoes_extras={definicao["id"]: {**adulterada, "id": "evil.x.v1"}})


def test_cli_projeto_views_exportar(exemplo, tmp_path):
    raiz, _ = exemplo
    _gravar(raiz)
    saida = tmp_path / "saida"
    resultado = runner.invoke(cli, ["projeto", "views", "exportar", "--saida", str(saida), "--projeto", str(raiz),
                                    "--versao", "2"])
    assert resultado.exit_code == 0, resultado.output
    dados = json.loads(resultado.output)
    indice = json.loads((saida / "seif-app.json").read_text(encoding="utf-8"))
    assert dados["digest"] == V.digest_do_valor(indice) and indice["version"] == 2
    assert dados["saida"] == "saida" and str(tmp_path) not in resultado.output
    de_novo = runner.invoke(cli, ["projeto", "views", "exportar", "--saida", str(saida), "--projeto", str(raiz)])
    assert de_novo.exit_code != 0 and "não está vazia" in de_novo.output
    vazio = tmp_path / "vazio"
    shutil.rmtree(raiz / "views")
    sem = runner.invoke(cli, ["projeto", "views", "exportar", "--saida", str(vazio), "--projeto", str(raiz)])
    assert sem.exit_code != 0 and not vazio.exists()


def test_cli_nao_exporta_view_com_evidencias_sem_aceite(exemplo, tmp_path):
    raiz, _ = exemplo
    _gravar(raiz, id="evidencias", exposure={"evidence": "full"})
    resultado = runner.invoke(cli, ["projeto", "views", "exportar", "--saida", str(tmp_path / "s"), "--projeto", str(raiz)])
    assert resultado.exit_code != 0 and "pendente de aceite" in resultado.output
    assert not (tmp_path / "s").exists()


def test_rota_do_pacote_so_para_operador_ou_observador(servidor):
    _gravar(servidor.raiz)
    assert servidor.get("/api/projeto/views/pacote").status_code == 401
    assert servidor.get("/api/projeto/views/pacote", headers={"X-Consumer-Token": CONSUMIDOR}).status_code == 403
    resposta = servidor.get("/api/projeto/views/pacote?versao=4", headers={"X-Observer-Token": OBSERVADOR})
    assert resposta.status_code == 200, resposta.text
    dados = resposta.json()
    arquivos = {a["caminho"]: a["conteudo"] for a in dados["arquivos"]}
    assert dados["digest"] == E.digest_do_pacote(arquivos) and json.loads(arquivos["seif-app.json"])["version"] == 4
    com_operador = servidor.get("/api/projeto/views/pacote", headers={"X-Operator-Token": OPERADOR})
    assert com_operador.status_code == 200


def test_rota_do_pacote_recusa_com_409(servidor):
    resposta = servidor.get("/api/projeto/views/pacote", headers={"X-Observer-Token": OBSERVADOR})
    assert resposta.status_code == 409 and resposta.json()["erro"]["codigo"] == "exportacao_recusada"
    _gravar(servidor.raiz, id="evidencias", exposure={"evidence": "summary"})
    resposta = servidor.get("/api/projeto/views/pacote", headers={"X-Observer-Token": OBSERVADOR})
    assert resposta.status_code == 409 and "pendente de aceite" in resposta.json()["erro"]["mensagem"]


def test_yaml_gravado_e_estavel_na_ida_e_volta():
    m = manifesto(title="Visão: «teste» 2026-12-05", description="yes")
    texto = V.texto_yaml(m)
    assert yaml.safe_load(texto) == m and V.ler_yaml(texto) == m


# --------------------------------------------------------------------------- corpus 059 (opt-in)

# O corpus não é vendorizado (cita nomes que o repositório público não pode ter): ``SEIF_CORPUS_059`` aponta para
# ``seif-protocol-contract/corpus/059-view-manifest``. Sem a variável, estes testes pulam; nada procura em caminho da máquina.
_VARIAVEL_CORPUS = os.environ.get("SEIF_CORPUS_059")
CORPUS = Path(_VARIAVEL_CORPUS) if _VARIAVEL_CORPUS else RAIZ_REPO / "corpus-059-ausente"
com_corpus = pytest.mark.skipif(not (CORPUS / "index.json").is_file(), reason="defina SEIF_CORPUS_059 para usar o corpus 059")
# Regras que dependem do catálogo do player ou do registro de source types: o servidor não as aplica.
REGRAS_DO_PLAYER = ("R8", "R9", "R10", "R11", "R13")


def _casos_do_corpus(formato: str) -> list[dict]:
    indice = json.loads((CORPUS / "index.json").read_text(encoding="utf-8"))
    return [c for c in indice["cases"] if c["format"] == formato]


@com_corpus
def test_corpus_059_views_validas_passam_e_as_invalidas_do_servidor_falham():
    for caso in _casos_do_corpus("view"):
        arquivo = CORPUS / caso["path"]
        try:
            achados = V.validar_manifesto(V.ler_arquivo_de_view(arquivo.read_bytes(), arquivo.name))
        except V.ViewInvalida as exc:
            achados = exc.violacoes
        if caso["valid"]:
            assert achados == [], caso["id"]
        elif not any(regra in caso["id"] for regra in ("r8", "r9", "r10", "r11", "r13", "h14")):
            assert achados, f"o servidor deveria recusar {caso['id']}"


@com_corpus
def test_corpus_059_source_types():
    for arquivo in sorted((CORPUS / "valid" / "source-types").glob("*.json")):
        assert V.validar_source_type(json.loads(arquivo.read_text(encoding="utf-8"))) == [], arquivo.name
    for arquivo in sorted((CORPUS / "invalid" / "source-types").glob("*.json")):
        assert V.validar_source_type(json.loads(arquivo.read_text(encoding="utf-8"))), arquivo.name


# --------------------------------------------------------------------------- M1: custo linear e R2 antes de validar

# As expressões do contrato (tests/test_view_manifest.py do seif-protocol-contract), como referência do que é recusado.
_CONTRATO_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")


def _com_texto(texto: str, **extra) -> dict:
    m = manifesto(**extra)
    m["panels"][1]["options"]["content"] = texto
    return m


def _segundos(funcao) -> float:
    inicio = time.perf_counter()
    funcao()
    return time.perf_counter() - inicio


@pytest.mark.parametrize("texto", ["a" * 200_000, "a1" * 100_000, "-a" * 100_000, "1" * 200_000, "a." * 100_000,
                                   " " * 200_000, "a " * 100_000, "a" + " " * 200_000, "sh" + " " * 200_000,
                                   "a\n" * 100_000, "/" * 200_000, "x:" * 100_000, "<" * 200_000, "a-" * 100_000 + ":"])
def test_r7_e_linear_em_texto_longo_sem_o_que_procura(texto):
    assert _segundos(lambda: V.motivo_de_texto_nao_inerte(texto)) < 1.0
    assert _segundos(lambda: V.motivo_de_texto_nao_inerte(texto, expressao_regular=True)) < 1.0


def test_manifesto_valido_de_200_kb_valida_em_menos_de_um_segundo():
    m = _com_texto("a" * 200_000)
    assert len(V.jcs(m)) < V.LIMITE_ARQUIVO
    assert _segundos(lambda: V.validar_manifesto(m)) < 1.0
    assert V.validar_manifesto(m) == []


def test_put_de_300_kb_recusa_r2_antes_de_validar(servidor, monkeypatch):
    def nao_deveria_validar(*_a, **_k):
        raise AssertionError("validou antes de conferir o tamanho")

    monkeypatch.setattr(V, "validar_manifesto", nao_deveria_validar)
    inicio = time.perf_counter()
    resposta = _put(servidor, "visao-geral", {"manifesto": _com_texto("a" * 300_000), "digest_esperado": None})
    assert time.perf_counter() - inicio < 2.0
    assert resposta.status_code == 422
    assert {v["codigo"] for v in _erro(resposta)["violacoes"]} == {"R2"}
    assert not (servidor.raiz / "views").exists()


def test_put_de_200_kb_com_url_no_fim_e_recusado_depressa(servidor):
    resposta = _put(servidor, "visao-geral", {"manifesto": _com_texto("a" * 200_000 + " http://x"), "digest_esperado": None})
    assert resposta.status_code == 422
    assert {v["codigo"] for v in _erro(resposta)["violacoes"]} == {"R7"}


def test_leitura_recusa_r2_antes_de_ler_o_arquivo(exemplo):
    raiz, _ = exemplo
    (raiz / "views").mkdir()
    (raiz / "views" / "grande.view.yaml").write_bytes(b"a: " + b"x" * (V.LIMITE_ARQUIVO + 10))
    inicio = time.perf_counter()
    [item], _ = V.listar_views(raiz)
    assert time.perf_counter() - inicio < 1.0
    assert item["valida"] is False and item["codigos"] == ["R2"]


@pytest.mark.parametrize("texto", ["http://x", "ab+cd.e-f://x", "1http://x", "+-1a://x", "a1://", "veja 9a://x", "1://",
                                   "x http://", "a://", "-://", "1+://", "ab:/x", "http:/x", "a//:"])
def test_r7_esquema_de_url_recusa_o_mesmo_que_o_contrato(texto):
    assert bool(V._RE_ESQUEMA_URL.search(texto) or V._RE_ESQUEMA_URL_COM_PREFIXO.search(texto)) == bool(
        _CONTRATO_URL.search(texto)), texto


def test_r7_esquema_de_url_equivale_ao_contrato_em_textos_aleatorios():
    import random

    gerador = random.Random(59)
    alfabeto = "aZ09+.-:/ x_"
    for _ in range(20_000):
        texto = "".join(gerador.choice(alfabeto) for _ in range(gerador.randint(0, 12)))
        achado = bool(V._RE_ESQUEMA_URL.search(texto) or V._RE_ESQUEMA_URL_COM_PREFIXO.search(texto))
        assert achado == bool(_CONTRATO_URL.search(texto)), texto


@com_corpus
def test_r7_do_corpus_059_inert_strings():
    indice = json.loads((CORPUS / "index.json").read_text(encoding="utf-8"))
    casos = indice["inert_strings"]
    assert casos
    for caso in casos:
        motivo = V.motivo_de_texto_nao_inerte(caso["text"], expressao_regular=bool(caso.get("regex")))
        assert (motivo is None) == bool(caso["inert"]), caso


def test_listar_views_nao_revalida_o_que_nao_mudou(exemplo, monkeypatch):
    raiz, _ = exemplo
    V._CACHE_DE_LEITURA.clear()
    m = _com_texto("a" * 100_000)
    V.gravar_view(raiz, m["id"], m, None, project_ref=REF)
    V._CACHE_DE_LEITURA.clear()
    primeira = _segundos(lambda: V.listar_views(raiz))
    chamadas: list[int] = []
    original = V.validar_manifesto
    monkeypatch.setattr(V, "validar_manifesto", lambda v: chamadas.append(1) or original(v))
    [item], _ = V.listar_views(raiz)
    assert chamadas == [] and item["valida"] and item["manifesto"] == m
    item["manifesto"]["title"] = "mexeu"  # a cópia que sai não altera o cache
    [de_novo], _ = V.listar_views(raiz)
    assert de_novo["manifesto"] == m
    assert _segundos(lambda: V.listar_views(raiz)) < max(0.5, primeira)
    # mudou o conteúdo: valida de novo
    V.gravar_view(raiz, m["id"], {**m, "version": 2}, de_novo["digest"], project_ref=REF)
    chamadas.clear()
    V.listar_views(raiz)
    assert chamadas == [1]


def test_cache_de_leitura_e_limitado_e_guarda_o_arquivo_invalido(exemplo):
    raiz, _ = exemplo
    (raiz / "views").mkdir()
    (raiz / "views" / "x.view.yaml").write_text("a: 1\na: 2\n", encoding="utf-8")
    [item], _ = V.listar_views(raiz)
    assert item["codigos"] == ["R1"] and item["valida"] is False
    for i in range(V._CACHE_DE_LEITURA_MAXIMO + 10):
        V._CACHE_DE_LEITURA[("yaml", str(i))] = (None, [], None)
        while len(V._CACHE_DE_LEITURA) > V._CACHE_DE_LEITURA_MAXIMO:
            V._CACHE_DE_LEITURA.popitem(last=False)
    assert len(V._CACHE_DE_LEITURA) <= V._CACHE_DE_LEITURA_MAXIMO


# --------------------------------------------------------------------------- L1: project.ref do projeto aberto


def test_descritor_expoe_o_project_ref_e_a_view_nova_usa_esse_valor(servidor):
    descritor = _descritor(servidor)
    assert descritor["projeto"]["ref"] == REF == V.ref_do_projeto("exemplo")
    resposta = _put(servidor, "visao-geral", {"manifesto": manifesto(project={"ref": descritor["projeto"]["ref"]}),
                                              "digest_esperado": None})
    assert resposta.status_code == 200, resposta.text


def test_put_recusa_view_de_outro_projeto(servidor):
    resposta = _put(servidor, "visao-geral", {"manifesto": manifesto(project={"ref": "project:lcs:outro"}),
                                              "digest_esperado": None})
    assert resposta.status_code == 422
    [violacao] = _erro(resposta)["violacoes"]
    assert violacao["codigo"] == "PROJECT_REF" and "project:lcs:outro" in violacao["mensagem"]
    assert not (servidor.raiz / "views").exists()
    # o que não é do formato do schema continua recusado pelo schema
    assert _put(servidor, "visao-geral", {"manifesto": manifesto(project={"ref": "x"}), "digest_esperado": None}).status_code == 422


@pytest.mark.parametrize(("nome", "esperado"), [
    ("exemplo", "project:lcs:exemplo"), ("Meu Projeto Éxito!", "project:lcs:meu-projeto-xito-"),
    ("--x", "project:lcs:x"), ("a" * 100, "project:lcs:" + "a" * 64), (None, "project:lcs:projeto"), ("Ünï", "project:lcs:n-"),
])
def test_ref_do_projeto(nome, esperado):
    assert V.ref_do_projeto(nome) == esperado
    assert re.fullmatch(r"project:lcs:[a-z0-9][a-z0-9_-]{0,63}", V.ref_do_projeto(nome))


def test_put_recusa_arquivo_yaml_acima_do_limite_mesmo_com_jcs_menor(exemplo):
    raiz, _ = exemplo
    m = _com_texto("palavra " * 32_300)  # ~260 KB no JCS; o YAML dobra as linhas e passa do limite
    assert len(V.jcs(m)) < V.LIMITE_ARQUIVO < len(V.texto_yaml(m).encode("utf-8"))
    with pytest.raises(V.ViewInvalida):
        V.gravar_view(raiz, m["id"], m, None, project_ref=REF)
    assert not (raiz / "views").exists()


# --------------------------------------------------------------------------- L4: script de exemplo do Studio


def _porta_livre() -> int:
    import socket

    with socket.socket() as soquete:
        soquete.bind(("127.0.0.1", 0))
        return soquete.getsockname()[1]


@pytest.mark.parametrize("sinal", ["SIGTERM", "SIGINT"])
def test_script_de_exemplo_apaga_a_pasta_temporaria_ao_receber_o_sinal(tmp_path, sinal):
    import signal
    import socket
    import subprocess
    import sys

    porta = _porta_livre()
    ambiente = {**os.environ, "PYTHONPATH": str(RAIZ_REPO / "src"), "TMPDIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    processo = subprocess.Popen(
        [sys.executable, str(RAIZ_REPO / "scripts" / "servir_exemplo_studio.py"), "--porta", str(porta)],
        cwd=tmp_path, env=ambiente, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        primeira = json.loads(processo.stdout.readline())
        pasta = Path(primeira["projeto"]).parent
        assert pasta.is_dir() and pasta.name.startswith("studio-exemplo-")
        for _ in range(300):  # espera o servidor aceitar conexões
            with socket.socket() as soquete:
                if soquete.connect_ex(("127.0.0.1", porta)) == 0:
                    break
            time.sleep(0.1)
        processo.send_signal(getattr(signal, sinal))
        processo.wait(timeout=30)
        assert not pasta.exists(), f"a pasta temporária ficou depois de {sinal}"
    finally:
        if processo.poll() is None:
            processo.kill()
            processo.wait()
        processo.stdout.close()
        processo.stderr.close()
