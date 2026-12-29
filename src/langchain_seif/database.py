from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


def criar_engine(url: str):
    """Cria o engine SQLAlchemy.

    Para SQLite, ativa `check_same_thread=False` (FastAPI) e impõe
    `PRAGMA foreign_keys=ON` em cada conexão (sem isso, as FKs não valem).
    """
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        connect_args["connect_timeout"] = 2
    engine = create_engine(url, connect_args=connect_args)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        if url.startswith("sqlite"):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


class Base(DeclarativeBase):
    pass


_ENGINES: dict[str, object] = {}


def get_database_url() -> str:
    """URL do banco de catálogo do projeto ativo; sem fallback global."""
    from langchain_seif.config import get_settings

    configurada = get_settings().DATABASE_URL_OVERRIDE
    if configurada:
        return configurada
    from langchain_seif.projects import get_project_root

    project_root = get_project_root()
    if project_root is None:
        raise RuntimeError(
            "Nenhum projeto langchain-seif aberto. Use 'langchain-seif projeto abrir' ou "
            "defina LANGCHAIN_SEIF_PROJETO."
        )
    from langchain_seif.config import pasta_estado

    return f"sqlite:///{pasta_estado(project_root) / 'projeto.sqlite'}"


def get_engine():
    url = get_database_url()
    if url not in _ENGINES:
        _ENGINES[url] = criar_engine(url)
    return _ENGINES[url]


def criar_sessao_local():
    return sessionmaker(bind=get_engine(), autoflush=False)


ALEMBIC_DECISION_ID = "c20-decision-2026-12-28-sweep-lote-2#26"
_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _alembic_config(url: str | URL | None = None):
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR))
    if url:
        if isinstance(url, URL):
            url = url.render_as_string(hide_password=False)
        # ConfigParser interprets percent signs; database URLs encode password bytes as %XX.
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def aplicar_migracoes(engine) -> str:
    """Aplica migrations versionadas (Alembic) até ``head``.

    - Banco novo: ``upgrade head`` (cria o schema baseline e grava ``alembic_version``).
    - Banco pré-Alembic: o baseline cria apenas tabelas ausentes e preserva as existentes.
    - Banco já versionado: ``upgrade head`` incremental e idempotente.
    """
    from alembic import command

    cfg = _alembic_config(engine.url)
    with engine.begin() as conexao:
        cfg.attributes["connection"] = conexao
        command.upgrade(cfg, "head")
        return "upgraded"


def revisao_atual(engine) -> str | None:
    """Retorna a revisão Alembic gravada no banco, ou ``None`` se não versionado."""
    from sqlalchemy import inspect, text

    if "alembic_version" not in set(inspect(engine).get_table_names()):
        return None
    with engine.connect() as conexao:
        row = conexao.execute(text("SELECT version_num FROM alembic_version")).first()
        return str(row[0]) if row else None


def init_db() -> None:
    # Registra a tabela local de aceites antes de aplicar as migrations do projeto.
    from langchain_seif.models import AceiteArquivo  # noqa: F401

    engine = get_engine()
    aplicar_migracoes(engine)
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import inspect, text

    colunas = {coluna["name"] for coluna in inspect(engine).get_columns("comando")}
    if "obsoleto" not in colunas:
        with engine.begin() as conexao:
            conexao.execute(
                text("ALTER TABLE comando ADD COLUMN obsoleto BOOLEAN NOT NULL DEFAULT 0")
            )
    toolkit_colunas = {coluna["name"] for coluna in inspect(engine).get_columns("toolkit")}
    with engine.begin() as conexao:
        if "policy_padrao" not in toolkit_colunas:
            conexao.execute(text("ALTER TABLE toolkit ADD COLUMN policy_padrao JSON NOT NULL DEFAULT '{}'"))
        if "adaptadores_exigidos" not in toolkit_colunas:
            conexao.execute(text("ALTER TABLE toolkit ADD COLUMN adaptadores_exigidos JSON NOT NULL DEFAULT '[]'"))
    chamada_colunas = {coluna["name"] for coluna in inspect(engine).get_columns("chamada_tool")}
    if "codigo" not in chamada_colunas:
        with engine.begin() as conexao:
            conexao.execute(text("ALTER TABLE chamada_tool ADD COLUMN codigo VARCHAR(40)"))
    objetivo_colunas = {coluna["name"] for coluna in inspect(engine).get_columns("objetivo")}
    if "perfil_papel_id" not in objetivo_colunas:
        with engine.begin() as conexao:
            conexao.execute(text(
                "ALTER TABLE objetivo ADD COLUMN perfil_papel_id INTEGER REFERENCES perfil_papel(id)"
            ))
    checks_relacao = inspect(engine).get_check_constraints("relacao")
    if any(item.get("name") == "chk_relacao_tipo_valido" for item in checks_relacao):
        conexao = engine.raw_connection()
        try:
            cursor = conexao.cursor()
            cursor.execute("PRAGMA foreign_keys=OFF")
            cursor.execute("""
                CREATE TABLE relacao_sem_check (
                    id INTEGER NOT NULL PRIMARY KEY,
                    origem_id INTEGER NOT NULL REFERENCES comando(id),
                    destino_id INTEGER NOT NULL REFERENCES comando(id),
                    tipo VARCHAR(20) NOT NULL,
                    label VARCHAR(100),
                    CONSTRAINT uq_relacao_origem_destino_tipo UNIQUE (origem_id, destino_id, tipo),
                    CONSTRAINT chk_relacao_origem_difere_destino CHECK (origem_id <> destino_id)
                )
            """)
            cursor.execute(
                "INSERT INTO relacao_sem_check (id, origem_id, destino_id, tipo, label) "
                "SELECT id, origem_id, destino_id, tipo, label FROM relacao"
            )
            cursor.execute("DROP TABLE relacao")
            cursor.execute("ALTER TABLE relacao_sem_check RENAME TO relacao")
            conexao.commit()
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            conexao.close()


@contextmanager
def sessao_somente_leitura(raiz: Path | str | None = None) -> Iterator[Session | None]:
    """Sessão sobre o SQLite do projeto aberto em modo ``ro``, ou ``None`` se o arquivo não existe.

    É o caminho das leituras sem efeito colateral: não cria o arquivo, a pasta ``.langchain-seif/``
    nem tabelas, não migra o esquema e não grava nada (o SQLite recusa escrita nesta conexão).
    """
    import sqlite3

    from langchain_seif.config import get_settings

    if get_settings().DATABASE_URL_OVERRIDE:
        engine = get_engine()
        with sessionmaker(bind=engine, autoflush=False)() as sessao:
            if engine.dialect.name == "postgresql":
                from sqlalchemy import text

                sessao.execute(text("SET TRANSACTION READ ONLY"))
            yield sessao
        return

    if raiz is None:
        from langchain_seif.projects import get_project_root

        raiz = get_project_root()
    if raiz is None:
        raise RuntimeError("Nenhum projeto langchain-seif aberto.")
    from langchain_seif.config import pasta_estado

    arquivo = pasta_estado(raiz) / "projeto.sqlite"
    if not arquivo.is_file():
        yield None
        return
    uri = f"file:{quote(str(arquivo))}?mode=ro"
    # A URL nomeia o banco do projeto (as checagens de aceite a conferem); ``creator`` abre em modo ``ro``.
    engine = create_engine(f"sqlite:///{arquivo}",
                           creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False))
    try:
        with sessionmaker(bind=engine, autoflush=False)() as sessao:
            yield sessao
    finally:
        engine.dispose()


def get_db() -> Generator[Session, None, None]:
    with criar_sessao_local()() as session:
        yield session


def fechar_engines_projeto(url_fragment: str | None = None) -> None:
    """Fecha engines em cache (usado ao terminar o contexto de testes)."""
    from pathlib import Path

    from langchain_seif.persistencia import fechar_persistencia

    fechar_persistencia(Path(url_fragment) if url_fragment else None)
    for url, engine in list(_ENGINES.items()):
        if url_fragment is None or url_fragment in url:
            engine.dispose()
            del _ENGINES[url]
