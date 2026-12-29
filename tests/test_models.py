"""Testes dos modelos SQLAlchemy da Fase 1a (banco de memória)."""

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from langchain_seif.database import Base, criar_engine
from langchain_seif.models import (
    Categoria,
    Comando,
    Equipe,
    GrupoPersonalizado,
    Relacao,
    TipoRelacao,
)


def _nova_engine_sessao():
    """Cria engine SQLite em memória com PRAGMA foreign_keys=ON por conexão,
    reusando a mesma funcao de producao (langchain_seif.database.criar_engine)."""
    engine = criar_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False)
    return engine, SessionLocal


def _comando(session, categoria, nome, **kwargs):
    dados = {"nome": nome, "categoria_id": categoria.id, "descricao": "d"}
    dados.update(kwargs)
    cmd = Comando(**dados)
    session.add(cmd)
    session.flush()
    return cmd


def _equipe(session, nome="Equipe A"):
    equipe = Equipe(nome=nome, descricao="desc")
    session.add(equipe)
    session.flush()
    return equipe


def test_nove_tabelas_fase_1a():
    _engine, _ = _nova_engine_sessao()
    fase_1a = {
        "categoria",
        "sub_grupo",
        "comando",
        "relacao",
        "fonte",
        "equipe",
        "equipe_comando",
        "grupo_personalizado",
        "grupo_comando",
    }
    fase_1b = {
        "artefato_ref",
        "build_ref",
        "agente_classe",
        "objetivo",
        "objetivo_comando",
        "capacidade",
        "agente_capacidade",
        "invariante",
        "equipe_invariante",
        "chamada_tool",
        "toolkit",
        "toolkit_fonte",
        "toolkit_invariante",
        "toolkit_capacidade",
        "equipe_toolkit",
        "aceite",
        "perfil_papel",
        "perfil_papel_toolkit",
        "perfil_papel_invariante",
        "ligacao_capacidade",
        "chat",
        "chat_agente",
        "chat_evento",
        "aprovacao",
    }
    tabelas = set(Base.metadata.tables.keys())
    assert fase_1a.issubset(tabelas)
    assert fase_1a | fase_1b == tabelas


def test_categoria_com_dois_comandos_ligados_a_equipe():
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        categoria = Categoria(nome="CLI", super_grupo="cli", cor="#000000")
        session.add(categoria)
        session.flush()
        c1 = _comando(session, categoria, "seif init [path]")
        c2 = _comando(session, categoria, "seif key generate")
        equipe = Equipe(nome="Equipe A", descricao="desc")
        session.add(equipe)
        session.flush()
        equipe.comandos = [c1, c2]
        session.commit()

        assert c1.id is not None
        assert c2.id is not None
        assert c1.categoria_id == categoria.id
        assert c2.categoria_id == categoria.id
        assert len(equipe.comandos) == 2
        assert {cmd.id for cmd in equipe.comandos} == {c1.id, c2.id}


def test_relacao_tipo_invalido_falha():
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        categoria = Categoria(nome="CLI", super_grupo="cli")
        session.add(categoria)
        session.flush()
        c1 = _comando(session, categoria, "cmd1")
        c2 = _comando(session, categoria, "cmd2")
        from langchain_seif.services.catalogo import ServicoError, criar_relacao

        with pytest.raises(ServicoError, match="desconhecido"):
            criar_relacao(
                session, origem_id=c1.id, destino_id=c2.id, tipo="invalido"
            )


def test_relacao_origem_igual_destino_falha():
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        categoria = Categoria(nome="CLI", super_grupo="cli")
        session.add(categoria)
        session.flush()
        c1 = _comando(session, categoria, "cmd1")
        relacao = Relacao(origem_id=c1.id, destino_id=c1.id, tipo=TipoRelacao.FLUXO)
        session.add(relacao)
        with pytest.raises(IntegrityError):
            session.flush()


def test_relacao_duplicada_falha():
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        categoria = Categoria(nome="CLI", super_grupo="cli")
        session.add(categoria)
        session.flush()
        c1 = _comando(session, categoria, "cmd1")
        c2 = _comando(session, categoria, "cmd2")
        session.add(Relacao(origem_id=c1.id, destino_id=c2.id, tipo=TipoRelacao.FLUXO))
        session.flush()
        session.add(Relacao(origem_id=c1.id, destino_id=c2.id, tipo=TipoRelacao.FLUXO))
        with pytest.raises(IntegrityError):
            session.flush()


def test_comando_categoria_inexistente_falha():
    """Prova que PRAGMA foreign_keys=ON está ativo em cada conexao."""
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        comando = Comando(nome="cmd", categoria_id=99999)
        session.add(comando)
        with pytest.raises(IntegrityError):
            session.flush()


def test_apagar_equipe_nao_apaga_comandos():
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        categoria = Categoria(nome="CLI", super_grupo="cli")
        session.add(categoria)
        session.flush()
        comando = _comando(session, categoria, "cmd")
        equipe = Equipe(nome="Equipe A", descricao="desc")
        session.add(equipe)
        session.flush()
        equipe.comandos = [comando]
        session.commit()

        session.delete(equipe)
        session.commit()

        assert session.get(Comando, comando.id) is not None


def test_comando_checks_rejeitam_valores_invalidos():
    """CHECKs de efeito, executor, max_chamadas e timeout_ms."""
    _, SessionLocal = _nova_engine_sessao()

    def tentativa(**dados):
        """Cria uma sessao nova, tenta inserir um comando e retorna se passou."""
        sessao = SessionLocal()
        try:
            categoria = Categoria(nome="CLI", super_grupo="cli")
            sessao.add(categoria)
            sessao.flush()
            cmd = Comando(
                nome="cmd-check",
                categoria_id=categoria.id,
                descricao="d",
                **dados,
            )
            sessao.add(cmd)
            sessao.flush()
            return True
        except IntegrityError:
            sessao.rollback()
            return False
        finally:
            sessao.close()

    # valores invalidos sao rejeitados
    assert not tentativa(efeito="apagar")
    assert not tentativa(executor="invalido")
    assert not tentativa(aprovacao="automatica")
    assert not tentativa(max_chamadas=0)
    assert not tentativa(max_chamadas=21)
    assert not tentativa(timeout_ms=99)
    assert not tentativa(timeout_ms=30001)
    assert not tentativa(efeito="write", retry_max=1)
    assert not tentativa(max_chamadas=3, max_chamadas_thread=2)
    assert not tentativa(idempotencia="invalida")

    # valores validos passam (cada um em sessao propria)
    assert tentativa(efeito="write")
    assert tentativa(executor="mcp")
    assert tentativa(aprovacao="humana")
    assert tentativa(aprovacao="nenhuma")
    assert tentativa(max_chamadas=1)
    assert tentativa(max_chamadas=20)
    assert tentativa(timeout_ms=100)
    assert tentativa(timeout_ms=30000)


def test_categoria_check_super_grupo_rejeita_invalido():
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        cat = Categoria(nome="X", super_grupo="invalido")
        session.add(cat)
        with pytest.raises(IntegrityError):
            session.flush()


def test_grupo_comandos_back_populates_atualiza_comando():
    """grupo.comandos.append(c) deve refletir em c.grupos (mesmo sem refresh)."""
    _, SessionLocal = _nova_engine_sessao()
    with SessionLocal() as session:
        categoria = Categoria(nome="CLI", super_grupo="cli")
        session.add(categoria)
        session.flush()
        comando = _comando(session, categoria, "cmd")
        equipe = _equipe(session)
        grupo = GrupoPersonalizado(nome="Grupo A", equipe_id=equipe.id)
        session.add(grupo)
        session.flush()

        grupo.comandos.append(comando)
        session.flush()

        assert comando in grupo.comandos
        assert grupo in comando.grupos
