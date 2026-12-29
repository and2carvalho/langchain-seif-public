"""S13a: seed mínimo no pacote, seed completo gerado do binário, e nada interno no público."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from helpers_publicacao import candidatos, hashes_sensiveis, tem_nome_sensivel
from sqlalchemy.orm import sessionmaker

from langchain_seif.catalog_sync import SEMENTE_PACOTE, semente_seif, sincronizar
from langchain_seif.database import Base, criar_engine
from langchain_seif.models import Comando
from langchain_seif.seed_gerar import SeedIndisponivel, gerar_seed

RAIZ = Path(__file__).resolve().parents[1]


def binario_falso(pasta: Path) -> Path:
    catalogo = {"version": 1, "entries": [
        {"verb": "status", "group": "status", "summary_nl": "Mostra o estado",
         "flags": [{"name": "json", "description": "JSON"}]},
        {"verb": "gov memo new", "group": "gov", "summary_nl": "Cria memo", "danger": False},
    ]}
    caminho = pasta / "seif-falso"
    caminho.write_bytes(b"\x7fELF " + json.dumps(catalogo, indent=2).encode() + b" fim")
    return caminho


def listar_falso(servidor, args):
    if servidor == "seif-context":
        raise TimeoutError("sem resposta")
    return [{"name": "artifact_read", "description": "Lê", "inputSchema": {"type": "object", "properties": {}}}]


def test_seed_do_pacote_e_minimo():
    nos = [n for f in (SEMENTE_PACOTE / "catalogo").glob("*.json") for n in json.loads(f.read_text())["NOS"]]
    assert len(nos) <= 15
    assert "/" not in yaml.safe_load((SEMENTE_PACOTE / "taxonomia.yaml").read_text())["fonte"].split("`")[0]
    efeitos = yaml.safe_load((SEMENTE_PACOTE / "efeitos.yaml").read_text())
    assert efeitos["padroes"]["mcp"]["efeito"] == "write"  # desconhecida nunca nasce read


def test_semente_seif_aceita_seed_privado_pela_variavel(tmp_path, monkeypatch):
    assert semente_seif() == SEMENTE_PACOTE
    (tmp_path / "taxonomia.yaml").write_text("CATEGORIAS: []\n")
    monkeypatch.setenv("LANGCHAIN_SEIF_SEED_SEIF", str(tmp_path))
    assert semente_seif() == tmp_path.resolve()
    monkeypatch.setenv("LANGCHAIN_SEIF_SEED_SEIF", str(tmp_path / "nao-existe"))
    assert semente_seif() == SEMENTE_PACOTE


def _base(pasta: Path, commit_status: str) -> Path:
    base = pasta / "base"
    base.mkdir(exist_ok=True)
    (base / "efeitos.yaml").write_text(yaml.safe_dump({"versao": 1, "padroes": {}, "classificacoes": {
        "seif status [--json]": {"tipo": "cli", "nome": "seif status [--json]", "efeito": "read",
                                 "aprovacao": "nenhuma", "motivo": "lê", "revisor": f"auditoria (seif-cli {commit_status})",
                                 "data": "2026-12-05"},
        "artifact_read": {"tipo": "mcp", "nome": "artifact_read", "efeito": "read", "aprovacao": "nenhuma",
                          "motivo": "lê", "revisor": "x", "auditado_em_commit": "aaaa111", "data": "2026-12-05"},
    }}))
    return base


def test_gerar_seed_do_binario_e_reaproveitar_classificacoes(tmp_path):
    destino = tmp_path / "projeto" / "fontes" / "seif"
    resumo = gerar_seed(destino, base=_base(tmp_path, "aaaa111"), binario=str(binario_falso(tmp_path)),
                        clone=tmp_path / "sem", listar_mcp=listar_falso, commit_atual="aaaa1112233")
    assert resumo["verbos_cli"] == 2 and resumo["tools_mcp"] == 1 and resumo["classificadas"] == 2
    assert any("seif-context" in a for a in resumo["avisos"])
    efeitos = yaml.safe_load((destino / "efeitos.yaml").read_text())
    assert efeitos["classificacoes"]["seif status"]["efeito"] == "read"
    assert efeitos["classificacoes"]["seif status"]["auditado_em_commit"] == "aaaa111"
    engine = criar_engine(f"sqlite:///{tmp_path / 'g.db'}")
    Base.metadata.create_all(engine)
    try:
        sincronizar(engine=engine, fontes_dir=destino, validar_verbos=False)
        with sessionmaker(bind=engine)() as sessao:
            comandos = {c.nome: c for c in sessao.query(Comando)}
            assert set(comandos) == {"seif status", "seif gov memo new", "artifact_read"}
            assert comandos["seif gov memo new"].efeito == "write"  # sem base: escrita presumida
            assert all(c.liberacao == "quarentena" for c in comandos.values())
    finally:
        engine.dispose()
    with pytest.raises(SeedIndisponivel, match="não está vazia"):
        gerar_seed(destino, binario=str(binario_falso(tmp_path)), clone=tmp_path / "sem", com_mcp=False)
    with pytest.raises(SeedIndisponivel, match="indisponível"):
        gerar_seed(tmp_path / "outro", binario=str(tmp_path / "nada"), clone=tmp_path / "sem", com_mcp=False)


def test_classificacao_de_outro_commit_nao_e_reaplicada(tmp_path):
    base = _base(tmp_path, "bbbb222")
    argumentos = {"base": base, "binario": str(binario_falso(tmp_path)), "clone": tmp_path / "sem",
                  "listar_mcp": listar_falso, "commit_atual": "aaaa111"}
    resumo = gerar_seed(tmp_path / "a", **argumentos)
    assert resumo["de_outro_commit"] == ["seif status"] and any("outro commit" in a for a in resumo["avisos"])
    efeitos = yaml.safe_load((tmp_path / "a" / "efeitos.yaml").read_text())
    assert "seif status" not in efeitos["classificacoes"]  # fica no padrão: write, aprovação humana
    assert efeitos["padroes"]["cli"]["efeito"] == "write"
    sem_commit = gerar_seed(tmp_path / "b", **{**argumentos, "commit_atual": None})
    assert set(sem_commit["de_outro_commit"]) == {"seif status", "artifact_read"}
    aceito = gerar_seed(tmp_path / "c", **argumentos, aceitar_base_diferente=True)
    assert aceito["de_outro_commit"] == [] and aceito["classificadas"] == 2


def test_listagem_mcp_roda_o_seif_em_area_descartavel(tmp_path, monkeypatch):
    import os
    import sys

    from langchain_seif.config import get_settings
    from langchain_seif.seed_gerar import _listar_mcp_padrao

    registro = tmp_path / "ambiente.txt"
    servidor = RAIZ / "tests" / "fakes" / "mcp_fake_server.py"
    falso = tmp_path / "seif-mcp-falso"
    falso.write_text(f'#!/bin/sh\necho "$HOME|$SEIF_HOME|$(pwd)" > {registro}\nexec {sys.executable} {servidor}\n')
    falso.chmod(0o755)
    monkeypatch.setenv("SEIF_BIN", str(falso))
    get_settings.cache_clear()
    try:
        tools = _listar_mcp_padrao("seif", ["mcp", "serve"])
    finally:
        get_settings.cache_clear()
    assert {t["name"] for t in tools} == {"ler_noticia", "publicar_nota"}
    casa, seif_home, cwd = registro.read_text().strip().split("|")
    assert casa != os.environ["HOME"] and "seed-gerar-" in casa and seif_home == f"{casa}/.seif"
    assert "seed-gerar-" in cwd and not Path(casa).exists()  # a área some ao terminar


# --------------------------------------------------------------------------- varredura do público

CAMINHO_ABSOLUTO = re.compile(r"/(Users|home)/[A-Za-z0-9._-]+/")
PUBLICOS = ("src/", "tests/", "scripts/", "static/", "README.md", "SECURITY.md", "CONTRIBUTING.md", "LICENSE",
            "pyproject.toml", "uv.lock", ".env.exemple", ".gitignore", "docs/publico/", "docs/openapi.json",
            "docs/ReleaseManifest.schema.json", "docs/ProjectDescriptor.v2.schema.json",
            "docs/ProjectGraph.v2.schema.json", "docs/Execucao.v1.schema.json", "docs/relatorio-paridade.md",
            "docs/view/", "studio/")


def _arquivos_publicos() -> list[Path]:
    listados = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=RAIZ,
                              capture_output=True, text=True, check=False).stdout.split()
    return [RAIZ / p for p in listados if p.startswith(PUBLICOS) and (RAIZ / p).is_file()]


def test_publico_nao_cita_nomes_sensiveis_nem_caminhos_absolutos():
    hashes = hashes_sensiveis()
    achados = []
    for arquivo in _arquivos_publicos():
        try:
            texto = arquivo.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if CAMINHO_ABSOLUTO.search(texto):
            achados.append(f"{arquivo.relative_to(RAIZ)}: caminho absoluto")
        # O identificador normativo do formato importado é necessário para interoperar.
        # A exceção cobre somente o literal exato, sem isentar o restante do arquivo.
        sufixo_formato = "workstation.project.v1"
        prefixo_formato = "seif-context-"
        formato_externo = prefixo_formato + sufixo_formato
        caminho = arquivo.relative_to(RAIZ).as_posix()
        if (caminho.startswith("src/langchain_seif/adaptadores/estrangeiros/")
                or caminho in {"tests/test_s21.py", "docs/publico/importadores-de-formato-estrangeiro.md"}):
            texto = texto.replace(formato_externo, "formato-externo-v1")
            if caminho == "tests/test_s21.py":
                texto = texto.replace(formato_externo.removesuffix("v1") + "v2", "formato-externo-v2")
                texto = texto.replace(prefixo_formato + sufixo_formato.split(".")[0], "origem-externa")
        if tem_nome_sensivel(texto, hashes):
            achados.append(f"{arquivo.relative_to(RAIZ)}: nome sensível")
    assert not achados, achados


def test_codigo_nao_aponta_para_docs_internas():
    """O público não cita o número de decisões, docs internas nem o caderno de notas."""
    internas = re.compile("|".join((r"decis(?:ão|ao|ões|oes) \d+", r"docs/\d\d", r"\]\(\d\d-",
                                     "note" + "pad/", "ROAD" + "MAP", "Brain" + "storm")))
    achados = [f"{p.relative_to(RAIZ)}:{n}" for p in _arquivos_publicos()
               if p.suffix in {".py", ".md", ".yaml", ".toml", ".mjs"} and "fixtures" not in p.parts
               for n, linha in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if internas.search(linha)]
    assert not achados, achados[:20]


def test_publico_so_linka_documentos_publicos():
    """Links relativos das docs públicas e do README só levam a arquivos públicos que existem."""
    quebrados = []
    for arquivo in [p for p in _arquivos_publicos() if p.suffix == ".md"]:
        for alvo in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", arquivo.read_text(encoding="utf-8")):
            destino = (arquivo.parent / alvo).resolve()
            relativo = destino.relative_to(RAIZ).as_posix() if destino.is_relative_to(RAIZ) else alvo
            if not destino.exists() or not (relativo + ("/" if destino.is_dir() else "")).startswith(PUBLICOS):
                quebrados.append(f"{arquivo.relative_to(RAIZ)} -> {alvo}")
    assert not quebrados, quebrados


def test_varredura_pega_variacoes_de_grafia():

    hashes = {hashlib.sha256(f.encode()).hexdigest() for f in ("nome-proibido", "nomeproibido")}
    for texto in ("nome-proibido", "nome_proibido", "Nome Proibido", "nomeProibido", "NomeProibido",
                  "x nomeproibido y", "pasta/nome_proibido/arquivo.py"):
        assert tem_nome_sensivel(texto, hashes), texto
    assert not tem_nome_sensivel("nome permitido proibir", hashes)
    assert {"nome-proibido", "nomeproibido"} <= candidatos("o nomeProibido aqui")


# --------------------------------------------------------------------------- pacote


def test_wheel_so_leva_arquivos_rastreados_do_pacote(tmp_path):
    """O wheel não pode levar resíduo de build/ (catálogo real antigo) nem docs internas.

    Constrói como quem publica (``uv build --wheel`` na raiz). Se já havia um ``build/`` com
    resíduo, o teste falha: apague ``build/`` e ``dist/`` antes de construir.
    """
    import shutil
    import zipfile

    if shutil.which("uv") is None:
        pytest.skip("uv indisponível")
    havia_build = (RAIZ / "build").exists()
    try:
        processo = subprocess.run(["uv", "build", "--wheel", "--offline", "--out-dir", str(tmp_path), "-q"],
                                  cwd=RAIZ, capture_output=True, text=True, timeout=600, check=False)
        if processo.returncode != 0:
            pytest.skip(f"build indisponível offline: {processo.stderr.strip()[-200:]}")
        roda = next(tmp_path.glob("*.whl"))
        with zipfile.ZipFile(roda) as pacote:
            nomes = [n for n in pacote.namelist() if not n.split("/")[0].endswith(".dist-info")]
    finally:
        if not havia_build:
            shutil.rmtree(RAIZ / "build", ignore_errors=True)
    proibidos = [n for n in nomes if re.search(r"catalogo-html|efeitos_cli|(^|/)docs/|notepad|seed-seif", n)]
    assert not proibidos, proibidos
    rastreados = set(subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "src"], cwd=RAIZ, capture_output=True, text=True,
                                    check=True).stdout.split())
    sobras = [n for n in nomes if f"src/{n}" not in rastreados]
    assert not sobras, f"fora do git (resíduo de build/?): {sobras[:10]}"
