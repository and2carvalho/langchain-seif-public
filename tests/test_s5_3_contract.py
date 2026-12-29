"""Contrato de execução, deduplicação e retry S5.3."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from langchain_seif.database import Base, criar_engine
from langchain_seif.models import Categoria, ChamadaTool, Comando
from langchain_seif.schemas import ComandoCreate
from langchain_seif.tools.cli_provider import CliToolProvider
from langchain_seif.tools.execution import executar_com_registro


def _comando_persistido(tmp_path, **campos):
    engine = criar_engine(f"sqlite:///{tmp_path / 'exec.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory() as sessao:
        categoria = Categoria(nome="S5.3", super_grupo="cli")
        sessao.add(categoria)
        sessao.flush()
        comando = Comando(
            nome="tool",
            nome_tool="tool",
            executor="cli",
            cli_verbo="tool",
            liberacao="liberado",
            efeito_classificado=True,
            categoria_id=categoria.id,
            **campos,
        )
        sessao.add(comando)
        sessao.commit()
        sessao.refresh(comando)
        yield sessao, comando, factory, engine


def test_write_timeout_fica_desconhecido_e_call_id_nao_repete(tmp_path):
    for sessao, comando, factory, engine in _comando_persistido(
        tmp_path, efeito="write", idempotencia="registro", retry_max=0
    ):
        chamadas = 0

        def timeout():
            nonlocal chamadas
            chamadas += 1
            raise TimeoutError("timeout fake")

        primeira = json.loads(
            executar_com_registro(comando, {"segredo": "nao-gravar"}, timeout, call_id="write-1")
        )
        segunda = json.loads(
            executar_com_registro(comando, {"segredo": "nao-gravar"}, timeout, call_id="write-1")
        )
        registro = sessao.scalar(select(ChamadaTool).where(ChamadaTool.call_id == "write-1"))
        assert primeira["estado"] == segunda["estado"] == "desconhecido"
        assert chamadas == 1
        assert "nao-gravar" not in str(registro.__dict__)
        assert registro.digest_args.startswith("sha256:")
        engine.dispose()


def test_mesmo_call_id_despacha_uma_vez_e_nao_guarda_args(tmp_path):
    for sessao, comando, factory, engine in _comando_persistido(
        tmp_path, idempotencia="registro"
    ):
        chamadas = 0

        def despacho():
            nonlocal chamadas
            chamadas += 1
            return "ok"

        um = executar_com_registro(comando, {"valor": "privado"}, despacho, call_id="r-1")
        dois = executar_com_registro(comando, {"valor": "privado"}, despacho, call_id="r-1")
        row = sessao.scalar(select(ChamadaTool).where(ChamadaTool.call_id == "r-1"))
        assert chamadas == 1
        assert json.loads(um)["call_id"] == json.loads(dois)["call_id"] == "r-1"
        assert "privado" not in str(row.__dict__)
        engine.dispose()


def test_retry_read_reexecuta_ate_sucesso(tmp_path):
    for _sessao, comando, _factory, engine in _comando_persistido(
        tmp_path, efeito="read", retry_max=2, idempotencia="nenhuma"
    ):
        chamadas = 0

        def instavel():
            nonlocal chamadas
            chamadas += 1
            if chamadas < 3:
                raise RuntimeError("temporário")
            return "feito"

        resultado = json.loads(executar_com_registro(comando, {}, instavel, call_id="retry"))
        assert chamadas == 3
        assert resultado["estado"] == "ok"
        engine.dispose()


def test_cli_binario_falso_falha_duas_vezes_e_retry_sucesso(fake_seif, tmp_path):
    cat_engine = criar_engine(f"sqlite:///{tmp_path / 'fake-cli.db'}")
    Base.metadata.create_all(cat_engine)
    factory = sessionmaker(bind=cat_engine)
    with factory() as sessao:
        categoria = Categoria(nome="retry cli", super_grupo="cli")
        sessao.add(categoria)
        sessao.flush()
        comando = Comando(
            nome="retry fake",
            nome_tool="retry_fake",
            executor="cli",
            cli_verbo="status",
            flags="",
            efeito="read",
            retry_max=2,
            idempotencia="nenhuma",
            liberacao="liberado",
            efeito_classificado=True,
            categoria_id=categoria.id,
        )
        sessao.add(comando)
        sessao.commit()
        saida = CliToolProvider().build_tool(comando).invoke(
            {"input": "fake-fail-twice"}
        )
        envelope = json.loads(saida)
        assert envelope["estado"] == "ok"
        assert json.loads(envelope["resultado"])["ok"] is True
    cat_engine.dispose()


@pytest.mark.parametrize(
    "payload",
    [
        {"efeito": "read", "max_chamadas": 3, "max_chamadas_thread": 2},
        {"efeito": "write", "retry_max": 1},
    ],
)
def test_schema_recusa_contratos_invalidos(payload):
    base = {
        "nome": "tool",
        "executor": "cli",
        "efeito": "read",
        "categoria_id": 1,
    }
    base.update(payload)
    with pytest.raises(ValidationError):
        ComandoCreate.model_validate(base)


def test_defaults_do_contrato_seguem_efeito():
    base = {"nome": "tool", "executor": "cli", "categoria_id": 1}
    leitura = ComandoCreate.model_validate(base)
    escrita = ComandoCreate.model_validate({**base, "efeito": "write"})
    assert leitura.max_chamadas == 3
    assert leitura.idempotencia == "nenhuma"
    assert escrita.max_chamadas == 1
    assert escrita.idempotencia == "registro"
