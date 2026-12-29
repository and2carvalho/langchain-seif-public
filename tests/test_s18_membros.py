"""Aceite da composição e isolamento do token de operador do projeto."""

from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from sqlalchemy import select

from langchain_seif.aceites import arquivos_pendentes, registrar_aceite, registrar_aceites_iniciais
from langchain_seif.config import get_settings
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.descritor import descrever_projeto
from langchain_seif.mcp_server import tokens_http
from langchain_seif.membros import ARQUIVO_MEMBROS, MembroProjeto, ler_membros
from langchain_seif.models import Comando
from langchain_seif.projects import set_active_project
from langchain_seif.release import RuntimeRelease, calcular_digest
from langchain_seif.release_build import ReleaseRecusado, construir_release
from langchain_seif.runtime import ReleaseAdulterado, ReleaseRecusadoNaCarga, carregar
from langchain_seif.security import verificar_token_operador
from langchain_seif.services.catalogo import NaoAutorizado
from langchain_seif.token_operador import ARQUIVO_TOKEN_OPERADOR

DIGEST = "sha256:" + "1" * 64
MEMBRO = {"caminho": "../vizinho/releases/exemplo", "digest_esperado": DIGEST, "papel": "consulta"}


def test_membros_exige_aceite_local_do_conteudo_e_da_remocao(projeto_isolado: Path):
    arquivo = projeto_isolado / ARQUIVO_MEMBROS
    with criar_sessao_local()() as sessao:
        assert ler_membros(projeto_isolado, sessao) == []
        arquivo.write_text(yaml.safe_dump({"membros": [MEMBRO]}))
        assert ARQUIVO_MEMBROS not in registrar_aceites_iniciais(projeto_isolado, sessao=sessao)
        assert [item["arquivo"] for item in arquivos_pendentes(projeto_isolado, sessao)] == [ARQUIVO_MEMBROS]
        with pytest.raises(ValueError, match="pendente de aceite"):
            ler_membros(projeto_isolado, sessao)
        registrar_aceite(projeto_isolado, [ARQUIVO_MEMBROS], quem="op", motivo="revisado", sessao=sessao)
        assert ler_membros(projeto_isolado, sessao) == [MembroProjeto.model_validate(MEMBRO)]
        arquivo.write_text(yaml.safe_dump([{**MEMBRO, "papel": "outro"}]))
        with pytest.raises(ValueError, match="pendente de aceite"):
            ler_membros(projeto_isolado, sessao)
        arquivo.unlink()
        with pytest.raises(ValueError, match="remoção pendente"):
            ler_membros(projeto_isolado, sessao)
        registrar_aceite(projeto_isolado, [ARQUIVO_MEMBROS], quem="op", motivo="removido", sessao=sessao)
        assert ler_membros(projeto_isolado, sessao) == []


@pytest.mark.parametrize("alteracao", [
    {"caminho": "/absoluto"}, {"caminho": "pasta/../escape"}, {"digest_esperado": "sem-ancora"},
    {"papel": " "}, {"tools": ["indevida"]},
])
def test_membro_so_aceita_ancora_relativa_e_papel(alteracao):
    with pytest.raises(ValueError):
        MembroProjeto.model_validate({**MEMBRO, **alteracao})


def test_tokens_locais_sao_exclusivos_de_cada_projeto(projeto_isolado, tmp_path, monkeypatch):
    monkeypatch.setenv("OPERATOR_TOKEN", "legado")
    monkeypatch.setenv("CONSUMER_TOKEN", "consumidor")
    get_settings.cache_clear()
    verificar_token_operador("legado")
    outro = tmp_path / "outro"
    (outro / ".langchain-seif").mkdir(parents=True)
    try:
        for raiz, valido, token_alheio in ((projeto_isolado, "primeiro", "segundo"), (outro, "segundo", "primeiro")):
            token = raiz / ".langchain-seif" / ARQUIVO_TOKEN_OPERADOR
            token.write_text(valido + "\n")
            token.chmod(0o600)
            set_active_project(raiz)
            verificar_token_operador(valido)
            assert tokens_http() == (valido, "consumidor")
            for invalido in (token_alheio, "legado"):
                with pytest.raises(NaoAutorizado):
                    verificar_token_operador(invalido)
            token.write_text("")
            with pytest.raises(HTTPException) as erro:
                verificar_token_operador("legado")
            assert erro.value.status_code == 503
            token.write_text(valido + "\n")
            token.chmod(0o600)
        token.unlink()
        token.symlink_to(projeto_isolado / ".langchain-seif" / ARQUIVO_TOKEN_OPERADOR)
        with pytest.raises(HTTPException) as erro:
            verificar_token_operador("primeiro")
        assert erro.value.status_code == 503
    finally:
        set_active_project(projeto_isolado)


def test_release_composto_carrega_membro_sem_herdar_tools(projeto_isolado, tmp_path):
    raiz_membro = tmp_path / "membro"
    raiz_composta = tmp_path / "composto"
    runtime = RuntimeRelease(**RUNTIME_FIXO)
    try:
        equipe_membro = montar_projeto_exemplo(raiz_membro)
        with criar_sessao_local()() as sessao:
            pasta_membro, membro = construir_release(sessao, raiz_membro, equipe_membro, runtime=runtime)
        equipe_composta = montar_projeto_exemplo(raiz_composta)
        with criar_sessao_local()() as sessao:
            consulta = sessao.scalar(select(Comando).where(Comando.nome_tool == "consultar_pedido"))
            consulta.nome = consulta.nome_tool = "consulta_composta"
            sessao.commit()

            declaracao = {**MEMBRO, "caminho": f"../membro/releases/{pasta_membro.name}",
                          "digest_esperado": membro.digest}
            sem_membro = calcular_digest(raiz_composta)
            (raiz_composta / ARQUIVO_MEMBROS).write_text(yaml.safe_dump([declaracao]))
            assert calcular_digest(raiz_composta) != sem_membro
            with pytest.raises(ReleaseRecusado, match="pendente de aceite"):
                construir_release(sessao, raiz_composta, equipe_composta, runtime=runtime)
            registrar_aceite(raiz_composta, [ARQUIVO_MEMBROS], quem="op", motivo="revisado", sessao=sessao)
            descritor = descrever_projeto(sessao, raiz_composta, {"nome": "composto"}, com_preflight=False)
            assert descritor["tipo"] == "composto"
            assert [{k: v for k, v in m.items() if k != "id"} for m in descritor["membros"]] == [declaracao]
            assert descritor["membros"][0]["id"].startswith("lcs:composto/member/")
            pasta_composta, composto = construir_release(
                sessao, raiz_composta, equipe_composta, destino=tmp_path / "exportacao", runtime=runtime,
            )
        assert composto.membros[0].digest_esperado == membro.digest
        assert {item.caminho for item in composto.artefatos} == {item.caminho for item in membro.artefatos}
        carregado = carregar(pasta_composta, digest_esperado=composto.digest, conferir_versoes=False)
        try:
            assert {t.name for t in carregado.toolkit(funcoes={"consulta_composta": lambda: None, "registrar_nota": lambda: None})} == {"consulta_composta", "registrar_nota"}
            interno = carregado.membros[composto.membros[0].caminho]
            assert {t.name for t in interno.toolkit(funcoes={"consultar_pedido": lambda: None, "registrar_nota": lambda: None})} == {"consultar_pedido", "registrar_nota"}
        finally:
            carregado.fechar()

        from test_s9a import regravar

        regravar(pasta_membro, lambda dados: dados.update(projeto="outro-projeto"))
        with pytest.raises(ReleaseAdulterado, match="difere do digest esperado"):
            carregar(pasta_composta, digest_esperado=composto.digest, conferir_versoes=False)

        regravar(pasta_composta, lambda dados: dados.update(membros=[{**declaracao, "caminho": pasta_composta.name}]))
        with pytest.raises(ReleaseRecusadoNaCarga, match="ciclo"):
            carregar(pasta_composta, confiar_no_digest_proprio=True, conferir_versoes=False)
    finally:
        fechar_engines_projeto(str(raiz_membro))
        fechar_engines_projeto(str(raiz_composta))
        set_active_project(projeto_isolado)


def test_aceite_e_build_recusam_sessao_de_outro_projeto(projeto_isolado, tmp_path):
    from langchain_seif.projects import novo_projeto

    outro = tmp_path / "outro"
    with criar_sessao_local()() as sessao_a:
        novo_projeto(outro, nome="outro", sem_seif=True)
        try:
            (outro / ARQUIVO_MEMBROS).write_text(yaml.safe_dump([MEMBRO]))
            with pytest.raises(ValueError, match="outro projeto"):
                registrar_aceite(outro, [ARQUIVO_MEMBROS], quem="op", motivo="teste", sessao=sessao_a)
            with pytest.raises(ValueError, match="outro projeto"):
                ler_membros(outro, sessao_a)
            with pytest.raises(ValueError, match="outro projeto"):
                construir_release(sessao_a, outro, 1)
        finally:
            fechar_engines_projeto(str(outro))
            set_active_project(projeto_isolado)


def test_token_nao_ascii_e_recusado_sem_erro_interno(monkeypatch):
    from langchain_seif.config import get_settings
    from langchain_seif.security import verificar_token_consumidor

    monkeypatch.setenv("OPERATOR_TOKEN", "operador")
    monkeypatch.setenv("CONSUMER_TOKEN", "consumidor")
    get_settings.cache_clear()
    try:
        with pytest.raises(NaoAutorizado):
            verificar_token_operador("inválido")
        with pytest.raises(NaoAutorizado):
            verificar_token_consumidor("inválido")
    finally:
        get_settings.cache_clear()


def test_rota_com_prefixo_de_chat_nao_ignora_autorizacao(monkeypatch):
    from starlette.requests import Request

    from langchain_seif.config import get_settings
    from langchain_seif.security import protecao_servidor_exposto

    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "true")
    monkeypatch.setenv("OPERATOR_TOKEN", "operador")
    get_settings.cache_clear()
    try:
        req = Request({"type": "http", "method": "GET", "path": "/api/chats-admin", "headers": []})
        with pytest.raises(NaoAutorizado):
            protecao_servidor_exposto(req, None)
    finally:
        get_settings.cache_clear()


def test_membros_simbolico_e_recusado(projeto_isolado, tmp_path):
    externo = tmp_path / "externo.yaml"
    externo.write_text(yaml.safe_dump([MEMBRO]))
    (projeto_isolado / ARQUIVO_MEMBROS).symlink_to(externo)
    with criar_sessao_local()() as sessao, pytest.raises(ValueError):
        ler_membros(projeto_isolado, sessao)


def test_banco_de_aceites_por_link_nao_cruza_projetos(projeto_isolado, tmp_path):
    from langchain_seif.projects import novo_projeto

    outro = tmp_path / "outro"
    novo_projeto(outro, nome="outro", sem_seif=True)
    try:
        fechar_engines_projeto(str(outro))
        banco = outro / ".langchain-seif" / "projeto.sqlite"
        banco.unlink()
        banco.symlink_to(projeto_isolado / ".langchain-seif" / "projeto.sqlite")
        with criar_sessao_local()() as sessao, pytest.raises(ValueError, match="link simbólico"):
            arquivos_pendentes(outro, sessao)
    finally:
        fechar_engines_projeto(str(outro))
        set_active_project(projeto_isolado)


def test_build_recusa_raiz_diferente_do_projeto_ativo(projeto_isolado, tmp_path):
    from langchain_seif.projects import novo_projeto

    outro = tmp_path / "outro"
    novo_projeto(outro, nome="outro", sem_seif=True)
    try:
        with criar_sessao_local()() as sessao_outro:
            set_active_project(projeto_isolado)
            with pytest.raises(ReleaseRecusado, match="projeto aberto"):
                construir_release(sessao_outro, outro, 1)
    finally:
        fechar_engines_projeto(str(outro))
        set_active_project(projeto_isolado)
