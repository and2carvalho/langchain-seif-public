"""Vetores de conformidade do contrato de leitura do release (S17)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from langchain_seif.canonico import canonico, digest_json, digest_pasta, digest_yaml, ler_json
from langchain_seif.release import calcular_digest_release
from langchain_seif.schemas import AgenteCreate, ObjetivoCreate


def test_ordem_utf16_e_escape_do_rfc_8785():
    chaves = ["€", "\r", "דּ", "1", "😀", "\x80", "ö"]
    assert list(ler_json(canonico(dict.fromkeys(chaves)).decode())) == ["\r", "1", "\x80", "ö", "€", "😀", "דּ"]
    assert canonico("\u2028<>&á") == '"\u2028<>&á"'.encode()
    assert canonico("\b\t\n\f\r\x0f") == br'"\b\t\n\f\r\u000f"'


@pytest.mark.parametrize("texto", ['{"a":1,"a":1}', "1.0", "Infinity", "NaN", "-9007199254740992",
                                   "9007199254740992", r'"\ud800"'])
def test_recusa_fora_do_perfil(texto):
    with pytest.raises(ValueError):
        ler_json(texto)


@pytest.mark.parametrize("pasta", ["lcs-digest", "release-exemplo"])
def test_vetores_publicados(pasta):
    dados = ler_json((Path(__file__).parent / "fixtures" / pasta / "release.json").read_text())
    assert calcular_digest_release(dados) == dados["digest"]


def test_symlink_de_pasta_ou_arquivo_e_recusado(tmp_path):
    pasta = tmp_path / "pasta"
    pasta.mkdir()
    (pasta / "item").write_text("x")
    for destino in (pasta, pasta / "item", tmp_path / "inexistente"):
        link = tmp_path / "link"
        link.symlink_to(destino)
        with pytest.raises(ValueError, match="Symlink"):
            digest_pasta(tmp_path)
        link.unlink()


@pytest.mark.parametrize("nome", ["A", "-item", "a_b", "á", "a" * 65])
def test_id_do_motor_recusado_ao_criar(nome):
    with pytest.raises(ValueError):
        AgenteCreate(equipe_id=1, nome="nome", modelo="teste", consumer_id=nome)
    with pytest.raises(ValueError):
        ObjetivoCreate(nome=nome)


def test_preflight_de_ids_legados(tmp_path):
    from sqlalchemy.orm import Session

    from langchain_seif.database import Base, criar_engine
    from langchain_seif.models import AgenteClasse, Equipe, Objetivo
    from langchain_seif.services.preflight import preflight

    engine = criar_engine(f"sqlite:///{tmp_path / 'base.sqlite'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as sessao:
            equipe = Equipe(nome="equipe")
            agente = AgenteClasse(equipe=equipe, nome="agente", modelo="modelo", consumer_id="Antigo")
            sessao.add(Objetivo(agente=agente, nome="nome_antigo"))
            sessao.commit()
            resultado = preflight(agente.id, sessao=sessao)
            assert resultado["status"] == "READY_WITH_UNKNOWNS"
            assert sum(item["codigo"] == "ID_FORA_DO_FORMATO_DO_MOTOR" for item in resultado["achados"]) == 2
    finally:
        engine.dispose()


# --- S17.1: testes extras do contrato ---------------------------------------------------------

RAIZ_REPO = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node indisponível")
def test_vetor_com_u2028_e_html_bate_entre_python_e_node(tmp_path):
    manifesto = {"texto": "a\u2028b<>&\u2029á😀", "n": 2**53 - 1, "lista": ["<", ">", "&"], "chave<>&": None}
    arquivo = tmp_path / "release.json"
    arquivo.write_text(json.dumps({**manifesto, "digest": digest_json(manifesto)}, ensure_ascii=False),
                       encoding="utf-8")
    saida = subprocess.run(["node", str(RAIZ_REPO / "scripts" / "conferir_digest_release.mjs"), str(arquivo)],
                           capture_output=True, text=True, check=False)
    assert saida.returncode == 0, saida.stderr
    assert digest_json(manifesto) in saida.stdout


def test_chave_duplicada_no_yaml_e_recusada_com_o_arquivo():
    with pytest.raises(ValueError, match=r"fluxos/a\.yaml.*duplicada"):
        digest_yaml(b"a: 1\na: 2\n", "fluxos/a.yaml")


@pytest.mark.parametrize("conteudo", [b"a: 1.5\n", b"a: 2026-12-05\n", b"a: 2026-12-05 10:00:00\n", b"a: .inf\n"])
def test_yaml_com_float_ou_data_e_recusado_citando_o_arquivo(conteudo):
    with pytest.raises(ValueError, match=r"fluxos/b\.yaml"):
        digest_yaml(conteudo, "fluxos/b.yaml")


@pytest.mark.parametrize("valor", [2**53, -(2**53), 2**64])
def test_inteiro_acima_de_2_53_menos_1_e_recusado(valor):
    with pytest.raises(ValueError):
        canonico({"n": valor})
    with pytest.raises(ValueError):
        digest_yaml(f"n: {valor}\n".encode(), "x.yaml")
    assert canonico({"n": 2**53 - 1}) == b'{"n":9007199254740991}'
