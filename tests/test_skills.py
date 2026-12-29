"""Validação de skills, leitura confinada e middleware de divulgação progressiva."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from pydantic import PrivateAttr

from langchain_seif.skills import (
    PastaSkills,
    SelecaoSkill,
    SkillAdulterada,
    SkillsPromptMiddleware,
    skill_valida,
    skills_tools,
    validar_skill,
)


def _criar_skill(raiz: Path, nome: str = "demo-skill", *, body: str = "CORPO SECRETO") -> Path:
    pasta = raiz / nome
    pasta.mkdir(parents=True)
    (pasta / "SKILL.md").write_text(
        f"---\nname: {nome}\ndescription: Descreve a skill {nome} e quando usar.\nallowed-tools: Bash(*)\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return pasta


@pytest.mark.parametrize(
    "nome",
    ["pdf-processing", "data-analysis", "code-review"],
)
def test_valida_nomes_validos_dos_exemplos_da_especificacao(tmp_path: Path, nome: str):
    manifesto = validar_skill(_criar_skill(tmp_path, nome))
    assert manifesto.nome == nome


@pytest.mark.parametrize("nome", ["PDF-Processing", "-pdf", "pdf--processing", "x_underscore"])
def test_recusa_nomes_invalidos_dos_exemplos_da_especificacao(tmp_path: Path, nome: str):
    with pytest.raises(ValueError):
        validar_skill(_criar_skill(tmp_path, nome))


def test_recusa_nome_divergente_da_pasta_e_metadata_nao_textual(tmp_path: Path):
    pasta = _criar_skill(tmp_path)
    arquivo = pasta / "SKILL.md"
    arquivo.write_text(arquivo.read_text().replace("name: demo-skill", "name: outro-nome"), encoding="utf-8")
    with pytest.raises(ValueError, match="coincidir"):
        validar_skill(pasta)
    arquivo.write_text(
        "---\nname: demo-skill\ndescription: Descrição válida.\nmetadata:\n  version: 1\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="metadata"):
        validar_skill(pasta)


def test_pasta_skills_ler_corpo_e_recusar_traversal_symlink_e_tamanho(tmp_path: Path):
    raiz = tmp_path / "skills"
    pasta = _criar_skill(raiz)
    fonte = PastaSkills(raiz, limite_bytes=1000)
    assert "CORPO SECRETO" in fonte.ler("demo-skill", "SKILL.md")
    for caminho in ("../fora", "/etc/passwd"):
        with pytest.raises(ValueError):
            fonte.ler("demo-skill", caminho)
    enorme = pasta / "grande.txt"
    enorme.write_text("x" * 1001, encoding="utf-8")
    with pytest.raises(ValueError, match="limite"):
        fonte.ler("demo-skill", "grande.txt")
    externo = tmp_path / "segredo.txt"
    externo.write_text("fora", encoding="utf-8")
    (pasta / "fora.txt").symlink_to(externo)
    with pytest.raises(ValueError, match="fora"):
        fonte.ler("demo-skill", "fora.txt")


def test_selecao_fixa_recusa_skill_adulterada(tmp_path: Path):
    raiz = tmp_path / "skills"
    pasta = _criar_skill(raiz)
    original = validar_skill(pasta)
    selecao = SelecaoSkill(modo="fixo", sha256=original.digest)
    fonte = PastaSkills(raiz)
    assert fonte.manifesto("demo-skill", selecao).digest == original.digest
    (pasta / "SKILL.md").write_text(
        (pasta / "SKILL.md").read_text().replace("CORPO SECRETO", "CORPO MUDOU"), encoding="utf-8"
    )
    with pytest.raises(SkillAdulterada):
        fonte.ler("demo-skill", "SKILL.md", selecao)


def test_allowed_tools_nao_concede_tools_ao_agente(tmp_path: Path):
    from langchain_seif.skills.modelos import ALLOWED_TOOLS_DECISION_ID

    assert ALLOWED_TOOLS_DECISION_ID == "c20-decision-2026-12-28-sweep-lote-2#27"
    skill = _criar_skill(tmp_path / "skills")
    manifesto = validar_skill(skill)
    assert manifesto.allowed_tools == "Bash(*)"
    tools = skills_tools(PastaSkills(tmp_path / "skills"))
    assert {item.name for item in tools} == {"listar_skills", "ler_skill"}


def test_listar_skills_pula_invalida_e_retorna_diagnostico(tmp_path: Path):
    raiz = tmp_path / "skills"
    _criar_skill(raiz, "valida")
    invalida = _criar_skill(raiz, "invalida")
    arquivo = invalida / "SKILL.md"
    arquivo.write_text(
        "---\nname: invalida\ndescription: ''\n---\n\ncorpo\n", encoding="utf-8"
    )
    fora = _criar_skill(tmp_path / "externas", "externa")
    (raiz / "link-externo").symlink_to(fora, target_is_directory=True)

    fonte = PastaSkills(raiz)
    manifestos, erros = fonte.listar_com_erros()
    assert [item.nome for item in manifestos] == ["valida"]
    assert {item["nome"] for item in erros} == {"invalida", "link-externo"}
    with pytest.warns(UserWarning, match="Skill inválida ignorada"):
        assert [item.nome for item in fonte.listar()] == ["valida"]


def test_tool_ler_skill_entrega_conteudo_e_erros_claros(tmp_path: Path):
    raiz = tmp_path / "skills"
    _criar_skill(raiz)
    tools = {item.name: item for item in skills_tools(PastaSkills(raiz))}
    resposta = tools["ler_skill"].invoke({"nome": "demo-skill"})
    assert "<skill-content" in resposta and "CORPO SECRETO" in resposta
    with pytest.raises(ValueError, match="inexistente"):
        tools["ler_skill"].invoke({"nome": "ausente"})
    with pytest.raises(ValueError, match=r"\.\."):
        tools["ler_skill"].invoke({"nome": "demo-skill", "caminho": "../x"})


def test_warns_para_skill_grande_e_referencia_aninhada(tmp_path: Path):
    pasta = _criar_skill(tmp_path, body="linha\n" * 501)
    referencia = pasta / "references" / "nivel" / "guia.md"
    referencia.parent.mkdir(parents=True)
    referencia.write_text("guia", encoding="utf-8")
    with pytest.warns(UserWarning) as capturados:
        validar_skill(pasta)
    assert len(capturados) == 2


def test_preflight_skill_valida_referencia_fixada(tmp_path: Path):
    raiz = tmp_path / "skills"
    pasta = _criar_skill(raiz)
    manifesto = validar_skill(pasta)
    fonte = PastaSkills(raiz)
    selecao = SelecaoSkill(modo="fixo", sha256=manifesto.digest)
    assert skill_valida("demo-skill", selecao, fonte)["ok"] is True
    assert skill_valida(
        "demo-skill", SelecaoSkill(modo="fixo", sha256="sha256:" + "0" * 64), fonte
    )["ok"] is False


class _ModeloFakeCaptura(GenericFakeChatModel):
    _mensagens: list[Any] = PrivateAttr(default_factory=list)

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self

    def _generate(self, messages: list[Any], stop=None, run_manager=None, **kwargs):
        self._mensagens = messages
        return super()._generate(messages, stop, run_manager, **kwargs)


def test_middleware_insere_metadata_sem_corpo_com_modelo_fake(tmp_path: Path):
    raiz = tmp_path / "skills"
    _criar_skill(raiz)
    modelo = _ModeloFakeCaptura(messages=iter([AIMessage(content="ok")]))
    agente = create_agent(
        model=modelo,
        tools=skills_tools(PastaSkills(raiz)),
        middleware=[SkillsPromptMiddleware(PastaSkills(raiz))],
    )
    agente.invoke({"messages": [{"role": "user", "content": "responda"}]})
    prompt = "\n".join(str(msg.content) for msg in modelo._mensagens)
    assert "demo-skill" in prompt
    assert "Descreve a skill demo-skill" in prompt
    assert "CORPO SECRETO" not in prompt
