"""S6c: testes de contexto como regressão de seleção."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from helpers_agente import Cenario
from typer.testing import CliRunner

from langchain_seif.cli import app as cli
from langchain_seif.contexto import PastaResolver, normalizar_titulo
from langchain_seif.contexto_testes import rodar_testes
from langchain_seif.models import Objetivo
from langchain_seif.release import RuntimeRelease
from langchain_seif.release_build import ReleaseRecusado, construir_release
from langchain_seif.services.preflight import preflight

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "seif-files" / "kit-exemplo"
REF = "langchain_seif.adaptadores.seif_files:SeifFilesResolver"
RUNTIME = RuntimeRelease(langchain_seif="0.1.0", langchain="1.5.2", langgraph="1.2.25", seif="não detectado")


def escrever_teste(raiz: Path, nome: str, **campos) -> None:
    pasta = raiz / "context" / "tests"
    pasta.mkdir(parents=True, exist_ok=True)
    import yaml

    (pasta / f"{nome}.yaml").write_text(yaml.safe_dump(campos, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def contexto(projeto_isolado) -> Path:
    for consumer, texto in (("vendas", "# Política de Preços\n\nNunca dê desconto.\n\n## Prazos\n\nCinco dias.\n"),
                            ("suporte", "# Segredo do suporte\n\nSó do suporte.\n")):
        pasta = projeto_isolado / "context" / consumer / "atender"
        pasta.mkdir(parents=True)
        (pasta / "regras.md").write_text(texto, encoding="utf-8")
    return projeto_isolado


def resultados(raiz: Path):
    return {r.arquivo.rsplit("/", 1)[-1]: r for r in rodar_testes(raiz, lambda _c: PastaResolver(raiz))}


def test_titulo_com_acento_e_maiusculas_casa(contexto):
    assert normalizar_titulo("Política de Preços") == "politica-de-precos"
    escrever_teste(contexto, "t1", consumer="vendas", objetivo="atender",
          deve_incluir=["regras.md#POLÍTICA DE PREÇOS", "context/vendas/atender/regras.md#prazos"])
    escrever_teste(contexto, "t2", consumer="vendas", objetivo="atender", deve_incluir=["regras.md#garantia"])
    r = resultados(contexto)
    assert r["t1.yaml"].ok and not r["t2.yaml"].ok
    assert r["t2.yaml"].falhas == ["faltou: regras.md#garantia"]


def test_nao_deve_incluir_pega_arquivo_de_outro_consumer(contexto):
    escrever_teste(contexto, "t", consumer="vendas", objetivo="atender", nao_deve_incluir=["context/suporte/atender/regras.md"])
    assert resultados(contexto)["t.yaml"].ok
    shutil.copy(contexto / "context" / "suporte" / "atender" / "regras.md", contexto / "context" / "_comum.md")
    (contexto / "context" / "_comum").mkdir()
    shutil.copy(contexto / "context" / "suporte" / "atender" / "regras.md", contexto / "context" / "_comum" / "vazou.md")
    escrever_teste(contexto, "t", consumer="vendas", objetivo="atender", nao_deve_incluir=["vazou.md#segredo-do-suporte"])
    assert resultados(contexto)["t.yaml"].falhas == ["não devia incluir: vazou.md#segredo-do-suporte"]


def test_teste_invalido_e_consumer_que_nao_resolve_falham(contexto):
    escrever_teste(contexto, "ruim", consumer="vendas")  # sem objetivo
    escrever_teste(contexto, "sem", consumer="ninguem", objetivo="atender")
    r = resultados(contexto)
    assert not r["ruim.yaml"].ok and "inválido" in r["ruim.yaml"].falhas[0]
    assert not r["sem.yaml"].ok and "não resolveu" in r["sem.yaml"].falhas[0]


# --------------------------------------------------------------------------- seif-files, corte e release


@pytest.fixture
def kit(projeto_isolado, monkeypatch, sessao):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("ADAPTADORES_PERMITIDOS", json.dumps([REF]))
    get_settings.cache_clear()
    shutil.copytree(FIXTURE, projeto_isolado / "kits" / "exemplo")
    c = Cenario(sessao, consumer="guia")
    c.objetivo.nome = "orientar"
    sessao.add(Objetivo(agente_id=c.agente.id, nome="configurar"))
    c.tool("consultar")
    c.equipe.adaptadores = {"contexto": {"ref": REF, "opcoes": {"raiz": "kits/exemplo"}}}
    sessao.commit()
    yield c
    get_settings.cache_clear()


def test_secao_que_sai_por_corte_de_orcamento_falha(kit, projeto_isolado):
    from langchain_seif.adaptadores.seif_files import SeifFilesResolver

    resolver = SeifFilesResolver(projeto_isolado, raiz="kits/exemplo")
    assert "lumen-c" not in {s for f in resolver.resolver_contexto("guia", "configurar").fontes for s in f["secoes"]}
    escrever_teste(projeto_isolado, "corte", consumer="guia", objetivo="configurar",
          deve_incluir=["knowledge/produto/c.md#lumen-c"], unknowns_esperados=["orçamento"])
    [r] = rodar_testes(projeto_isolado, lambda _c: resolver)
    assert r.falhas == ["faltou: knowledge/produto/c.md#lumen-c"]  # o unknown do corte está lá
    escrever_teste(projeto_isolado, "corte", consumer="guia", objetivo="orientar",
          deve_incluir=["policies/conduta/regras.md#conduta"], unknowns_esperados=["retrieve"])
    [r] = rodar_testes(projeto_isolado, lambda _c: resolver)
    assert r.ok


def test_preflight_avisa_ou_bloqueia_conforme_obrigatorio(kit, projeto_isolado, sessao):
    escrever_teste(projeto_isolado, "t", consumer="guia", objetivo="configurar", deve_incluir=["knowledge/produto/c.md"])
    achado = next(a for a in preflight(kit.agente.id, sessao=sessao)["achados"] if a["codigo"] == "CONTEXTO_TESTE_FALHOU")
    assert achado["status"] == "READY_WITH_UNKNOWNS"
    escrever_teste(projeto_isolado, "t", consumer="guia", objetivo="configurar", deve_incluir=["knowledge/produto/c.md"],
          obrigatorio=True)
    resultado = preflight(kit.agente.id, sessao=sessao)
    assert resultado["status"] == "BLOCKED"
    assert any(a["codigo"] == "CONTEXTO_TESTE_FALHOU" and a["status"] == "BLOCKED" for a in resultado["achados"])


def test_release_congelado_que_viola_teste_obrigatorio_e_recusado(kit, projeto_isolado, sessao):
    escrever_teste(projeto_isolado, "bom", consumer="guia", objetivo="orientar",
          deve_incluir=["agents/guia/AGENT.md#guia-de-exemplo", "policies/conduta/regras.md"], obrigatorio=True)
    _, manifesto = construir_release(sessao, projeto_isolado, kit.equipe.id, runtime=RUNTIME)
    assert manifesto.digest
    assert any(a.caminho == "context/tests/bom.yaml" for a in manifesto.artefatos) is False  # teste não vai ao release
    escrever_teste(projeto_isolado, "ruim", consumer="guia", objetivo="configurar",
          deve_incluir=["knowledge/produto/c.md#lumen-c"], obrigatorio=False)
    construir_release(sessao, projeto_isolado, kit.equipe.id, runtime=RUNTIME)  # não obrigatório: passa
    escrever_teste(projeto_isolado, "ruim", consumer="guia", objetivo="configurar",
          deve_incluir=["knowledge/produto/c.md#lumen-c"], obrigatorio=True)
    with pytest.raises(ReleaseRecusado) as erro:
        construir_release(sessao, projeto_isolado, kit.equipe.id, runtime=RUNTIME)
    assert any(a["codigo"] == "CONTEXTO_TESTE_FALHOU" for a in erro.value.achados)


def test_release_roda_os_testes_contra_o_congelado(kit, projeto_isolado, sessao, monkeypatch):
    """Mesmo que o preflight não pegue (por exemplo, rodado antes), a construção confere."""
    import langchain_seif.release_build as rb

    monkeypatch.setattr(rb, "preflight", lambda agente_id, sessao: {"status": "READY", "achados": []})
    escrever_teste(projeto_isolado, "ruim", consumer="guia", objetivo="configurar",
                   deve_incluir=["knowledge/produto/c.md#lumen-c"], obrigatorio=True)
    with pytest.raises(ReleaseRecusado, match="teste de contexto obrigatório"):
        construir_release(sessao, projeto_isolado, kit.equipe.id, runtime=RUNTIME)


def test_cli_contexto_testar(contexto):
    escrever_teste(contexto, "ok", consumer="vendas", objetivo="atender", deve_incluir=["regras.md#prazos"])
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])
    assert resultado.exit_code == 0, resultado.output
    assert json.loads(resultado.output)["passaram"] == 1

    escrever_teste(contexto, "falha", consumer="vendas", objetivo="atender", deve_incluir=["nada.md"])
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])
    assert resultado.exit_code == 1 and json.loads(resultado.output)["falharam"] == 1


def test_cli_contexto_testar_inclui_testes_do_context_project(contexto, monkeypatch):
    """O CLI público agrega os testes do adaptador SEIF além dos YAML legados locais."""
    from types import SimpleNamespace

    from langchain_seif import contexto as contexto_mod
    from langchain_seif import database, projects
    from langchain_seif.models import Equipe

    chamadas = []

    class ResolverSeif:
        projeto = Path("context-project")

        def testar(self):
            chamadas.append("testar")
            return {"total": 2, "passed": 1, "failed": 1, "unknown": 0, "requiredFailed": 1}

    equipe = SimpleNamespace(adaptadores={}, ctx_caminho="context-project")

    class Query:
        def filter(self, *_):
            return self

        def first(self):
            return None

        def all(self):
            return [equipe, equipe]

    class Sessao:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def query(self, model):
            assert model is Equipe
            return Query()

    monkeypatch.setattr(projects, "adaptadores_da_equipe", lambda *_: {"contexto": "seif-ctx"})
    monkeypatch.setattr(contexto_mod, "criar_resolver_contexto", lambda *_args, **_kwargs: ResolverSeif())
    monkeypatch.setattr(database, "sessao_somente_leitura", lambda _raiz: Sessao())
    monkeypatch.setattr("langchain_seif.cli.get_project_root", lambda: contexto)
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])

    assert resultado.exit_code == 1, resultado.output
    dados = json.loads(resultado.output)
    assert dados["total"] == 2 and dados["passaram"] == 1 and dados["falharam"] == 1
    assert dados["fontes_seif"] == [{"total": 2, "passed": 1, "failed": 1, "unknown": 0,
                                     "requiredFailed": 1, "adaptador": "seif-ctx"}]
    assert dados["sem_testes"] is False
    assert chamadas == ["testar"]

    class ResolverSeifAprovado:
        projeto = Path("context-project")

        def testar(self):
            return {"total": 1, "passed": 1, "failed": 0, "unknown": 0, "requiredFailed": 0}

    monkeypatch.setattr(contexto_mod, "criar_resolver_contexto", lambda *_args, **_kwargs: ResolverSeifAprovado())
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])
    assert resultado.exit_code == 0, resultado.output
    assert json.loads(resultado.output)["passaram"] == 1

    class ResolverSeifFalhaOpcional:
        projeto = Path("context-project")

        def testar(self):
            return {"total": 1, "passed": 0, "failed": 1, "unknown": 0, "requiredFailed": 0}

    monkeypatch.setattr(contexto_mod, "criar_resolver_contexto",
                        lambda *_args, **_kwargs: ResolverSeifFalhaOpcional())
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])
    assert resultado.exit_code == 1, resultado.output
    dados = json.loads(resultado.output)
    assert dados["falharam"] == 1 and dados["fontes_seif"][0]["requiredFailed"] == 0

    from langchain_seif.contexto_testes import testar_context_projects

    monkeypatch.setattr(contexto_mod, "criar_resolver_contexto", lambda *_args, **_kwargs: ResolverSeifAprovado())
    monkeypatch.setattr(projects, "contexto_seif_ctx_configurado", lambda _raiz: Path("alpha-context"))
    fontes = testar_context_projects(contexto, [])
    assert fontes == [{"total": 1, "passed": 1, "failed": 0, "unknown": 0,
                       "requiredFailed": 0, "adaptador": "seif-ctx"}]

    class ResolverSeifMalformed:
        projeto = Path("context-project")

        def testar(self):
            return {"total": 0}

    monkeypatch.setattr(contexto_mod, "criar_resolver_contexto", lambda *_args, **_kwargs: ResolverSeifMalformed())
    fontes = testar_context_projects(contexto, [])
    assert fontes == [{"adaptador": "seif-ctx", "erro": "RESULTADO_DE_TESTE_INVALIDO"}]

    from langchain_seif.contexto import AdaptadorIndisponivel

    def adaptador_indisponivel(*_args, **_kwargs):
        raise AdaptadorIndisponivel("seif-ctx indisponível")

    monkeypatch.setattr(contexto_mod, "criar_resolver_contexto", adaptador_indisponivel)
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])
    assert resultado.exit_code == 1, resultado.output
    dados = json.loads(resultado.output)
    assert dados["sem_testes"] is False
    assert dados["fontes_seif"] == [{"adaptador": "seif-ctx", "erro": "AdaptadorIndisponivel"}]
    assert dados["erros"] == 1 and dados["falharam"] == 1


def test_context_project_missing_or_malformed_manifest(contexto, tmp_path):
    from langchain_seif.contexto_testes import testar_context_projects

    missing = tmp_path / "no-manifest"
    missing.mkdir()
    assert testar_context_projects(missing, []) == []

    (contexto / "projeto.yaml").write_text("- invalid\n", encoding="utf-8")
    fontes = testar_context_projects(contexto, [])
    assert fontes == [{"adaptador": "seif-ctx", "erro": "TypeError"}]


def test_cli_contexto_testar_sem_banco_explicita_ausencia(contexto, monkeypatch):
    from contextlib import nullcontext

    from langchain_seif import database

    monkeypatch.setattr(database, "sessao_somente_leitura", lambda _raiz: nullcontext(None))
    monkeypatch.setattr("langchain_seif.cli.get_project_root", lambda: contexto)
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])

    assert resultado.exit_code == 0, resultado.output
    dados = json.loads(resultado.output)
    assert dados["total"] == 0 and dados["sem_testes"] is True
    assert "context/tests/*.yaml" in dados["aviso"] and "Context Project SEIF" in dados["aviso"]


def test_cli_contexto_testar_banco_legado_nao_imprime_traceback(contexto, monkeypatch):
    from sqlalchemy.exc import OperationalError

    from langchain_seif import database

    escrever_teste(contexto, "local", consumer="vendas", objetivo="atender",
                   deve_incluir=["regras.md#prazos"])

    class SessaoLegada:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def query(self, *_):
            raise OperationalError("SELECT", {}, RuntimeError("missing table"))

    monkeypatch.setattr(database, "sessao_somente_leitura", lambda _raiz: SessaoLegada())
    monkeypatch.setattr("langchain_seif.cli.get_project_root", lambda: contexto)
    resultado = CliRunner().invoke(cli, ["contexto", "testar"])

    assert resultado.exit_code == 1
    dados = json.loads(resultado.output)
    assert dados["erros"] == 1 and dados["falharam"] == 1
    assert dados["fontes_seif"] == [{"adaptador": "langchain-seif", "erro": "OperationalError"}]


def test_teste_entra_no_digest_do_projeto(contexto):
    from langchain_seif.release import calcular_digest

    antes = calcular_digest(contexto)
    escrever_teste(contexto, "novo", consumer="vendas", objetivo="atender")
    assert calcular_digest(contexto) != antes
