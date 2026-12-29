"""F1: leitura sem efeito colateral, ids ``lcs:`` estáveis, ``unknowns`` com código e ``operations[]``.

Cobre ``projeto descrever`` e ``projeto grafo`` (CLI) e as rotas ``/api/projeto/descritor``,
``/api/projeto/grafo`` e ``/api/execucoes``. Os JSON Schemas de ``docs/`` validam a saída real.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from typer.testing import CliRunner

from langchain_seif import identidade
from langchain_seif.cli import app as cli
from langchain_seif.config import get_settings
from langchain_seif.database import (
    criar_sessao_local,
    fechar_engines_projeto,
    sessao_somente_leitura,
)
from langchain_seif.desconhecidos import DETALHE_BANCO_AUSENTE, VOCABULARIO
from langchain_seif.descritor import FORMATO_V1, FORMATO_V2, descrever_projeto
from langchain_seif.grafo_recursos import grafo_de_recursos
from langchain_seif.main import app
from langchain_seif.operacoes import operacoes_declaradas, rotas_http_declaradas
from langchain_seif.projects import set_active_project

RAIZ_REPO = Path(__file__).resolve().parents[1]
OPERADOR, OBSERVADOR = "op-f1-leitura", "ob-f1-leitura"
runner = CliRunner()


def _ler_schema(nome: str) -> dict:
    return json.loads((RAIZ_REPO / "docs" / nome).read_text(encoding="utf-8"))


def _validar(instancia: object, nome_do_schema: str) -> None:
    from jsonschema import Draft202012Validator

    schema = _ler_schema(nome_do_schema)
    Draft202012Validator.check_schema(schema)
    erros = sorted(Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
                   .iter_errors(instancia), key=lambda e: list(e.path))
    assert not erros, [f"{list(e.path)}: {e.message}" for e in erros[:5]]


@pytest.fixture
def exemplo(tmp_path):
    raiz = (tmp_path / "pasta-com-outro-nome").resolve()
    equipe_id = montar_projeto_exemplo(raiz)
    yield raiz, equipe_id
    fechar_engines_projeto(str(raiz))


@pytest.fixture
def servidor(monkeypatch):
    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("OBSERVER_TOKEN", OBSERVADOR)
    get_settings.cache_clear()
    yield TestClient(app, headers={"X-Observer-Token": OBSERVADOR})
    get_settings.cache_clear()


def _cli_json(*args: str) -> dict:
    resultado = runner.invoke(cli, list(args))
    assert resultado.exit_code == 0, resultado.output
    return json.loads(resultado.output)


def _ids(grafo: dict) -> set[str]:
    return {n["id"] for n in grafo["nodes"]}


def _codigos(documento: dict) -> list[str]:
    return [u["code"] for u in documento["unknowns"]]


def _tirar_o_banco(raiz: Path) -> None:
    """Um checkout novo: os arquivos do projeto, sem ``.langchain-seif/``."""
    fechar_engines_projeto(str(raiz))
    shutil.rmtree(raiz / ".langchain-seif")


class SomenteLeitura:
    """Torna os diretórios do projeto somente leitura (0o555) e devolve a permissão no fim."""

    def __init__(self, *pastas: Path):
        self.pastas = pastas

    def __enter__(self):
        self.modos = [(p, stat.S_IMODE(p.stat().st_mode)) for p in self.pastas]
        for pasta in self.pastas:
            pasta.chmod(0o555)
        return self

    def __exit__(self, *_):
        for pasta, modo in self.modos:
            pasta.chmod(modo)


sem_root = pytest.mark.skipif(os.geteuid() == 0, reason="root ignora permissões de diretório")


def _estado_do_disco(raiz: Path) -> dict[str, tuple[int, str]]:
    return {str(p.relative_to(raiz)): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(raiz.rglob("*")) if p.is_file()}


# --------------------------------------------------------------------------- leitura sem efeito colateral


@sem_root
def test_cli_em_checkout_novo_e_somente_leitura_nao_cria_nada(exemplo, monkeypatch):
    raiz, _ = exemplo
    _tirar_o_banco(raiz)
    chamadas = []
    monkeypatch.setattr("langchain_seif.database.init_db", lambda: chamadas.append("init_db"))
    antes = _estado_do_disco(raiz)
    with SomenteLeitura(raiz):
        descritor = _cli_json("projeto", "descrever", "--projeto", str(raiz))
        grafo = _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
        v1 = _cli_json("projeto", "descrever", "--projeto", str(raiz), "--formato", "v1")
        grafo_v1 = _cli_json("projeto", "grafo", "--json", "--formato", "v1", "--projeto", str(raiz))
    assert chamadas == []
    assert not (raiz / ".langchain-seif").exists()
    assert _estado_do_disco(raiz) == antes
    assert _codigos(descritor) == ["BANCO_AUSENTE"] and _codigos(grafo) == ["BANCO_AUSENTE"]
    assert descritor["equipes"] == [] and descritor["tools"]["total"] == 0
    assert v1["unknowns"] == [DETALHE_BANCO_AUSENTE] and grafo_v1["unknowns"] == v1["unknowns"]
    # o que vem dos arquivos continua lá: o nó do projeto, as skills e os arquivos de segurança sem aceite
    assert {n["tipo"] for n in grafo["nodes"]} == {"projeto", "skill"}
    assert "fluxos/verificar.yaml" in descritor["aceites"]["pendentes"]
    _validar(descritor, "ProjectDescriptor.v2.schema.json")
    _validar(grafo, "ProjectGraph.v2.schema.json")


def test_projeto_sem_o_diretorio_do_banco_nao_roda_init_db_em_nenhuma_leitura(exemplo, monkeypatch):
    raiz, _ = exemplo
    _tirar_o_banco(raiz)

    def proibido(*_a, **_k):
        raise AssertionError("a leitura não pode abrir o projeto para escrita")

    monkeypatch.setattr("langchain_seif.database.init_db", proibido)
    monkeypatch.setattr("langchain_seif.cli.abrir_projeto", proibido)
    monkeypatch.setattr("langchain_seif.projects.abrir_projeto", proibido)
    _cli_json("projeto", "descrever", "--projeto", str(raiz))
    _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    assert not (raiz / ".langchain-seif").exists()


@sem_root
def test_banco_existente_e_aberto_so_para_leitura(exemplo):
    raiz, _ = exemplo
    fechar_engines_projeto(str(raiz))
    antes = _estado_do_disco(raiz)
    pasta_banco = raiz / ".langchain-seif"
    with SomenteLeitura(raiz, pasta_banco):
        descritor = _cli_json("projeto", "descrever", "--projeto", str(raiz))
        grafo = _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    assert _estado_do_disco(raiz) == antes
    assert sorted(p.name for p in pasta_banco.iterdir() if "journal" in p.name or p.suffix in {".wal", ".shm"}) == []
    assert descritor["unknowns"] == [] and descritor["equipes"] and "lcs:exemplo/team/atendimento" in _ids(grafo)


def test_banco_ilegivel_vira_unknown_e_nao_quebra(exemplo):
    raiz, _ = exemplo
    fechar_engines_projeto(str(raiz))
    import sqlite3

    banco = raiz / ".langchain-seif" / "projeto.sqlite"
    banco.unlink()
    with sqlite3.connect(banco) as conexao:
        conexao.execute("CREATE TABLE coisa_antiga (id INTEGER)")
    descritor = _cli_json("projeto", "descrever", "--projeto", str(raiz))
    grafo = _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    assert "BANCO_ILEGIVEL" in _codigos(descritor) and _codigos(grafo) == ["BANCO_ILEGIVEL"]
    assert descritor["equipes"] == [] and {n["tipo"] for n in grafo["nodes"]} <= {"projeto", "skill"}
    _validar(descritor, "ProjectDescriptor.v2.schema.json")
    _validar(grafo, "ProjectGraph.v2.schema.json")


@sem_root
def test_rotas_http_em_checkout_novo_nao_criam_nada(exemplo, servidor):
    raiz, _ = exemplo
    _tirar_o_banco(raiz)
    set_active_project(raiz)
    antes = _estado_do_disco(raiz)
    with SomenteLeitura(raiz):
        descritor = servidor.get("/api/projeto/descritor")
        grafo = servidor.get("/api/projeto/grafo")
        lista = servidor.get("/api/execucoes")
        uma = servidor.get("/api/execucoes/nao-existe")
    assert (descritor.status_code, grafo.status_code, lista.status_code, uma.status_code) == (200, 200, 200, 404)
    assert not (raiz / ".langchain-seif").exists() and _estado_do_disco(raiz) == antes
    assert _codigos(descritor.json()) == ["BANCO_AUSENTE"] and _codigos(grafo.json()) == ["BANCO_AUSENTE"]
    assert lista.json()["itens"] == [] and lista.json()["total"] == 0


# --------------------------------------------------------------------------- ids estáveis


def test_ids_lcs_usam_o_nome_do_projeto_e_nao_o_da_pasta(exemplo):
    raiz, _ = exemplo
    assert raiz.name == "pasta-com-outro-nome"
    grafo = _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    descritor = _cli_json("projeto", "descrever", "--projeto", str(raiz))
    ids = _ids(grafo)
    assert {
        "lcs:exemplo/project/exemplo", "lcs:exemplo/team/atendimento", "lcs:exemplo/agent/atendimento:atendimento",
        "lcs:exemplo/objective/atendimento:atendimento:responder", "lcs:exemplo/profile/atendimento",
        "lcs:exemplo/flow/verificar", "lcs:exemplo/invariant/INV-LIBERADAS",
        "lcs:exemplo/capability/verificar_saude", "lcs:exemplo/context/atendimento:responder",
        "lcs:exemplo/skill/ancoragem-do-workspace", "lcs:exemplo/tool/consultar_pedido",
        "lcs:exemplo/tool/registrar_nota", "lcs:exemplo/tool/saude",
    } <= ids
    assert "pasta-com-outro-nome" not in json.dumps(grafo) and "pasta-com-outro-nome" not in json.dumps(descritor)
    padrao = re.compile(r"^lcs:[A-Za-z0-9._%-]+/[a-z]+/[A-Za-z0-9._%:-]+$")
    assert all(padrao.match(i) for i in ids)
    assert all(a["de"] in ids and a["para"] in ids for a in grafo["edges"])
    projeto = next(n for n in grafo["nodes"] if n["tipo"] == "projeto")
    assert projeto["rotulo"] == "exemplo" and projeto["kind"] == "project"
    # o id do banco é só informação
    equipe = next(n for n in grafo["nodes"] if n["tipo"] == "equipe")
    assert equipe["db_id"] == 1 and equipe["id"] == "lcs:exemplo/team/atendimento"
    # o descritor usa os mesmos ids do grafo
    item = descritor["equipes"][0]
    assert item["id"] == "lcs:exemplo/team/atendimento" and item["db_id"] == 1
    assert item["consumers"][0]["id"] == "lcs:exemplo/agent/atendimento:atendimento"
    assert item["consumers"][0]["objetivos"][0]["id"] == "lcs:exemplo/objective/atendimento:atendimento:responder"
    assert descritor["projeto"]["id"] == "lcs:exemplo/project/exemplo"
    assert {item["id"], item["consumers"][0]["id"], item["consumers"][0]["objetivos"][0]["id"]} <= ids


def test_projeto_reconstruir_nao_muda_nenhum_id(tmp_path):
    """``projeto reconstruir`` reconcilia o catálogo com os arquivos: as tools mantêm os ids, e os dos demais também."""
    from langchain_seif.models import (
        AgenteClasse,
        Comando,
        Equipe,
        Objetivo,
        ObjetivoComando,
        equipe_comando,
    )
    from langchain_seif.projects import novo_projeto

    raiz = (tmp_path / "pasta-rec").resolve()
    novo_projeto(raiz, nome="rec", liberar="leitura")
    with criar_sessao_local()() as sessao:
        equipe = Equipe(nome="time")
        sessao.add(equipe)
        sessao.flush()
        comandos = list(sessao.query(Comando).filter(Comando.nome_tool.isnot(None)).order_by(Comando.id).limit(3))
        assert len(comandos) == 3
        for comando in comandos:
            sessao.execute(equipe_comando.insert().values(equipe_id=equipe.id, comando_id=comando.id))
        agente = AgenteClasse(equipe_id=equipe.id, nome="ag", modelo="m", consumer_id="agente-um")
        sessao.add(agente)
        sessao.flush()
        objetivo = Objetivo(agente_id=agente.id, nome="fazer")
        sessao.add(objetivo)
        sessao.flush()
        sessao.add(ObjetivoComando(objetivo_id=objetivo.id, comando_id=comandos[0].id, participacao="include"))
        sessao.commit()
    fechar_engines_projeto(str(raiz))
    antes = _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    descritor_antes = _cli_json("projeto", "descrever", "--projeto", str(raiz))
    assert len(antes["nodes"]) > 6 and "lcs:rec/team/time" in _ids(antes)
    resultado = runner.invoke(cli, ["projeto", "reconstruir", str(raiz)])
    assert resultado.exit_code in (0, 1), resultado.output  # 1 = há arquivo pendente de aceite, não erro
    depois = _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    descritor_depois = _cli_json("projeto", "descrever", "--projeto", str(raiz))
    fechar_engines_projeto(str(raiz))
    assert [n["id"] for n in antes["nodes"]] == [n["id"] for n in depois["nodes"]]
    assert [(a["de"], a["para"], a["relacao"]) for a in antes["edges"]] == [(a["de"], a["para"], a["relacao"]) for a in depois["edges"]]
    assert _ids_do_descritor(descritor_antes) == _ids_do_descritor(descritor_depois)


def _ids_do_descritor(descritor: dict) -> set[str]:
    achados = {descritor["projeto"]["id"]}
    for equipe in descritor["equipes"]:
        achados.add(equipe["id"])
        for consumer in equipe["consumers"]:
            achados.add(consumer["id"])
            achados |= {o["id"] for o in consumer["objetivos"]}
    return achados


def test_ids_nao_dependem_dos_ids_do_banco_nem_da_pasta(tmp_path, monkeypatch):
    """O mesmo projeto, em outra pasta e com as linhas do banco em outros números, tem os mesmos ids."""
    from langchain_seif import projects
    from langchain_seif.models import Categoria, Comando, Equipe

    raiz_a = (tmp_path / "a").resolve()
    montar_projeto_exemplo(raiz_a)
    with sessao_somente_leitura(raiz_a) as sessao:
        grafo_a = grafo_de_recursos(sessao, raiz_a)
    fechar_engines_projeto(str(raiz_a))

    original = projects.novo_projeto

    def com_linhas_a_mais(*args, **kwargs):
        resultado = original(*args, **kwargs)
        with criar_sessao_local()() as sessao:  # ocupa os primeiros ids antes do projeto de exemplo
            categoria = Categoria(nome="Antes", super_grupo="cli")
            sessao.add_all([categoria, Equipe(nome="zz-antes")])
            sessao.flush()
            sessao.add_all([Comando(nome=f"x{n}", nome_tool=f"x{n}", categoria_id=categoria.id) for n in range(5)])
            sessao.commit()
        return resultado

    monkeypatch.setattr(projects, "novo_projeto", com_linhas_a_mais)
    raiz_b = (tmp_path / "outra-pasta-b").resolve()
    montar_projeto_exemplo(raiz_b)
    with sessao_somente_leitura(raiz_b) as sessao:
        grafo_b = grafo_de_recursos(sessao, raiz_b)
    fechar_engines_projeto(str(raiz_b))

    por_id_a = {n["id"]: n for n in grafo_a["nodes"]}
    por_id_b = {n["id"]: n for n in grafo_b["nodes"]}
    assert set(por_id_a) <= set(por_id_b)
    assert por_id_a["lcs:exemplo/team/atendimento"]["db_id"] != por_id_b["lcs:exemplo/team/atendimento"]["db_id"]
    assert por_id_a["lcs:exemplo/tool/saude"]["db_id"] != por_id_b["lcs:exemplo/tool/saude"]["db_id"]
    arestas_a = {(a["de"], a["para"], a["relacao"]) for a in grafo_a["edges"]}
    assert arestas_a <= {(a["de"], a["para"], a["relacao"]) for a in grafo_b["edges"]}
    # os ids do banco no formato v1 eram justamente o que mudava
    with sessao_somente_leitura(raiz_a) as sessao:
        v1_a = {n["id"] for n in grafo_de_recursos(sessao, raiz_a, formato="v1")["nodes"]}
    fechar_engines_projeto(str(raiz_a))
    assert "equipe:1" in v1_a


def test_formato_v1_continua_atras_de_formato_v1(exemplo):
    raiz, equipe_id = exemplo
    grafo = _cli_json("projeto", "grafo", "--json", "--formato", "v1", "--projeto", str(raiz))
    descritor = _cli_json("projeto", "descrever", "--formato", "v1", "--projeto", str(raiz))
    assert grafo["formato"] == "langchain-seif.project-graph.v1" and descritor["formato"] == FORMATO_V1
    assert {"equipe:1", "tool:saude", "projeto:pasta-com-outro-nome"} <= _ids(grafo)
    assert descritor["equipes"][0]["id"] == equipe_id and "operations" not in descritor
    assert descritor["equipes"][0]["consumers"][0]["objetivos"] == ["responder"]
    assert all(isinstance(u, str) for u in descritor["unknowns"] + grafo["unknowns"])
    assert runner.invoke(cli, ["projeto", "grafo", "--json", "--formato", "v3", "--projeto", str(raiz)]).exit_code != 0
    assert runner.invoke(cli, ["projeto", "descrever", "--formato", "v3", "--projeto", str(raiz)]).exit_code != 0


def test_slug_e_injetivo_e_nao_produz_separadores():
    assert identidade.slug("consultar_pedido") == "consultar_pedido"
    assert identidade.slug("a/b") == "a%2Fb" and identidade.slug("a:b") == "a%3Ab" and identidade.slug("é x") == "%C3%A9%20x"
    nomes = ["a/b", "a%2Fb", "a:b", "a b", "a-b", "A", "a", "a.b", "a_b", "é", "%C3%A9", "x%", "x%25"]
    assert len({identidade.slug(n) for n in nomes}) == len(nomes)
    assert identidade.slug("Caixa") != identidade.slug("caixa")
    for n in nomes:
        assert "/" not in identidade.slug(n) and ":" not in identidade.slug(n)
    assert identidade.slug_composto("a:b", "c") == "a%3Ab:c"
    assert identidade.id_lcs("meu projeto", "equipe", "time/a") == "lcs:meu%20projeto/team/time%2Fa"
    assert identidade.kind_do_id("lcs:p/team/x") == "team" and identidade.kind_do_id("equipe:1") is None
    with pytest.raises(ValueError, match="vazio"):
        identidade.slug("")


# --------------------------------------------------------------------------- preflight abre o banco só em leitura


def test_preflight_do_descritor_abre_o_banco_so_em_leitura(exemplo, monkeypatch):
    """Os verificadores que consultam o banco (aceites, skills) não podem abrir uma sessão de escrita."""
    from sqlalchemy.exc import OperationalError

    from langchain_seif.services import preflight as modulo

    raiz, _ = exemplo
    abertas = []
    original = modulo._sessao_de_leitura

    def espiao(r):
        gerenciador = original(r)

        class Embrulho:
            def __enter__(self):
                sessao = gerenciador.__enter__()
                abertas.append(sessao)
                return sessao

            def __exit__(self, *erro):
                return gerenciador.__exit__(*erro)

        return Embrulho()

    monkeypatch.setattr(modulo, "_sessao_de_leitura", espiao)
    manifesto = {"nome": "exemplo", "formato_versao": 1}
    with sessao_somente_leitura(raiz) as sessao:
        descrever_projeto(sessao, raiz, manifesto, com_preflight=True)
    assert abertas, "o preflight deveria ter usado a sessão de leitura"
    with sessao_somente_leitura(raiz) as ro, pytest.raises(OperationalError, match="readonly"):
        from sqlalchemy import text

        ro.execute(text("CREATE TABLE x (a INTEGER)"))
    # a sessão do preflight é a mesma função: em modo ro, a escrita é recusada pelo SQLite
    with modulo._sessao_de_leitura(raiz) as do_preflight, pytest.raises(OperationalError, match="readonly"):
        from sqlalchemy import text

        do_preflight.execute(text("CREATE TABLE y (a INTEGER)"))


# --------------------------------------------------------------------------- id de release = o do seif-cli

FIXTURE_RELEASE = RAIZ_REPO / "tests" / "fixtures" / "release-exemplo"
# ``lcs:<projeto do release.json>/<64 hex do digest>``: o que ``internal/envgraph`` do seif-cli monta para o
# kind ``release`` (lcs_state.go: ``lcsIDPrefix + Project + "/" + Name`` com ``Name = Hex``).
ID_SEIF_DO_RELEASE_EXEMPLO = "lcs:exemplo/c87a7c558fea411be3011f492b8fef1a238a51f2799003b196dcc5269596c094"


def _descrever_so_releases(raiz: Path, nome_do_projeto: str = "outro-nome"):
    manifesto = {"nome": nome_do_projeto, "formato_versao": 1}
    return descrever_projeto(None, raiz, manifesto, com_preflight=False)


def test_id_do_release_e_o_do_seif_cli(tmp_path):
    shutil.copytree(FIXTURE_RELEASE, tmp_path / "releases" / "qualquer-pasta")
    # o projeto que descreve tem outro nome: o id usa o `projeto` do release.json, como o seif-cli
    releases = _descrever_so_releases(tmp_path)["releases"]
    assert [r["id"] for r in releases] == [ID_SEIF_DO_RELEASE_EXEMPLO]
    assert releases[0]["integridade_interna"] is True
    assert releases[0]["digest_declarado"] == "sha256:" + ID_SEIF_DO_RELEASE_EXEMPLO.rsplit("/", 1)[1]
    assert identidade.kind_do_id(releases[0]["id"]) == "release"
    _validar(_descrever_so_releases(tmp_path), "ProjectDescriptor.v2.schema.json")


def test_id_do_release_nao_depende_da_pasta_nem_do_nome_do_projeto(tmp_path):
    shutil.copytree(FIXTURE_RELEASE, tmp_path / "releases" / "a")
    primeiro = _descrever_so_releases(tmp_path, "um")["releases"][0]["id"]
    (tmp_path / "releases" / "a").rename(tmp_path / "releases" / "z-renomeada")
    assert _descrever_so_releases(tmp_path, "dois")["releases"][0]["id"] == primeiro == ID_SEIF_DO_RELEASE_EXEMPLO


def test_release_adulterado_mantem_o_id_que_declara(tmp_path):
    destino = tmp_path / "releases" / "adulterado"
    shutil.copytree(FIXTURE_RELEASE, destino)
    artefato = next(p for p in (destino / "artefatos").rglob("*") if p.is_file())
    artefato.write_bytes(artefato.read_bytes() + b"x")
    (item,) = _descrever_so_releases(tmp_path)["releases"]
    assert item["integridade_interna"] is False and item["id"] == ID_SEIF_DO_RELEASE_EXEMPLO


def test_releases_com_o_mesmo_id_ganham_sufixo_como_no_seif_cli(tmp_path):
    for nome in ("a", "b"):
        shutil.copytree(FIXTURE_RELEASE, tmp_path / "releases" / nome)
    descritor = _descrever_so_releases(tmp_path)
    assert [r["id"] for r in descritor["releases"]] == [ID_SEIF_DO_RELEASE_EXEMPLO + "~1", ID_SEIF_DO_RELEASE_EXEMPLO + "~2"]
    assert [u["code"] for u in descritor["unknowns"]].count("ID_DUPLICADO") == 1
    _validar(descritor, "ProjectDescriptor.v2.schema.json")


def test_release_sem_release_json_legivel_vira_unknown_entry_n(tmp_path):
    (tmp_path / "releases" / "a-vazio").mkdir(parents=True)
    shutil.copytree(FIXTURE_RELEASE, tmp_path / "releases" / "b-bom")
    ids = {r["pasta"]: r["id"] for r in _descrever_so_releases(tmp_path)["releases"]}
    assert ids == {"releases/a-vazio": "lcs:unknown/entry-0", "releases/b-bom": ID_SEIF_DO_RELEASE_EXEMPLO}
    for ident in ids.values():
        _validar_id_de_release(ident)


def _validar_id_de_release(ident: str) -> None:
    esquema = _ler_schema("ProjectDescriptor.v2.schema.json")["$defs"]["release_id"]
    assert re.fullmatch(esquema["pattern"], ident), ident


@pytest.mark.parametrize(("projeto", "esperado"), [
    ("exemplo", "exemplo"), ("meu projeto", "meu projeto"), ("a:b-c.d", "a:b-c.d"), ("Projeto_1", "Projeto_1"),
    ("a/b", "unknown"), ("..", "unknown"), ("a..b", "unknown"), ("-x", "unknown"), ("x ", "unknown"),
    ("", "unknown"), (None, "unknown"), (7, "unknown"), ("x" * 201, "unknown"), ("a\nb", "unknown"),
])
def test_nome_do_projeto_no_id_de_release_segue_a_regra_do_seif_cli(projeto, esperado):
    digest = "sha256:" + "ab" * 32
    assert identidade.id_release(projeto, digest, 3) == f"lcs:{esperado}/{'ab' * 32}"


def test_digest_invalido_usa_entry_n():
    assert identidade.id_release("p", "sha256:XYZ", 4) == "lcs:p/entry-4"
    assert identidade.id_release("p", None, 0) == "lcs:p/entry-0"
    assert identidade.id_release("p", "sha256:" + "AB" * 32, 1) == "lcs:p/entry-1"  # só hex minúsculo


def test_nomes_com_caracteres_especiais_geram_ids_validos(tmp_path):
    from langchain_seif.models import Equipe

    raiz = (tmp_path / "esp").resolve()
    montar_projeto_exemplo(raiz)
    with criar_sessao_local()() as sessao:
        sessao.add(Equipe(nome="Time A/B: ação"))
        sessao.commit()
    with sessao_somente_leitura(raiz) as sessao:
        grafo = grafo_de_recursos(sessao, raiz)
    fechar_engines_projeto(str(raiz))
    assert "lcs:exemplo/team/Time%20A%2FB%3A%20a%C3%A7%C3%A3o" in _ids(grafo)
    _validar(grafo, "ProjectGraph.v2.schema.json")


def test_ids_repetidos_viram_unknown_e_nao_se_fundem_em_silencio(exemplo):
    from langchain_seif.models import AgenteClasse

    raiz, equipe_id = exemplo
    with criar_sessao_local()() as sessao:
        sessao.add(AgenteClasse(equipe_id=equipe_id, nome="outro-atendente", modelo="m", consumer_id="atendimento"))
        sessao.commit()
    with sessao_somente_leitura(raiz) as sessao:
        grafo = grafo_de_recursos(sessao, raiz)
    assert _codigos(grafo) == ["ID_DUPLICADO"] and "lcs:exemplo/agent/atendimento:atendimento" in grafo["unknowns"][0]["detail"]
    assert sum(1 for n in grafo["nodes"] if n["tipo"] == "agente") == 1
    _validar(grafo, "ProjectGraph.v2.schema.json")


def test_servir_informa_a_porta_para_a_validacao_do_host(exemplo, monkeypatch):
    chamadas = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: chamadas.append(k))
    monkeypatch.setenv("LANGCHAIN_SEIF_API_PORTA", "8000")
    resultado = runner.invoke(cli, ["servir", "--projeto", str(exemplo[0]), "--porta", "9123"])
    assert resultado.exit_code == 0, resultado.output
    assert chamadas == [{"host": "127.0.0.1", "port": 9123}]
    assert get_settings().API_PORTA == 9123 and get_settings().SERVIDOR_EXPOSTO is False
    get_settings.cache_clear()


# --------------------------------------------------------------------------- unknowns com código


def test_unknowns_tem_codigo_e_o_texto_fica_em_detail(exemplo):
    raiz, equipe_id = exemplo
    (raiz / "fluxos" / "verificar.yaml").unlink()
    with sessao_somente_leitura(raiz) as sessao:
        grafo = grafo_de_recursos(sessao, raiz, equipe_id=equipe_id)
        descritor = descrever_projeto(sessao, raiz, {"nome": "exemplo", "formato_versao": 1}, com_preflight=False)
    assert grafo["unknowns"] == [{"code": "FLUXO_AUSENTE", "detail": next(u["detail"] for u in grafo["unknowns"])}]
    assert "fluxo verificar" in grafo["unknowns"][0]["detail"] and "fluxos/verificar.yaml" in grafo["unknowns"][0]["detail"]
    assert descritor["unknowns"] == [{"code": "PREFLIGHT_NAO_EXECUTADO",
                                      "detail": "preflight não executado (--sem-preflight)"}]
    assert all(set(u) == {"code", "detail"} for u in grafo["unknowns"] + descritor["unknowns"])


def test_contexto_ausente_e_membros_e_destinos_tem_codigo(exemplo):
    raiz, _ = exemplo
    shutil.rmtree(raiz / "context" / "atendimento")
    manifesto = {"nome": "exemplo", "execucao": {"destinos": [{"tipo": "ruim tipo", "modo": "ponte", "consumers": ["a"]}]}}
    (raiz / "membros.yaml").write_text("- {caminho: ../x, digest_esperado: sha256:" + "a" * 64 + ", papel: p}\n")
    with sessao_somente_leitura(raiz) as sessao:
        grafo = grafo_de_recursos(sessao, raiz)
        descritor = descrever_projeto(sessao, raiz, manifesto, com_preflight=False)
    assert "CONTEXTO_AUSENTE" in _codigos(grafo)
    assert {"MEMBROS_INDISPONIVEIS", "DESTINOS_INVALIDOS"} <= set(_codigos(descritor))


def test_vocabulario_de_unknowns_esta_no_codigo_nos_schemas_e_na_doc():
    usados = set()
    for arquivo in (RAIZ_REPO / "src" / "langchain_seif").rglob("*.py"):
        usados |= set(re.findall(r'unknowns\.add\(\s*"([A-Z_]+)"', arquivo.read_text(encoding="utf-8")))
    assert usados <= set(VOCABULARIO), usados - set(VOCABULARIO)
    assert usados == set(VOCABULARIO), "código no vocabulário que nenhum emissor usa: " + str(set(VOCABULARIO) - usados)
    for nome in ("ProjectDescriptor.v2.schema.json", "ProjectGraph.v2.schema.json"):
        assert set(_ler_schema(nome)["$defs"]["unknown"]["properties"]["code"]["enum"]) == set(VOCABULARIO)
    documentacao = (RAIZ_REPO / "docs" / "publico" / "descritor-de-projeto.md").read_text(encoding="utf-8")
    for codigo in VOCABULARIO:
        assert f"`{codigo}`" in documentacao, codigo


# --------------------------------------------------------------------------- JSON Schema


def _release_integro_e_adulterado(raiz: Path, equipe_id: int) -> None:
    from langchain_seif.release import RuntimeRelease
    from langchain_seif.release_build import construir_release

    with criar_sessao_local()() as sessao:
        pasta, _ = construir_release(sessao, raiz, equipe_id, runtime=RuntimeRelease(**RUNTIME_FIXO))
    copia = pasta.parent / "adulterado"
    shutil.copytree(pasta, copia)
    artefato = next(p for p in (copia / "artefatos").rglob("*") if p.is_file())
    artefato.write_bytes(artefato.read_bytes() + b"x")


def test_descritor_v2_real_valida_contra_o_schema(exemplo):
    from langchain_seif.aceites import ARQUIVO_MEMBROS, registrar_aceite

    raiz, equipe_id = exemplo
    _release_integro_e_adulterado(raiz, equipe_id)
    (raiz / ARQUIVO_MEMBROS).write_text(
        "- {caminho: ../membro/releases/x, digest_esperado: sha256:" + "a" * 64 + ", papel: consulta}\n", encoding="utf-8")
    with criar_sessao_local()() as sessao:
        registrar_aceite(raiz, [ARQUIVO_MEMBROS], quem="teste", motivo="membro de teste", sessao=sessao)
    manifesto = {"nome": "exemplo", "formato_versao": 1, "execucao": {
        "destinos": [{"tipo": "trinity", "modo": "ponte", "consumers": ["atendimento"]}]}}
    with sessao_somente_leitura(raiz) as sessao:
        completo = descrever_projeto(sessao, raiz, manifesto)
        sem_preflight = descrever_projeto(sessao, raiz, manifesto, com_preflight=False)
    assert completo["tipo"] == "composto" and len(completo["membros"]) == 1 and len(completo["destinos"]) == 1
    assert {r["integridade_interna"] for r in completo["releases"]} == {True, False}
    assert completo["equipes"][0]["preflight"] and "preflight" not in sem_preflight["equipes"][0]
    _validar(completo, "ProjectDescriptor.v2.schema.json")
    _validar(sem_preflight, "ProjectDescriptor.v2.schema.json")
    assert completo["formato"] == FORMATO_V2


def test_grafo_v2_real_valida_contra_o_schema(exemplo):
    raiz, equipe_id = exemplo
    with sessao_somente_leitura(raiz) as sessao:
        completo = grafo_de_recursos(sessao, raiz)
        da_equipe = grafo_de_recursos(sessao, raiz, equipe_id=equipe_id)
        cortado = grafo_de_recursos(sessao, raiz, max_nos=3)
    for grafo in (completo, da_equipe, cortado):
        _validar(grafo, "ProjectGraph.v2.schema.json")
    assert cortado["truncated"] is True and len(cortado["nodes"]) == 3
    assert {n["kind"] for n in completo["nodes"]} == {"project", "team", "agent", "objective", "profile", "flow",
                                                       "invariant", "capability", "context", "skill", "tool"}


def test_schemas_recusam_o_que_nao_e_v2(exemplo):
    from jsonschema import Draft202012Validator

    raiz, _ = exemplo
    with sessao_somente_leitura(raiz) as sessao:
        v1 = grafo_de_recursos(sessao, raiz, formato="v1")
        v1_descritor = descrever_projeto(sessao, raiz, {"nome": "exemplo"}, formato="v1", com_preflight=False)
        v2 = grafo_de_recursos(sessao, raiz)
    for documento, nome in ((v1, "ProjectGraph.v2.schema.json"), (v1_descritor, "ProjectDescriptor.v2.schema.json")):
        assert not Draft202012Validator(_ler_schema(nome)).is_valid(documento)
    ruim = json.loads(json.dumps(v2))
    ruim["nodes"][1]["id"] = "equipe:1"
    assert not Draft202012Validator(_ler_schema("ProjectGraph.v2.schema.json")).is_valid(ruim)
    ruim = json.loads(json.dumps(v2))
    ruim["unknowns"] = [{"code": "INVENTADO", "detail": "x"}]
    assert not Draft202012Validator(_ler_schema("ProjectGraph.v2.schema.json")).is_valid(ruim)


def _registro(execucao_id: str = "exec-1", **extra) -> dict:
    from langchain_seif.execucao import montar_registro

    mensagens = [{"type": "tool", "name": "saude", "tool_call_id": "c1", "content": json.dumps({"call_id": "c1", "estado": "ok"})},
                 {"type": "ai", "content": "feito"}]
    return montar_registro(execucao_id=execucao_id, mensagens=mensagens, release_digest="sha256:" + "a" * 64,
                           policy_digest="sha256:" + "b" * 64,
                           tools={"saude": {"contrato_digest": "sha256:" + "c" * 64, "pin": None}}, **extra)


def test_execucao_v1_real_valida_contra_o_schema():
    from langchain_seif.execucao import verificar_registro

    registros = [
        _registro(),
        _registro("exec-2", extensoes={"x-custo": {"tokens": 3}}, observado_por="x-trinity", trace_ref="t-1",
                  funcoes_revisao="rev1"),
    ]
    for registro in registros:
        assert verificar_registro(registro) == []
        _validar(registro, "Execucao.v1.schema.json")
    from jsonschema import Draft202012Validator

    ruim = {**registros[0], "conteudo": "mensagem"}
    assert not Draft202012Validator(_ler_schema("Execucao.v1.schema.json")).is_valid(ruim)
    ruim = {**registros[0], "chamadas": [{"call_id": "c", "tool": "t", "estado": "ok", "nivel": "inventado"}]}
    assert not Draft202012Validator(_ler_schema("Execucao.v1.schema.json")).is_valid(ruim)


# --------------------------------------------------------------------------- rotas HTTP de leitura


def test_rotas_http_devolvem_o_mesmo_que_a_cli(exemplo, servidor):
    raiz, equipe_id = exemplo
    set_active_project(raiz)
    via_http = servidor.get("/api/projeto/descritor")
    assert via_http.status_code == 200, via_http.text
    assert via_http.json() == _cli_json("projeto", "descrever", "--projeto", str(raiz))
    sem_preflight = servidor.get("/api/projeto/descritor", params={"preflight": "false"}).json()
    assert _codigos(sem_preflight) == ["PREFLIGHT_NAO_EXECUTADO"]
    grafo = servidor.get("/api/projeto/grafo")
    assert grafo.status_code == 200 and grafo.json() == _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    da_equipe = servidor.get("/api/projeto/grafo", params={"equipe_id": equipe_id, "max_nos": 5}).json()
    assert da_equipe["truncated"] is True and da_equipe["maxNodes"] == 5
    assert servidor.get("/api/projeto/grafo", params={"equipe_id": 999}).status_code == 404
    assert servidor.get("/api/projeto/grafo", params={"max_nos": 0}).status_code == 422
    _validar(via_http.json(), "ProjectDescriptor.v2.schema.json")
    _validar(grafo.json(), "ProjectGraph.v2.schema.json")


def test_execucoes_listam_e_leem_registros_sem_criar_nada(exemplo, servidor):
    from langchain_seif.execucao import gravar_registro

    raiz, _ = exemplo
    set_active_project(raiz)
    assert not (raiz / ".langchain-seif" / "execucoes").exists()
    vazia = servidor.get("/api/execucoes")
    assert vazia.status_code == 200 and vazia.json() == {"itens": [], "total": 0, "limit": 50, "offset": 0, "unknowns": []}
    assert not (raiz / ".langchain-seif" / "execucoes").exists()
    antigo = _registro("exec-antiga", agora=datetime(2030, 1, 1, tzinfo=UTC))
    novo = _registro("exec-nova", agora=datetime(2030, 6, 1, tzinfo=UTC))
    for registro in (antigo, novo):
        gravar_registro(registro, raiz)
    lista = servidor.get("/api/execucoes").json()
    assert [i["execucao_id"] for i in lista["itens"]] == ["exec-nova", "exec-antiga"]
    assert lista["total"] == 2 and all(i["integro"] and i["chamadas"] == 1 for i in lista["itens"])
    assert [i["execucao_id"] for i in servidor.get("/api/execucoes", params={"limit": 1, "offset": 1}).json()["itens"]] == ["exec-antiga"]
    uma = servidor.get("/api/execucoes/exec-nova")
    assert uma.status_code == 200 and uma.json() == novo
    _validar(uma.json(), "Execucao.v1.schema.json")
    assert servidor.get("/api/execucoes/inexistente").status_code == 404
    for ruim in ("..%2F..%2Fprojeto", "..", ".hidden", "a%00b"):
        assert servidor.get(f"/api/execucoes/{ruim}").status_code in (404, 422), ruim
    assert servidor.get("/api/execucoes", params={"limit": 500}).status_code == 422


def test_execucoes_arquivo_ruim_vira_unknown_e_link_nao_e_seguido(exemplo, servidor, tmp_path):
    from langchain_seif.execucao import gravar_registro

    raiz, _ = exemplo
    set_active_project(raiz)
    gravar_registro(_registro("exec-boa"), raiz)
    pasta = raiz / ".langchain-seif" / "execucoes"
    (pasta / "quebrado.json").write_text("{nao é json", encoding="utf-8")
    (pasta / "lista.json").write_text("[1, 2]", encoding="utf-8")
    segredo = tmp_path / "fora.json"
    segredo.write_text(json.dumps({"execucao_id": "fora"}), encoding="utf-8")
    (pasta / "fora.json").symlink_to(segredo)
    adulterado = {**_registro("exec-adulterada"), "resultado_digest": "sha256:" + "0" * 64}
    (pasta / "exec-adulterada.json").write_text(json.dumps(adulterado), encoding="utf-8")
    lista = servidor.get("/api/execucoes").json()
    assert {i["execucao_id"]: i["integro"] for i in lista["itens"]} == {"exec-boa": True, "exec-adulterada": False}
    assert [u["code"] for u in lista["unknowns"]] == ["EXECUCAO_ILEGIVEL"] * 3
    assert servidor.get("/api/execucoes/fora").status_code == 422
    assert servidor.get("/api/execucoes/quebrado").status_code == 422


# --------------------------------------------------------------------------- operations[]


def test_operations_declaradas_no_descritor_v2(exemplo):
    raiz, _ = exemplo
    descritor = _cli_json("projeto", "descrever", "--projeto", str(raiz), "--sem-preflight")
    operacoes = descritor["operations"]
    assert operacoes == operacoes_declaradas()
    por_id = {o["id"]: o for o in operacoes}
    assert len(por_id) == len(operacoes)
    assert por_id["aprovacao.decidir"] == {
        "id": "aprovacao.decidir", "effect": "approve", "gate": "approver", "roles": ["approver"],
        "availability": "available", "surface": "POST /api/aprovacoes/{aprovacao_id}/decidir"}
    for o in operacoes:
        assert set(o) == {"id", "effect", "gate", "roles", "availability", "surface"}
        assert o["effect"] in {"read", "write_local", "write_remote", "approve"}
        assert o["gate"] in {"operator", "approver", "none"}
        assert (o["effect"] == "approve") == (o["gate"] == "approver" and o["roles"] == ["approver"])
        if o["effect"] != "read":
            assert o["gate"] != "none"
    assert {o["effect"] for o in operacoes} == {"read", "write_local", "approve"}
    assert por_id["projeto.descritor.ler"]["surface"] == "GET /api/projeto/descritor"
    assert por_id["comando.atualizar"]["effect"] == "write_local" and por_id["comando.atualizar"]["gate"] == "operator"
    assert por_id["projeto.diff"]["surface"] == "langchain-seif projeto diff"


def test_toda_superficie_http_declarada_existe_no_openapi():
    caminhos = app.openapi()["paths"]
    for metodo, caminho in rotas_http_declaradas():
        assert caminho in caminhos, caminho
        assert metodo.lower() in caminhos[caminho], (metodo, caminho)
    assert len(rotas_http_declaradas()) >= 40


def test_toda_superficie_cli_declarada_e_um_verbo_da_cli():
    from typer.main import get_command

    raiz = get_command(cli)
    for operacao in operacoes_declaradas():
        if not operacao["surface"].startswith("langchain-seif "):
            continue
        comando = raiz
        for parte in operacao["surface"].split()[1:]:
            if getattr(comando, "commands", None) is None or parte not in comando.commands:
                break  # argumento do verbo (por exemplo ``token gerar``): o verbo já existe
            comando = comando.commands[parte]
        else:
            continue
        assert comando is not raiz, operacao["surface"]


def test_as_17_escritas_estao_declaradas_com_operador():
    from test_f1_seguranca_rest import DEZESSETE

    declaradas = {tuple(o["surface"].split(" ", 1)): o for o in operacoes_declaradas() if " /api/" in " " + o["surface"]}

    def normalizar(caminho: str) -> str:
        return re.sub(r"/\d+", "/{}", re.sub(r"\{[a-z_]+\}", "{}", caminho))

    por_forma = {(m, normalizar(c)): o for (m, c), o in declaradas.items()}
    for metodo, caminho, _ in DEZESSETE:
        operacao = por_forma[(metodo, normalizar(caminho))]
        assert operacao["gate"] == "operator" and operacao["effect"] == "write_local" and operacao["roles"] == ["operator"]


def test_openapi_exportado_inclui_as_rotas_de_leitura():
    exportado = json.loads((RAIZ_REPO / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert exportado == app.openapi()
    for caminho in ("/api/projeto/descritor", "/api/projeto/grafo", "/api/execucoes", "/api/execucoes/{execucao_id}"):
        assert "get" in exportado["paths"][caminho]


def test_o_descritor_continua_so_leitura_com_o_banco_em_uso(exemplo):
    raiz, _ = exemplo
    with criar_sessao_local()() as sessao:
        antes = _estado_do_banco(sessao)
    _cli_json("projeto", "descrever", "--projeto", str(raiz))
    _cli_json("projeto", "grafo", "--json", "--projeto", str(raiz))
    with criar_sessao_local()() as sessao:
        assert _estado_do_banco(sessao) == antes


def _estado_do_banco(sessao):
    from langchain_seif.models import AceiteArquivo, Comando

    return ([(c.id, c.liberacao, c.efeito, c.efeito_classificado) for c in sessao.query(Comando).order_by(Comando.id)],
            [(a.arquivo, a.digest_aceito) for a in sessao.query(AceiteArquivo).order_by(AceiteArquivo.arquivo)])


def test_yaml_do_projeto_nao_e_alterado_pela_leitura(exemplo):
    raiz, _ = exemplo
    antes = yaml.safe_load((raiz / "projeto.yaml").read_text(encoding="utf-8"))
    _cli_json("projeto", "descrever", "--projeto", str(raiz))
    assert yaml.safe_load((raiz / "projeto.yaml").read_text(encoding="utf-8")) == antes
