"""Modelos SQLAlchemy da Fase 1a: catálogo (categoria, sub_grupo, comando, relacao)
e equipe (equipe, equipe_comando, grupo_personalizado, grupo_comando).

O modelo Perfil (v1) foi removido: a composição se chama Equipe para não colidir
com o Context Profile do SEIF ctx.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from langchain_seif.database import Base


class TipoRelacao(StrEnum):
    FLUXO = "fluxo"
    CONTÉM = "contem"
    DEPENDE = "depende"
    COMPLEMENTA = "complementa"
    SUBSTITUI = "substitui"


class AceiteArquivo(Base):
    """Digest local, fora do git, aprovado por operador para arquivo de segurança."""

    __tablename__ = "aceite"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    arquivo: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    digest_aceito: Mapped[str] = mapped_column(String(80), nullable=False)
    quem: Mapped[str] = mapped_column(String(200), nullable=False)
    quando: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    motivo: Mapped[str] = mapped_column(String, default="", nullable=False)


# Tabelas de associação N:N (sem colunas extras). As FKs usam ON DELETE CASCADE
# para que excluir a ponta da relação limpe as linhas da associação.
equipe_comando = Table(
    "equipe_comando",
    Base.metadata,
    Column("equipe_id", ForeignKey("equipe.id", ondelete="CASCADE"), primary_key=True),
    Column("comando_id", ForeignKey("comando.id", ondelete="CASCADE"), primary_key=True),
)

grupo_comando = Table(
    "grupo_comando",
    Base.metadata,
    Column(
        "grupo_id",
        ForeignKey("grupo_personalizado.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("comando_id", ForeignKey("comando.id", ondelete="CASCADE"), primary_key=True),
)

equipe_invariante = Table(
    "equipe_invariante",
    Base.metadata,
    Column("equipe_id", ForeignKey("equipe.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "invariante_id",
        ForeignKey("invariante.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

toolkit_fonte = Table(
    "toolkit_fonte",
    Base.metadata,
    Column("toolkit_id", ForeignKey("toolkit.id", ondelete="CASCADE"), primary_key=True),
    Column("fonte_id", ForeignKey("fonte.id", ondelete="CASCADE"), primary_key=True),
    Column("filtro_categorias", JSON, nullable=True),
)
toolkit_invariante = Table(
    "toolkit_invariante", Base.metadata,
    Column("toolkit_id", ForeignKey("toolkit.id", ondelete="CASCADE"), primary_key=True),
    Column("invariante_id", ForeignKey("invariante.id", ondelete="CASCADE"), primary_key=True),
)
toolkit_capacidade = Table(
    "toolkit_capacidade", Base.metadata,
    Column("toolkit_id", ForeignKey("toolkit.id", ondelete="CASCADE"), primary_key=True),
    Column("capacidade_id", ForeignKey("capacidade.id", ondelete="CASCADE"), primary_key=True),
)
equipe_toolkit = Table(
    "equipe_toolkit", Base.metadata,
    Column("equipe_id", ForeignKey("equipe.id", ondelete="CASCADE"), primary_key=True),
    Column("toolkit_id", ForeignKey("toolkit.id", ondelete="CASCADE"), primary_key=True),
)

perfil_papel_toolkit = Table(
    "perfil_papel_toolkit", Base.metadata,
    Column("perfil_papel_id", ForeignKey("perfil_papel.id", ondelete="CASCADE"), primary_key=True),
    Column("toolkit_id", ForeignKey("toolkit.id", ondelete="CASCADE"), primary_key=True),
)
perfil_papel_invariante = Table(
    "perfil_papel_invariante", Base.metadata,
    Column("perfil_papel_id", ForeignKey("perfil_papel.id", ondelete="CASCADE"), primary_key=True),
    Column("invariante_id", ForeignKey("invariante.id", ondelete="CASCADE"), primary_key=True),
)


class Fonte(Base):
    """Fonte de ferramentas (``mcp-stdio``, ``mcp-http``, ``cli`` ou ``python``)."""

    __tablename__ = "fonte"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    tipo: Mapped[str] = mapped_column(String(15), default="mcp-stdio", nullable=False)
    transporte: Mapped[str] = mapped_column(String(10), default="stdio", nullable=False)
    binario: Mapped[str | None] = mapped_column(String(300), nullable=True)
    comando: Mapped[str | None] = mapped_column(String(300), nullable=True)
    args: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confianca: Mapped[str] = mapped_column(
        String(10), default="terceiro", nullable=False
    )
    estado: Mapped[str] = mapped_column(
        String(15), default="quarentena", nullable=False
    )
    env_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "tipo IN ('mcp-stdio','mcp-http','cli','python')",
            name="chk_fonte_tipo_valido",
        ),
        CheckConstraint(
            "transporte IN ('stdio','http')",
            name="chk_fonte_transporte_valido",
        ),
        CheckConstraint(
            "confianca IN ('proprio','terceiro')",
            name="chk_fonte_confianca_valido",
        ),
        CheckConstraint(
            "estado IN ('quarentena','liberado','bloqueado')",
            name="chk_fonte_estado_valido",
        ),
    )

    comandos: Mapped[list["Comando"]] = relationship(back_populates="fonte")


class Categoria(Base):
    """Categoria do catálogo global (ex: CLI Cobra, MCP Server)."""

    __tablename__ = "categoria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(300), nullable=False)
    super_grupo: Mapped[str] = mapped_column(String(10), nullable=False)
    cor: Mapped[str | None] = mapped_column(String(7), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "super_grupo IN ('cli','mcp')", name="chk_categoria_super_grupo_valido"
        ),
        UniqueConstraint(
            "super_grupo", "nome", name="uq_categoria_super_grupo_nome"
        ),
    )

    sub_grupos: Mapped[list["SubGrupo"]] = relationship(
        back_populates="categoria", cascade="all, delete-orphan"
    )
    comandos: Mapped[list["Comando"]] = relationship(
        back_populates="categoria", cascade="all, delete-orphan"
    )


class SubGrupo(Base):
    """Sub-grupo dentro de uma categoria."""

    __tablename__ = "sub_grupo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(300), nullable=False)
    categoria_id: Mapped[int] = mapped_column(
        ForeignKey("categoria.id"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "categoria_id", "nome", name="uq_sub_grupo_categoria_nome"
        ),
    )

    categoria: Mapped["Categoria"] = relationship(back_populates="sub_grupos")
    comandos: Mapped[list["Comando"]] = relationship(back_populates="sub_grupo")


class Comando(Base):
    """Comando/ferramenta do catálogo."""

    __tablename__ = "comando"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(300), nullable=False)
    nome_tool: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    executor: Mapped[str] = mapped_column(String(10), default="cli", nullable=False)
    cli_verbo: Mapped[str | None] = mapped_column(String(100), nullable=True)
    fonte_id: Mapped[int | None] = mapped_column(
        ForeignKey("fonte.id"), nullable=True
    )
    liberacao: Mapped[str] = mapped_column(
        String(15), default="quarentena", nullable=False
    )
    efeito_classificado: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    obsoleto: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    aprovacao: Mapped[str] = mapped_column(
        String(8), default="humana", nullable=False
    )
    saida_nao_confiavel: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    contrato_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    input_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    annotations: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    descricao: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    flags: Mapped[str] = mapped_column(String, default="", nullable=False)
    subfuncionalidades: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    efeito: Mapped[str] = mapped_column(String(5), default="read", nullable=False)
    max_chamadas: Mapped[int] = mapped_column(
        Integer,
        default=lambda ctx: 1 if ctx.get_current_parameters().get("efeito") == "write" else 3,
        nullable=False,
    )
    max_chamadas_thread: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_max: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotencia: Mapped[str] = mapped_column(
        String(10),
        default=lambda ctx: "registro" if ctx.get_current_parameters().get("efeito") == "write" else "nenhuma",
        nullable=False,
    )
    timeout_ms: Mapped[int] = mapped_column(Integer, default=5000, nullable=False)
    pago: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    esqueleto: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    engine: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    local: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    categoria_id: Mapped[int] = mapped_column(
        ForeignKey("categoria.id"), nullable=False
    )
    sub_grupo_id: Mapped[int | None] = mapped_column(
        ForeignKey("sub_grupo.id"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "executor IN ('cli','mcp','python')", name="chk_comando_executor_valido"
        ),
        CheckConstraint(
            "efeito IN ('read','write')", name="chk_comando_efeito_valido"
        ),
        CheckConstraint(
            "max_chamadas >= 1 AND max_chamadas <= 20",
            name="chk_comando_max_chamadas_faixa",
        ),
        CheckConstraint(
            "max_chamadas_thread IS NULL OR max_chamadas <= max_chamadas_thread",
            name="chk_comando_max_chamadas_thread",
        ),
        CheckConstraint("retry_max >= 0 AND retry_max <= 2", name="chk_comando_retry_max"),
        CheckConstraint("efeito = 'read' OR retry_max = 0", name="chk_comando_retry_write"),
        CheckConstraint(
            "idempotencia IN ('registro','nenhuma')", name="chk_comando_idempotencia"
        ),
        CheckConstraint(
            "timeout_ms >= 100 AND timeout_ms <= 30000",
            name="chk_comando_timeout_ms_faixa",
        ),
        CheckConstraint(
            "liberacao IN ('quarentena','liberado','bloqueado')",
            name="chk_comando_liberacao_valido",
        ),
        CheckConstraint(
            "aprovacao IN ('humana','nenhuma')",
            name="chk_comando_aprovacao_valido",
        ),
        UniqueConstraint(
            "categoria_id", "nome", name="uq_comando_categoria_nome"
        ),
    )

    categoria: Mapped["Categoria"] = relationship(back_populates="comandos")
    sub_grupo: Mapped["SubGrupo | None"] = relationship(
        back_populates="comandos", foreign_keys=[sub_grupo_id]
    )
    fonte: Mapped["Fonte | None"] = relationship(
        back_populates="comandos", foreign_keys=[fonte_id]
    )
    equipes: Mapped[list["Equipe"]] = relationship(
        secondary=equipe_comando, back_populates="comandos"
    )
    grupos: Mapped[list["GrupoPersonalizado"]] = relationship(
        secondary=grupo_comando, back_populates="comandos"
    )


class ChamadaTool(Base):
    """Registro de intenção sem persistir argumentos ou resultados brutos."""

    __tablename__ = "chamada_tool"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comando_id: Mapped[int] = mapped_column(
        ForeignKey("comando.id", ondelete="CASCADE"), nullable=False
    )
    call_id: Mapped[str] = mapped_column(String(100), nullable=False)
    digest_args: Mapped[str] = mapped_column(String(71), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False)
    # Código da recusa antes do despacho (por exemplo APROVACAO_DESATUALIZADA); nulo nos demais.
    codigo: Mapped[str | None] = mapped_column(String(40), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("comando_id", "call_id", name="uq_chamada_tool_comando_call"),
        CheckConstraint(
            "estado IN ('pendente','ok','falhou','desconhecido')",
            name="chk_chamada_tool_estado",
        ),
    )

class Relacao(Base):
    """Aresta entre dois comandos."""

    __tablename__ = "relacao"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    origem_id: Mapped[int] = mapped_column(ForeignKey("comando.id"), nullable=False)
    destino_id: Mapped[int] = mapped_column(ForeignKey("comando.id"), nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "origem_id",
            "destino_id",
            "tipo",
            name="uq_relacao_origem_destino_tipo",
        ),
        CheckConstraint(
            "origem_id <> destino_id",
            name="chk_relacao_origem_difere_destino",
        ),
    )

    origem: Mapped["Comando"] = relationship(
        foreign_keys=[origem_id],
    )
    destino: Mapped["Comando"] = relationship(
        foreign_keys=[destino_id],
    )


class Equipe(Base):
    """Equipe: composição de comandos e agentes."""

    __tablename__ = "equipe"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(300), unique=True, nullable=False)
    descricao: Mapped[str] = mapped_column(String, default="", nullable=False)
    ctx_caminho: Mapped[str | None] = mapped_column(String, nullable=True)
    adaptadores: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    vocabulario: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # Referências de engine (Demanda 7, S3.1 item 3)
    engine_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    workspace_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    token_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)

    comandos: Mapped[list["Comando"]] = relationship(
        secondary=equipe_comando, back_populates="equipes"
    )
    grupos: Mapped[list["GrupoPersonalizado"]] = relationship(
        back_populates="equipe", cascade="all, delete-orphan"
    )
    agentes: Mapped[list["AgenteClasse"]] = relationship(
        back_populates="equipe", cascade="all, delete-orphan"
    )
    invariantes: Mapped[list["Invariante"]] = relationship(
        secondary=equipe_invariante, back_populates="equipes"
    )
    toolkits: Mapped[list["ToolkitRecord"]] = relationship(
        secondary=equipe_toolkit, back_populates="equipes"
    )


class ToolkitRecord(Base):
    """Definição persistida de um conjunto de fontes de tools."""

    __tablename__ = "toolkit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    descricao: Mapped[str] = mapped_column(String, default="", nullable=False)
    policy_padrao: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    adaptadores_exigidos: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    fontes: Mapped[list["Fonte"]] = relationship(secondary=toolkit_fonte)
    invariantes: Mapped[list["Invariante"]] = relationship(secondary=toolkit_invariante)
    capacidades: Mapped[list["Capacidade"]] = relationship(secondary=toolkit_capacidade)
    equipes: Mapped[list["Equipe"]] = relationship(
        secondary=equipe_toolkit, back_populates="toolkits"
    )


class GrupoPersonalizado(Base):
    """Grupo personalizado de uma equipe."""

    __tablename__ = "grupo_personalizado"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(300), nullable=False)
    cor: Mapped[str | None] = mapped_column(String(7), nullable=True)
    equipe_id: Mapped[int] = mapped_column(ForeignKey("equipe.id"), nullable=False)

    __table_args__ = (
        UniqueConstraint("equipe_id", "nome", name="uq_grupo_equipe_nome"),
    )

    equipe: Mapped["Equipe"] = relationship(back_populates="grupos")
    comandos: Mapped[list["Comando"]] = relationship(
        secondary=grupo_comando, back_populates="grupos"
    )


# ---------------------------------------------------------------------------
# Fase 1b: Referências, Agentes, Objetivos, Capacidades e Invariantes (S5)
# ---------------------------------------------------------------------------


class ArtefatoRef(Base):
    """Referência e digest de arquivo de contexto (sem duplicar o texto no banco)."""

    __tablename__ = "artefato_ref"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    caminho: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    digest: Mapped[str] = mapped_column(String(80), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "tipo IN ('objetivo','conhecimento','tool_contract','agente','contexto_yaml')",
            name="chk_artefato_ref_tipo_valido",
        ),
    )


class BuildRef(Base):
    """Referência a uma Build compilada e assinável."""

    __tablename__ = "build_ref"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    digest: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    nome: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ambiente: Mapped[str] = mapped_column(
        String(20), default="development", nullable=False
    )
    runtime_url: Mapped[str | None] = mapped_column(String, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "ambiente IN ('development','staging','production')",
            name="chk_build_ref_ambiente_valido",
        ),
    )


class AgenteClasse(Base):
    """Classe de agente (corresponde a um consumer do SEIF ctx)."""

    __tablename__ = "agente_classe"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    equipe_id: Mapped[int] = mapped_column(
        ForeignKey("equipe.id", ondelete="CASCADE"), nullable=False
    )
    nome: Mapped[str] = mapped_column(String(100), nullable=False)
    papel: Mapped[str] = mapped_column(String, default="", nullable=False)
    modelo: Mapped[str] = mapped_column(String(100), nullable=False)
    consumer_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    policy: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    observabilidade: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    build_ref_id: Mapped[int | None] = mapped_column(
        ForeignKey("build_ref.id"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("equipe_id", "nome", name="uq_agente_equipe_nome"),
    )

    equipe: Mapped["Equipe"] = relationship(back_populates="agentes")
    build_ref: Mapped["BuildRef | None"] = relationship()
    objetivos: Mapped[list["Objetivo"]] = relationship(
        back_populates="agente", cascade="all, delete-orphan"
    )
    capacidades: Mapped[list["AgenteCapacidade"]] = relationship(
        back_populates="agente", cascade="all, delete-orphan"
    )


class PerfilPapel(Base):
    """Perfil de papel: instruções, fluxo, policy, toolkits e invariantes de um papel."""

    __tablename__ = "perfil_papel"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    instrucoes: Mapped[str] = mapped_column(String, default="", nullable=False)
    # Id do arquivo fluxos/<id>.yaml (arquivo de segurança, com aceite local).
    fluxo_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # Toolkits que a equipe precisa ter; o perfil não concede tools.
    toolkits: Mapped[list["ToolkitRecord"]] = relationship(secondary=perfil_papel_toolkit)
    invariantes: Mapped[list["Invariante"]] = relationship(secondary=perfil_papel_invariante)


@dataclass(slots=True)
class Principal:
    """Participante de coordenação independente de uma equipe.

    Principais são configuração declarativa, não linhas do catálogo de equipes. O
    arquivo ``principais.yaml`` é a fonte persistida e também a autoridade dos
    grants; por isso este objeto não possui ``equipe_id`` nem tabela própria.
    """

    id: str
    nome: str
    tipo: str = "coordenador"
    objetivo: str = ""
    modelo: str = ""
    perfil_papel_id: int | None = None
    policy: dict = field(default_factory=dict)
    skills: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.tipo = "coordenador"


class Chat(Base):
    """Um chat por equipe e objetivo, com o snapshot congelado no nascimento."""

    __tablename__ = "chat"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    equipe_id: Mapped[int] = mapped_column(
        ForeignKey("equipe.id", ondelete="CASCADE"), nullable=False
    )
    objetivo: Mapped[str] = mapped_column(String(100), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    # Digests por componente, para dizer *o que* mudou quando o digest diverge.
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    estado: Mapped[str] = mapped_column(String(12), default="ativo", nullable=False)

    __table_args__ = (
        CheckConstraint("estado IN ('ativo','encerrado')", name="chk_chat_estado"),
    )

    agentes: Mapped[list["ChatAgente"]] = relationship(
        back_populates="chat", cascade="all, delete-orphan"
    )


class Aprovacao(Base):
    """Decisão de um aprovador sobre uma escrita pedida pelo agente (uma por ``call_id``).

    O ``payload`` guarda os argumentos completos com segredos mascarados; o
    ``payload_digest`` cobre os argumentos reais e é conferido no despacho.
    """

    __tablename__ = "aprovacao"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(
        ForeignKey("chat.id", ondelete="CASCADE"), nullable=False
    )
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    call_id: Mapped[str] = mapped_column(String(100), nullable=False)
    tool: Mapped[str] = mapped_column(String(200), nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    truncado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), default="PENDENTE", nullable=False)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decidida_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    aprovador_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    motivo: Mapped[str | None] = mapped_column(String(500), nullable=True)
    consumida_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "estado IN ('PENDENTE','APROVADA','RECUSADA','CONSUMIDA','EXPIRADA')",
            name="chk_aprovacao_estado",
        ),
        Index("ix_aprovacao_chat_call", "chat_id", "call_id"),
    )


class ChatAgente(Base):
    __tablename__ = "chat_agente"

    chat_id: Mapped[int] = mapped_column(
        ForeignKey("chat.id", ondelete="CASCADE"), primary_key=True
    )
    agente_id: Mapped[int] = mapped_column(
        ForeignKey("agente_classe.id", ondelete="CASCADE"), primary_key=True
    )

    chat: Mapped["Chat"] = relationship(back_populates="agentes")
    agente: Mapped["AgenteClasse"] = relationship()


class ChatEvento(Base):
    """Eventos de um chat, em ordem, para o consumidor (SSE) e a retomada (S9b)."""

    __tablename__ = "chat_evento"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chat.id", ondelete="CASCADE"), nullable=False)
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)
    dados: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class LigacaoCapacidade(Base):
    """Liga uma capacidade abstrata de fluxo a uma tool; trocar a tool não edita o fluxo."""

    __tablename__ = "ligacao_capacidade"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    capacidade: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    comando_id: Mapped[int] = mapped_column(
        ForeignKey("comando.id", ondelete="CASCADE"), nullable=False
    )

    comando: Mapped["Comando"] = relationship()


class Objetivo(Base):
    """Tarefa de um agente (corresponde a um objective do SEIF ctx)."""

    __tablename__ = "objetivo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agente_id: Mapped[int] = mapped_column(
        ForeignKey("agente_classe.id", ondelete="CASCADE"), nullable=False
    )
    nome: Mapped[str] = mapped_column(String(100), nullable=False)
    perfil_contexto: Mapped[str | None] = mapped_column(String(100), nullable=True)
    policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    modo: Mapped[str] = mapped_column(String(10), default="agentico", nullable=False)
    instrucoes_ref_id: Mapped[int | None] = mapped_column(
        ForeignKey("artefato_ref.id"), nullable=True
    )
    perfil_papel_id: Mapped[int | None] = mapped_column(
        ForeignKey("perfil_papel.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("agente_id", "nome", name="uq_objetivo_agente_nome"),
        CheckConstraint(
            "modo IN ('agentico','rotina')", name="chk_objetivo_modo_valido"
        ),
    )

    agente: Mapped["AgenteClasse"] = relationship(back_populates="objetivos")
    instrucoes_ref: Mapped["ArtefatoRef | None"] = relationship()
    perfil_papel: Mapped["PerfilPapel | None"] = relationship()
    comandos_regras: Mapped[list["ObjetivoComando"]] = relationship(
        back_populates="objetivo", cascade="all, delete-orphan"
    )


class ObjetivoComando(Base):
    """Regra de inclusão/exclusão de tool num objetivo (toolRules)."""

    __tablename__ = "objetivo_comando"

    objetivo_id: Mapped[int] = mapped_column(
        ForeignKey("objetivo.id", ondelete="CASCADE"), primary_key=True
    )
    comando_id: Mapped[int] = mapped_column(
        ForeignKey("comando.id", ondelete="CASCADE"), primary_key=True
    )
    participacao: Mapped[str] = mapped_column(String(7), nullable=False)
    obrigatorio: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "participacao IN ('include','exclude')",
            name="chk_objetivo_comando_participacao_valido",
        ),
        CheckConstraint(
            "NOT (participacao = 'exclude' AND obrigatorio)",
            name="chk_objetivo_comando_exclude_nao_obrigatorio",
        ),
    )

    objetivo: Mapped["Objetivo"] = relationship(back_populates="comandos_regras")
    comando: Mapped["Comando"] = relationship()


class Capacidade(Base):
    """Capacidade de ambiente exigida por um agente."""

    __tablename__ = "capacidade"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)
    verificacao: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    descricao: Mapped[str] = mapped_column(String, default="", nullable=False)

    __table_args__ = (
        CheckConstraint(
            "tipo IN ('cli_verbo','mcp_tool','daemon_capability','ctx_projeto','binario','env','engine')",
            name="chk_capacidade_tipo_valido",
        ),
    )

    agentes: Mapped[list["AgenteCapacidade"]] = relationship(
        back_populates="capacidade", cascade="all, delete-orphan"
    )


class AgenteCapacidade(Base):
    """Associação N:N entre agente e capacidade exigida/opcional."""

    __tablename__ = "agente_capacidade"

    agente_id: Mapped[int] = mapped_column(
        ForeignKey("agente_classe.id", ondelete="CASCADE"), primary_key=True
    )
    capacidade_id: Mapped[int] = mapped_column(
        ForeignKey("capacidade.id", ondelete="CASCADE"), primary_key=True
    )
    obrigatorio: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    agente: Mapped["AgenteClasse"] = relationship(back_populates="capacidades")
    capacidade: Mapped["Capacidade"] = relationship(back_populates="agentes")


class Invariante(Base):
    """Regra de governança aplicável a equipes."""

    __tablename__ = "invariante"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    enunciado: Mapped[str] = mapped_column(String, nullable=False)
    tier: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="RATIFIED", nullable=False)
    forbids_patterns: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    regras: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    origem: Mapped[str | None] = mapped_column(String, nullable=True)

    equipes: Mapped[list["Equipe"]] = relationship(
        secondary=equipe_invariante, back_populates="invariantes"
    )

    @property
    def executavel(self) -> bool:
        """Uma invariante sem regras é aceita e marcada como não executável."""
        return bool(self.regras)
