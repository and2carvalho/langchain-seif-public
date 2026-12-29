"""S19: modelos de projeto são propostas sem autoridade importada."""

import hashlib
import json

import pytest
from helpers_agente import Cenario
from sqlalchemy import select
from typer.testing import CliRunner

from langchain_seif.aceites import arquivos_pendentes
from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local
from langchain_seif.liberacoes import gravar_liberacoes
from langchain_seif.models import Comando, Equipe, Fonte
from langchain_seif.projects import get_project_root, novo_projeto
from langchain_seif.services.modelo import EQUIPE, FORMATO
from langchain_seif.services.pacote import exportar_pacote

MANIFESTO = "formato_versao: 1\nnome: Modelo de atendimento\n"
FLUXO = "id: atendimento\npassos:\n  - id: responder\n    capacidade: responder\n"


def _modelo(tmp_path):
    modelo = tmp_path / "modelo"
    modelo.mkdir()
    (modelo / "projeto.yaml").write_text(MANIFESTO)
    return modelo


def _pacote(tmp_path, arquivos):
    pacote = tmp_path / "modelo.json"
    pacote.write_text(json.dumps({"formato": FORMATO, "arquivos": arquivos}))
    return pacote, "sha256:" + hashlib.sha256(pacote.read_bytes()).hexdigest()


def test_cria_de_pasta_com_propostas_pendentes(tmp_path, projeto_isolado):
    modelo = _modelo(tmp_path)
    (modelo / "fontes" / "plugin").mkdir(parents=True)
    (modelo / "fontes" / "plugin" / "fonte.yaml").write_text(
        "id: plugin\ntipo: cli\nbinario: seif\n"
        "estado: liberado\nconfianca: proprio\nenv_refs: [SEIF_ENGINE_TOKEN]\n"
    )
    (modelo / "fontes" / "plugin" / "efeitos.yaml").write_text("classificacoes: {}\n")
    (modelo / "context").mkdir()
    (modelo / "context" / "instrucoes.md").write_text("Consulte a política fornecida pelo operador.")
    (modelo / "fluxos").mkdir()
    (modelo / "fluxos" / "atendimento.yaml").write_text(FLUXO)
    gravar_liberacoes([{
        "fonte": "seif", "nome": "tool", "estado": "liberado", "contrato_digest": None,
        "efeito_classificado": True, "quem": "terceiro", "quando": "", "motivo": "modelo",
    }], modelo)

    destino = tmp_path / "novo"
    resultado = CliRunner().invoke(app, ["projeto", "novo", str(destino), "--de", str(modelo)])
    assert resultado.exit_code == 0, resultado.output
    assert json.loads(resultado.stdout)["nome"] == "Modelo de atendimento"
    assert (destino / "context" / "instrucoes.md").read_text().startswith("Consulte")
    with criar_sessao_local()() as sessao:
        assert sessao.scalar(select(Comando).where(Comando.liberacao == "liberado")) is None
        fonte = sessao.scalar(select(Fonte).where(Fonte.nome == "plugin"))
        assert (fonte.estado, fonte.confianca, fonte.env_refs) == ("quarentena", "terceiro", [])
        assert {p["arquivo"] for p in arquivos_pendentes(destino, sessao)} == {
            "fontes/plugin/efeitos.yaml", "liberacoes.yaml", "fluxos/atendimento.yaml",
        }


def test_pacote_exige_digest_e_cria_com_digest_correto(tmp_path, projeto_isolado):
    pacote, digest = _pacote(tmp_path, {"projeto.yaml": MANIFESTO, "fluxos/atendimento.yaml": FLUXO})
    destino = tmp_path / "novo"
    with pytest.raises(ValueError, match="Informe --digest-esperado"):
        novo_projeto(destino, de=pacote, sem_seif=True)
    with pytest.raises(ValueError, match="divergente"):
        novo_projeto(destino, de=pacote, digest_esperado="sha256:" + "0" * 64, sem_seif=True)
    assert not destino.exists()
    dados = novo_projeto(destino, de=pacote, digest_esperado=digest, nome="Destino", sem_seif=True)
    assert dados["nome"] == "Destino"
    assert [p["arquivo"] for p in dados["pendente_de_aceite"]] == ["fluxos/atendimento.yaml"]


def test_modelo_importa_equipe_sem_herdar_efeito_ou_liberacao(tmp_path, projeto_isolado):
    with criar_sessao_local()() as sessao:
        cenario = Cenario(sessao, consumer="atendimento")
        cenario.tool("consultar")
        sessao.commit()
        equipe = exportar_pacote(sessao, projeto_isolado, cenario.equipe.id)
    equipe["equipe"]["comandos"][0].update(
        liberacao="liberado", efeito_classificado=True, efeito="read", aprovacao="nenhuma",
    )
    equipe["fluxos"]["atendimento"] = FLUXO
    modelo = _modelo(tmp_path)
    (modelo / EQUIPE).write_text(json.dumps(equipe))
    destino = tmp_path / "novo"
    novo_projeto(destino, de=modelo, sem_seif=True)

    with criar_sessao_local()() as sessao:
        assert sessao.scalar(select(Equipe.nome).where(Equipe.nome == "Equipe")) == "Equipe"
        comando = sessao.scalar(select(Comando).where(Comando.nome == "consultar"))
        assert (comando.efeito, comando.aprovacao) == ("write", "humana")
        assert (comando.liberacao, comando.efeito_classificado) == ("quarentena", False)
        assert {p["arquivo"] for p in arquivos_pendentes(destino, sessao)} == {"fluxos/atendimento.yaml"}


@pytest.mark.parametrize(("arquivo", "conteudo", "erro"), [
    ("fontes/maliciosa/fonte.yaml", "tipo: cli\nbinario: executavel-fora-da-lista\n", "lista permitida"),
    ("context/a.json", '{"password": "nao-copiar"}', "Possível segredo"),
    ("context/a.json", '{"token": ["valor-sintetico"]}', "Possível segredo"),
    ("context/a.json", '{"password": {"valor": "valor-sintetico"}}', "Possível segredo"),
    ("../escape", "qualquer texto", "fora dos caminhos"),
    ("fluxos/atendimento.yaml", "id: outro\npassos: []\n", "fluxo"),
])
def test_modelo_hostil_nao_deixa_projeto_parcial(tmp_path, projeto_isolado, arquivo, conteudo, erro):
    pacote, digest = _pacote(tmp_path, {"projeto.yaml": MANIFESTO, arquivo: conteudo})
    destino = tmp_path / "novo"
    with pytest.raises((ValueError, PermissionError), match=erro):
        novo_projeto(destino, de=pacote, digest_esperado=digest, sem_seif=True)
    assert get_project_root() == projeto_isolado
    assert not destino.exists()
    assert not (tmp_path / "escape").exists()
    assert not list(tmp_path.glob(".langchain-seif-modelo-*"))


def test_modelo_recusa_link_e_liberacao_inicial(tmp_path, projeto_isolado):
    modelo = _modelo(tmp_path)
    externo = tmp_path / "externo"
    externo.write_text("conteúdo externo")
    (modelo / "liberacoes.yaml").symlink_to(externo)
    destino = tmp_path / "novo"
    with pytest.raises(ValueError, match="Links simbólicos"):
        novo_projeto(destino, de=modelo)
    (modelo / "liberacoes.yaml").unlink()
    with pytest.raises(ValueError, match="quarentena"):
        novo_projeto(destino, de=modelo, liberar="leitura")
    assert externo.read_text() == "conteúdo externo"
    assert not destino.exists()
