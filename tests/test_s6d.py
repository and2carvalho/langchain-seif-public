"""S6d: deriva de verbos CLI, verbo novo em quarentena, ``detectar_workspace`` com
``seif workspace kind`` opcional e ``x-seif`` reservado. Pin, auditoria dos verbos e contrato
das tools ``context_*`` são do seed real (privado) e são testados junto dele."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from sqlalchemy.orm import sessionmaker

from langchain_seif.catalog_sync import SEMENTE_PACOTE, sincronizar
from langchain_seif.database import Base, criar_engine
from langchain_seif.deriva_cli import (
    MARCA_CATALOGO,
    catalogo_do_cli,
    deriva_verbos,
    normalizar_verbo,
    verbos_do_seed,
)
from langchain_seif.models import Comando

RAIZ_REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def seed_copia(tmp_path) -> Path:
    destino = tmp_path / "seif"
    shutil.copytree(SEMENTE_PACOTE, destino)
    return destino


def test_normalizacao_dos_rotulos():
    assert normalizar_verbo("seif config <get|set|list>") == "config"
    assert normalizar_verbo("seif artifact export <item>@<digest>") == "artifact export"
    assert normalizar_verbo('seif how "intenção"') == "how"
    assert normalizar_verbo("seif workspace authority-bind / authority-unbind") == "workspace authority-bind"
    assert normalizar_verbo("seif init [path]") == "init"


def test_deriva_lista_verbo_inventado_como_novo_e_um_removido(seed_copia):
    cli = {v: {"verb": v, "summary_nl": "x"} for v in verbos_do_seed(seed_copia)}
    cli.pop("workspace kind")
    cli["verbo inventado"] = {"verb": "verbo inventado", "summary_nl": "Um verbo que não existe", "danger": False}
    resultado = deriva_verbos(seed_copia, catalogo=cli, motor=None)
    assert [n["verbo"] for n in resultado["novos"]] == ["verbo inventado"]
    assert resultado["novos"][0]["efeito"] == "desconhecido"  # sem classificação; danger é ignorado
    assert resultado["removidos"] == ["workspace kind"]


def test_grupo_e_verbos_do_motor_nao_viram_falso_removido(seed_copia):
    arquivo = seed_copia / "catalogo" / "cli-exemplo.json"
    dados = json.loads(arquivo.read_text())
    modelo = next(n for n in dados["NOS"] if n.get("tipo") == "cmd")
    for rotulo in ("seif gov memo <new|update>", "seif ctx resolve", "seif ctx select", "seif ctx build"):
        dados["NOS"].append({**modelo, "id": rotulo, "label": rotulo})
    arquivo.write_text(json.dumps(dados, ensure_ascii=False))
    cli = {"gov memo classify": {}, "gov memo new": {}}
    resultado = deriva_verbos(seed_copia, catalogo=cli, motor={"resolve", "test"})
    assert "gov memo" not in resultado["removidos"]
    assert "ctx resolve" not in resultado["removidos"] and "ctx select" not in resultado["removidos"]
    assert "ctx build" in resultado["removidos"]  # fora do motor informado


def test_catalogo_extraido_do_binario_sem_executar(tmp_path):
    binario = tmp_path / "seif-falso"
    corpo = json.dumps({"version": 1, "entries": [{"verb": "a b"}, {"verb": "c"}]}, indent=2).encode()
    assert corpo.startswith(MARCA_CATALOGO)
    binario.write_bytes(b"\x7fELF lixo " + corpo + b" mais lixo")
    binario.chmod(0o644)  # nem é executável: só é lido
    catalogo, origem = catalogo_do_cli(clone=tmp_path / "sem-clone", binario=str(binario))
    assert set(catalogo) == {"a b", "c"} and origem.startswith("binário")


def test_verbo_novo_sem_classificacao_nasce_em_quarentena(seed_copia, tmp_path):
    arquivo = seed_copia / "catalogo" / "cli-exemplo.json"
    dados = json.loads(arquivo.read_text())
    modelo = next(n for n in dados["NOS"] if n.get("tipo") == "cmd")
    dados["NOS"].append({**modelo, "id": "seif verbo inventado", "label": "seif verbo inventado", "desc": "x"})
    arquivo.write_text(json.dumps(dados, ensure_ascii=False))
    engine = criar_engine(f"sqlite:///{tmp_path / 's6d.db'}")
    Base.metadata.create_all(engine)
    try:
        sincronizar(engine=engine, fontes_dir=seed_copia, validar_verbos=False)
        with sessionmaker(bind=engine)() as sessao:
            comando = sessao.query(Comando).filter_by(nome="seif verbo inventado").one()
            assert comando.liberacao == "quarentena" and not comando.efeito_classificado
            assert comando.efeito == "write" and comando.aprovacao == "humana"
    finally:
        engine.dispose()


def test_detectar_workspace_usa_workspace_kind_quando_ligado(fake_seif, tmp_path, monkeypatch):
    from langchain_seif.config import get_settings
    from langchain_seif.ligacoes import PADROES, detectar_workspace

    assert PADROES["detectar_workspace"] is detectar_workspace
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".seif-lite").mkdir()
    (ws / ".fake-kind").write_text("member")
    assert detectar_workspace(ws) == "lite"  # desligado: sonda de arquivos
    monkeypatch.setenv("LANGCHAIN_SEIF_WORKSPACE_KIND_CLI", "1")
    get_settings.cache_clear()
    assert detectar_workspace(ws) == "membro"
    (ws / ".fake-kind").write_text("full")
    assert detectar_workspace(ws) == "store"
    (ws / ".fake-kind").unlink()  # o verbo falha: cai na sonda
    assert detectar_workspace(ws) == "lite"
    (ws / ".fake-kind").write_text("desconhecido")
    assert detectar_workspace(ws) == "lite"
    get_settings.cache_clear()


def test_x_seif_e_aceito_como_proveniencia():
    from langchain_seif.integracao import conferir_extensoes
    from langchain_seif.release import ReleaseExtensoes

    extensoes = ReleaseExtensoes.model_validate({"release": {"x-seif": {
        "rotulo": "production", "promocao": "candidata", "captura": "sha256:" + "0" * 64}}})
    relatorio = conferir_extensoes(extensoes, {})
    assert relatorio.ok and any("x-seif" in a for a in relatorio.avisos)


def test_classe_do_cli_e_so_alerta_de_divergencia(seed_copia):
    cli = {v: {"verb": v, "effect": "unknown"} for v in verbos_do_seed(seed_copia)}
    cli["status"]["effect"] = "write_local"     # nós: read
    cli["status"]["writes"] = ["store"]
    cli["memory query"]["effect"] = "read"      # nós: write
    cli["doctor"]["effect"] = "unknown"         # nós: read; unknown não diz nada
    resultado = deriva_verbos(seed_copia, catalogo=cli, motor=None)
    por_verbo = {d["verbo"]: d for d in resultado["divergencias_de_efeito"]}
    assert set(por_verbo) == {"status", "memory query"}
    assert por_verbo["status"]["writes"] == ["store"] and "write_local" in por_verbo["status"]["motivo"]
    assert "continua write" in por_verbo["memory query"]["motivo"]
    # Nada muda na classificação: a divergência é relatório.
    classificacoes = yaml.safe_load((seed_copia / "efeitos.yaml").read_text())["classificacoes"]
    assert classificacoes["seif status"]["efeito"] == "read" and classificacoes["seif memory query"]["efeito"] == "write"


def test_seed_gerar_usa_a_classe_do_cli_so_como_proposta(tmp_path):
    from langchain_seif.seed_gerar import gerar_seed

    catalogo = {"version": 1, "entries": [
        {"verb": "status", "group": "status", "summary_nl": "Estado", "effect": "read"},
        {"verb": "push", "group": "push", "summary_nl": "Envia", "effect": "write_remote", "writes": ["engine"]},
        {"verb": "misterio", "group": "x", "summary_nl": "?", "effect": "unknown"},
    ]}
    binario = tmp_path / "seif-falso"
    binario.write_bytes(b"x " + json.dumps(catalogo, indent=2).encode())
    destino = tmp_path / "fontes" / "seif"
    resumo = gerar_seed(destino, binario=str(binario), clone=tmp_path / "sem", com_mcp=False)
    assert resumo["propostas_do_cli"] == 2 and resumo["classificadas"] == 0
    efeitos = yaml.safe_load((destino / "efeitos.yaml").read_text())
    assert efeitos["classificacoes"] == {} and efeitos["padroes"]["cli"]["efeito"] == "write"
    propostas = yaml.safe_load((destino / "efeitos_propostos.yaml").read_text())["propostas"]
    assert propostas == {"seif push": {"effect": "write_remote", "writes": ["engine"]},
                         "seif status": {"effect": "read", "writes": None}}
    engine = criar_engine(f"sqlite:///{tmp_path / 'p.db'}")
    Base.metadata.create_all(engine)
    try:
        sincronizar(engine=engine, fontes_dir=destino, validar_verbos=False)
        with sessionmaker(bind=engine)() as sessao:
            comandos = {c.nome: c for c in sessao.query(Comando)}
            assert comandos["seif status"].efeito == "write" and comandos["seif misterio"].efeito == "write"
            assert {c.liberacao for c in comandos.values()} == {"quarentena"}
    finally:
        engine.dispose()


# --------------------------------------------------------------------------- S6d.2: catálogo no commit do pin


def _git(repo, *args):
    import subprocess

    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={"PATH": __import__("os").environ["PATH"], "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(repo)}).stdout.strip()


@pytest.fixture
def clone_com_dois_commits(tmp_path, seed_copia):
    if shutil.which("git") is None:
        pytest.skip("git indisponível")
    clone = tmp_path / "seif-cli"
    (clone / "internal" / "capability").mkdir(parents=True)
    (clone / "internal" / "contextengine").mkdir(parents=True)
    _git(clone, "init", "-q")
    catalogo = clone / "internal" / "capability" / "catalog.json"
    verbos = sorted(verbos_do_seed(seed_copia))
    catalogo.write_text(json.dumps({"version": 1, "entries": [{"verb": v, "engine": "none"} for v in verbos]}))
    (clone / "internal" / "contextengine" / "ENGINE_COMMANDS").write_text("resolve\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "pin")
    pin = _git(clone, "rev-parse", "--short=7", "HEAD")
    entradas = [{"verb": v, "engine": "none"} for v in verbos] + [{"verb": "inspect", "engine": "optional"}]
    catalogo.write_text(json.dumps({"version": 1, "entries": entradas}))
    _git(clone, "commit", "-qam", "verbo novo")
    return clone, pin


def test_deriva_no_commit_do_pin_ignora_o_head_do_clone(clone_com_dois_commits, seed_copia):
    clone, pin = clone_com_dois_commits
    fonte = seed_copia / "fonte.yaml"
    dados = yaml.safe_load(fonte.read_text()) or {}
    fonte.write_text(yaml.safe_dump({**dados, "pin": {"seif_cli_commit": pin}}))
    no_head = deriva_verbos(seed_copia, clone=clone, binario=False)
    assert [n["verbo"] for n in no_head["novos"]] == ["inspect"] and no_head["novos"][0]["engine"] == "optional"
    assert no_head["engine_do_cli"] == {"none": len(verbos_do_seed(seed_copia)), "optional": 1}
    no_pin = deriva_verbos(seed_copia, clone=clone, binario=False, commit="pin")
    assert no_pin["novos"] == [] and no_pin["removidos"] == [] and no_pin["origem"].endswith(f"@ {pin}")


def test_commit_ausente_ou_invalido_deixa_o_catalogo_indisponivel(clone_com_dois_commits):
    clone, _ = clone_com_dois_commits
    for commit in ("0000000", "HEAD; rm -rf /", "--output=x"):
        catalogo, origem = catalogo_do_cli(clone, commit=commit)
        assert catalogo == {} and origem.startswith("indisponível")
    assert catalogo_do_cli(clone, commit="0000000")[0] == {}
