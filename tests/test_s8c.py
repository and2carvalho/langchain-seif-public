"""S8c: adaptador langfuse da porta de skills, com servidor HTTP falso do Langfuse."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from helpers_agente import Cenario, Eventos, FakeChat, cfg, fim
from langchain_core.messages import AIMessage, HumanMessage

from langchain_seif.aceites import registrar_aceite
from langchain_seif.graph import construir_agente
from langchain_seif.release import criar_release_manifest, runtime_atual
from langchain_seif.services.preflight import preflight
from langchain_seif.skills.langfuse import LangfuseSkills, LangfuseSkillsIndisponivel
from langchain_seif.skills.modelos import SelecaoSkill
from langchain_seif.skills.selecao import selecoes_do_release
from langchain_seif.skills.validador import ErroSkill, SkillAdulterada

CHAVES = ("pk-lf-teste", "sk-lf-teste")


def skill_md(nome: str, descricao: str, corpo: str) -> str:
    return f"---\nname: {nome}\ndescription: {descricao}\n---\n{corpo}\n"


def arquivo(caminho: str, conteudo: str, *, adulterar: bool = False) -> dict:
    dados = conteudo.encode("utf-8")
    hash_b64 = base64.b64encode(hashlib.sha256(b"outro" if adulterar else dados).digest()).decode()
    return {"id": caminho, "path": caminho, "blobId": "b", "sha256Hash": hash_b64,
            "contentType": "text/markdown", "contentLength": len(dados), "content": conteudo}


class Servidor:
    """Langfuse falso: versões imutáveis por skill e rótulos que apontam para versões."""

    def __init__(self):
        self.versoes: dict[str, dict[int, list[dict]]] = {}
        self.rotulos: dict[str, dict[str, int]] = {}
        self.pedidos: list[dict] = []
        servidor = self

        class Tratador(BaseHTTPRequestHandler):
            def log_message(self, *_):
                return None

            def do_GET(self):
                url = urlparse(self.path)
                params = {k: v[0] for k, v in parse_qs(url.query).items()}
                servidor.pedidos.append({"caminho": url.path, **params})
                esperado = "Basic " + base64.b64encode(":".join(CHAVES).encode()).decode()
                if self.headers.get("Authorization") != esperado:
                    return self._json(401, {"message": "unauthorized"})
                prefixo = "/api/public/skills/"
                nome = url.path[len(prefixo):] if url.path.startswith(prefixo) else ""
                if nome not in servidor.versoes:
                    return self._json(404, {"message": "not found"})
                versao = int(params["version"]) if "version" in params else (
                    servidor.rotulos[nome].get(params.get("label", "production"))
                )
                if versao not in servidor.versoes[nome]:
                    return self._json(404, {"message": "not found"})
                return self._json(200, {
                    "id": f"{nome}-{versao}", "name": nome, "description": "d", "version": versao,
                    "labels": [r for r, v in servidor.rotulos[nome].items() if v == versao],
                    "tags": [], "frontmatter": {}, "files": servidor.versoes[nome][versao],
                })

            def _json(self, codigo, corpo):
                dados = json.dumps(corpo).encode()
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    def publicar(self, nome: str, versao: int, arquivos: list[dict], *rotulos: str) -> None:
        self.versoes.setdefault(nome, {})[versao] = arquivos
        for rotulo in rotulos:
            self.rotulos.setdefault(nome, {})[rotulo] = versao


@pytest.fixture
def langfuse(monkeypatch):
    servidor = Servidor()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", CHAVES[0])
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", CHAVES[1])
    monkeypatch.setenv("LANGFUSE_BASE_URL", servidor.url)
    servidor.publicar("revisao", 1, [arquivo("SKILL.md", skill_md("revisao", "Revisa v1", "CORPO-V1"))], "production")
    servidor.publicar("revisao", 2, [
        arquivo("SKILL.md", skill_md("revisao", "Revisa v2", "CORPO-V2")),
        arquivo("references/guia.md", "GUIA-V2"),
    ], "latest")
    yield servidor
    servidor.http.shutdown()


def rotulo(nome="production"):
    return SelecaoSkill(modo="rotulo", rotulo=nome)


def test_rotulo_resolve_uma_vez_e_fica_fixo_durante_a_execucao(langfuse):
    fonte = LangfuseSkills({"revisao": rotulo()})
    assert fonte.ler("revisao", "SKILL.md").strip() == "CORPO-V1"
    langfuse.publicar("revisao", 2, langfuse.versoes["revisao"][2], "production")  # rótulo muda
    assert fonte.ler("revisao", "SKILL.md").strip() == "CORPO-V1"  # mesma execução: fixo
    assert len(langfuse.pedidos) == 1
    assert fonte.versoes_resolvidas() == [{
        "nome": "revisao", "fonte": "langfuse", "modo": "rotulo", "rotulo": "production",
        "versao": 1, "digest": fonte.manifesto("revisao").digest,
    }]
    nova = LangfuseSkills({"revisao": rotulo()})  # nova execução: novo rótulo vale
    assert nova.ler("revisao", "references/guia.md") == "GUIA-V2"
    assert langfuse.pedidos[-1] == {"caminho": "/api/public/skills/revisao", "includeContent": "true",
                                    "label": "production"}


def test_fixo_verifica_versao_e_sha256(langfuse):
    digest = LangfuseSkills({"revisao": SelecaoSkill(modo="rotulo", rotulo="latest")}).manifesto("revisao").digest
    fixa = LangfuseSkills({"revisao": SelecaoSkill(modo="fixo", versao="2", sha256=digest)})
    assert fixa.manifesto("revisao").descricao == "Revisa v2"
    assert langfuse.pedidos[-1]["version"] == "2"
    errada = LangfuseSkills({"revisao": SelecaoSkill(modo="fixo", versao="1", sha256=digest)})
    with pytest.raises(SkillAdulterada, match="diverge"):
        errada.manifesto("revisao")
    with pytest.raises(ErroSkill, match="versao"):
        LangfuseSkills({"revisao": SelecaoSkill(modo="fixo", sha256=digest)}).manifesto("revisao")


def test_o_digest_do_langfuse_e_igual_ao_da_pasta(langfuse, tmp_path):
    from langchain_seif.skills.validador import validar_skill

    pasta = tmp_path / "revisao"
    (pasta / "references").mkdir(parents=True)
    (pasta / "SKILL.md").write_text(skill_md("revisao", "Revisa v2", "CORPO-V2"), encoding="utf-8")
    (pasta / "references" / "guia.md").write_text("GUIA-V2", encoding="utf-8")
    remoto = LangfuseSkills({"revisao": rotulo("latest")}).manifesto("revisao")
    assert remoto.digest == validar_skill(pasta).digest  # o mesmo pin vale nos dois adaptadores


def test_conteudo_adulterado_ou_caminho_fora_sao_recusados(langfuse):
    langfuse.publicar("ruim", 1, [arquivo("SKILL.md", skill_md("ruim", "x", "y"), adulterar=True)], "production")
    with pytest.raises(SkillAdulterada, match="sha256Hash"):
        LangfuseSkills({"ruim": rotulo()}).manifesto("ruim")
    langfuse.publicar("fora", 1, [
        arquivo("SKILL.md", skill_md("fora", "x", "y")), arquivo("../segredo.md", "x"),
    ], "production")
    with pytest.raises(SkillAdulterada, match="Caminho"):
        LangfuseSkills({"fora": rotulo()}).manifesto("fora")
    langfuse.publicar("outro", 1, [arquivo("SKILL.md", skill_md("nome-diferente", "x", "y"))], "production")
    with pytest.raises(ErroSkill, match="nome"):
        LangfuseSkills({"outro": rotulo()}).manifesto("outro")
    fonte = LangfuseSkills({"revisao": rotulo()})
    with pytest.raises(ValueError):
        fonte.ler("revisao", "../SKILL.md")
    with pytest.raises(ErroSkill):
        fonte.manifesto("nao-selecionada")


def test_credenciais_so_por_variavel_de_ambiente(langfuse, monkeypatch):
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "errada")
    with pytest.raises(LangfuseSkillsIndisponivel, match="401"):
        LangfuseSkills({"revisao": rotulo()}).manifesto("revisao")
    monkeypatch.delenv("LANGFUSE_SECRET_KEY")
    with pytest.raises(LangfuseSkillsIndisponivel, match="LANGFUSE_SECRET_KEY"):
        LangfuseSkills({"revisao": rotulo()}).manifesto("revisao")


def test_release_fixo_e_verificado_pelo_adaptador(langfuse):
    digest = LangfuseSkills({"revisao": rotulo()}).manifesto("revisao").digest
    manifesto = criar_release_manifest(
        projeto="p", equipe="e", policy_digest="sha256:" + "1" * 64, runtime=runtime_atual(seif="1"),
        skills=[{
            "id": "revisao", "pin": {"tipo": "sha256", "valor": digest}, "fonte": "langfuse",
            "selecao": {"modo": "fixo", "versao": "1", "sha256": digest},
        }],
    )
    selecoes = selecoes_do_release(manifesto)
    assert LangfuseSkills(selecoes).manifesto("revisao").digest == digest
    langfuse.publicar("revisao", 1, langfuse.versoes["revisao"][2], "production")  # v1 trocada no servidor
    with pytest.raises(SkillAdulterada):
        LangfuseSkills(selecoes).manifesto("revisao")


# --------------------------------------------------------------------------- projeto e agente


def configurar_projeto(sessao, raiz, texto: str, *, aceitar: bool = True):
    c = Cenario(sessao)
    c.equipe.adaptadores = {"skills": "langfuse"}
    sessao.commit()
    (raiz / "skills").mkdir(exist_ok=True)
    (raiz / "skills" / "fontes.yaml").write_text(texto, encoding="utf-8")
    if aceitar:
        registrar_aceite(raiz, ["skills/fontes.yaml"], quem="teste", motivo="fixture", sessao=sessao)
    return c


SELECAO_ROTULO = "versao: 1\nlangfuse:\n  revisao: {modo: rotulo, rotulo: production}\n"


def test_preflight_avisa_rotulo_e_bloqueia_sem_aceite_ou_credenciais(langfuse, sessao, projeto_isolado, monkeypatch):
    c = configurar_projeto(sessao, projeto_isolado, SELECAO_ROTULO, aceitar=False)
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert "SKILLS_SEM_ACEITE" in codigos
    registrar_aceite(projeto_isolado, ["skills/fontes.yaml"], quem="teste", motivo="ok", sessao=sessao)
    resultado = preflight(c.agente.id, sessao=sessao)
    aviso = next(a for a in resultado["achados"] if a["codigo"] == "SKILL_POR_ROTULO")
    assert aviso["status"] == "READY_WITH_UNKNOWNS" and resultado["status"] == "READY_WITH_UNKNOWNS"
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY")
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert "LANGFUSE_SEM_CREDENCIAIS" in codigos


def test_agente_usa_skill_do_langfuse_e_registra_a_versao_no_trace(langfuse, sessao, projeto_isolado):
    from langchain_core.callbacks import BaseCallbackHandler

    c = configurar_projeto(sessao, projeto_isolado, SELECAO_ROTULO)
    eventos = Eventos()
    modelos: list[FakeChat] = []

    def fabrica(_agente):
        modelo = FakeChat(messages=iter([AIMessage(content="", tool_calls=[{"name": "ler_skill", "args": {"nome": "revisao"}, "id": "s1"}]), fim("ok")]))
        modelos.append(modelo)
        return modelo

    agente = construir_agente(c.agente.id, "o", sessao=sessao, model_factory=fabrica, observador=eventos)
    assert [s["versao"] for s in agente.skills] == [1]
    referencia = dict(agente.skills[0])
    referencia["skill"] = referencia.pop("nome")
    assert ("skill_resolvida", referencia) in eventos.itens
    langfuse.publicar("revisao", 2, langfuse.versoes["revisao"][2], "production")  # muda no meio

    class Captura(BaseCallbackHandler):
        def __init__(self):
            self.metadados: list = []

        def on_chain_start(self, serialized, inputs, *, metadata=None, **kwargs):
            self.metadados.append(metadata or {})

    captura = Captura()
    final = agente.invoke({"messages": [HumanMessage("revise")], "inputs": {}},
                          {**cfg(), "callbacks": [captura]})
    assert any("CORPO-V1" in str(m.content) for m in final["messages"])  # a versão do início
    assert "Revisa v1" in " ".join(str(m.content) for m in modelos[0].vistas)
    assert any(m.get("skills") == agente.skills for m in captura.metadados)


# --------------------------------------------------------------------------- C1: fixo em produção


def test_release_recusa_skill_por_rotulo():
    from pydantic import ValidationError

    base = {"projeto": "p", "equipe": "e", "policy_digest": "sha256:" + "1" * 64,
            "runtime": runtime_atual(seif="1")}
    with pytest.raises(ValidationError, match="fixo"):
        criar_release_manifest(**base, skills=[{
            "id": "revisao", "pin": {"tipo": "sha256", "valor": "sha256:" + "2" * 64},
            "fonte": "langfuse", "selecao": {"modo": "rotulo", "rotulo": "production"},
        }])
    with pytest.raises(ValidationError, match="versão"):
        criar_release_manifest(**base, skills=[{
            "id": "revisao", "pin": {"tipo": "sha256", "valor": "sha256:" + "2" * 64},
            "fonte": "langfuse", "selecao": {"modo": "fixo", "sha256": "sha256:" + "2" * 64},
        }])


def test_referencias_skills_fixa_o_rotulo_atual_e_o_release_confere(langfuse, sessao, projeto_isolado):
    from langchain_seif.release import SkillSemPin, referencias_skills

    configurar_projeto(sessao, projeto_isolado, SELECAO_ROTULO)
    refs = referencias_skills(projeto_isolado, fonte="langfuse", sessao=sessao)
    assert [(r.id, r.selecao.modo, r.selecao.versao) for r in refs] == [("revisao", "fixo", "1")]
    base = {"projeto": "p", "equipe": "e", "policy_digest": "sha256:" + "1" * 64,
            "runtime": runtime_atual(seif="1")}
    manifesto = criar_release_manifest(
        projeto_dir=projeto_isolado, fonte_skills="langfuse", sessao=sessao, **base,
        skills=[r.model_dump(mode="json") for r in refs],
    )
    assert LangfuseSkills(selecoes_do_release(manifesto)).manifesto("revisao").digest == refs[0].pin.valor
    with pytest.raises(SkillSemPin, match="sem pin"):
        criar_release_manifest(projeto_dir=projeto_isolado, fonte_skills="langfuse", sessao=sessao, **base)


def test_release_da_pasta_exige_pin_atual(projeto_isolado):
    from langchain_seif.release import SkillSemPin, referencias_skills

    pasta = projeto_isolado / "skills" / "local"
    pasta.mkdir(parents=True)
    (pasta / "SKILL.md").write_text(skill_md("local", "Local", "CORPO"), encoding="utf-8")
    base = {"projeto": "p", "equipe": "e", "policy_digest": "sha256:" + "1" * 64,
            "runtime": runtime_atual(seif="1")}
    refs = [r.model_dump(mode="json") for r in referencias_skills(projeto_isolado)]
    criar_release_manifest(projeto_dir=projeto_isolado, **base, skills=refs)
    (pasta / "SKILL.md").write_text(skill_md("local", "Local", "MUDOU"), encoding="utf-8")
    with pytest.raises(SkillSemPin, match="divergente"):
        criar_release_manifest(projeto_dir=projeto_isolado, **base, skills=refs)


@pytest.fixture
def producao(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("LANGCHAIN_SEIF_AMBIENTE", "producao")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_em_producao_rotulo_bloqueia_preflight_e_carga(langfuse, sessao, projeto_isolado, producao):
    from langchain_seif.skills.selecao import RotuloEmProducao

    c = configurar_projeto(sessao, projeto_isolado, SELECAO_ROTULO)
    resultado = preflight(c.agente.id, sessao=sessao)
    achado = next(a for a in resultado["achados"] if a["codigo"] == "SKILL_POR_ROTULO_EM_PRODUCAO")
    assert achado["status"] == "BLOCKED" and resultado["status"] == "BLOCKED"
    with pytest.raises(RotuloEmProducao):
        construir_agente(c.agente.id, "o", sessao=sessao, exigir_preflight=False,
                         model_factory=lambda _a: FakeChat(messages=iter([fim()])))


def test_em_producao_fixo_passa(langfuse, sessao, projeto_isolado, producao):
    digest = LangfuseSkills({"revisao": rotulo()}).manifesto("revisao").digest
    c = configurar_projeto(
        sessao, projeto_isolado,
        f"versao: 1\nlangfuse:\n  revisao: {{modo: fixo, versao: '1', sha256: '{digest}'}}\n",
    )
    codigos = {a["codigo"] for a in preflight(c.agente.id, sessao=sessao)["achados"]}
    assert not codigos & {"SKILL_POR_ROTULO", "SKILL_POR_ROTULO_EM_PRODUCAO", "SKILL_INVALIDA"}
    agente = construir_agente(c.agente.id, "o", sessao=sessao,
                              model_factory=lambda _a: FakeChat(messages=iter([fim()])))
    assert agente.skills[0]["modo"] == "fixo" and agente.skills[0]["versao"] == 1


def test_cli_skills_fixar(projeto_isolado):
    from typer.testing import CliRunner

    from langchain_seif.cli import app

    pasta = projeto_isolado / "skills" / "local"
    pasta.mkdir(parents=True)
    (pasta / "SKILL.md").write_text(skill_md("local", "Local", "CORPO"), encoding="utf-8")
    antes = (pasta / "SKILL.md").read_bytes()
    resultado = CliRunner().invoke(app, ["skills", "fixar"])
    assert resultado.exit_code == 0, resultado.output
    ref = json.loads(resultado.output)["skills"][0]
    assert ref["id"] == "local" and ref["selecao"]["modo"] == "fixo"
    assert ref["pin"]["valor"] == ref["selecao"]["sha256"]
    assert (pasta / "SKILL.md").read_bytes() == antes
