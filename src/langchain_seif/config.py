"""Configuração central a partir de variáveis de ambiente (.env).

Observações de segurança:
- SEIF_ENGINE_TOKEN é um segredo: lido com SecretStr (não serializado em texto
  simples) e nunca exportado para logs, journal nem trace. Só entra no ambiente
  do subprocesso do `seif` para servidores do tipo "proprio".
- Nunca escrever valores de segredo em lugar nenhum.
"""

import os
import shlex
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    LLM_BASE_URL: str = ""
    LLM_API_KEY: str = ""
    LLM_MODEL: str = ""
    # Busca vetorial do store local (opcional): modelo e dimensão dos embeddings.
    EMBEDDING_MODEL: str = ""
    EMBEDDING_DIMS: int = 0
    SEIF_BIN: str = "seif"
    SEIF_NODE: str | None = None
    SEIF_WORKSPACE: str = "."
    SEIF_CTX_PROJECT: str = "context"
    # S6d: ``detectar_workspace`` pergunta a ``seif workspace kind --json`` (opcional); a
    # sonda de arquivos segue como padrão e como retorno quando o verbo falha.
    DETECTAR_WORKSPACE_CLI: bool = Field(default=False, validation_alias="LANGCHAIN_SEIF_WORKSPACE_KIND_CLI")
    FONTES_DIR: str = "fontes"
    projeto_dir: Path | None = Field(default=None, validation_alias="LANGCHAIN_SEIF_PROJETO")
    BOOT_WORKSPACE: Path | None = Field(default=None, validation_alias="LANGCHAIN_SEIF_BOOT_WORKSPACE")
    OPENCODE_UPSTREAM: str = Field(default="", validation_alias="SEIF_OPENCODE_UPSTREAM")
    OPENCODE_SERVER_PASSWORD: SecretStr | None = Field(default=None, validation_alias="OPENCODE_SERVER_PASSWORD")
    # Cliente fino de injeção seif-view: quando definido, o daemon Go é a fonte única
    # (c20-decision-2026-12-28-sweep-lote-1#15).
    SEIF_DAEMON_URL: str = Field(default="", validation_alias="SEIF_DAEMON_URL")
    SEIF_DAEMON_TOKEN: SecretStr | None = Field(default=None, validation_alias="SEIF_DAEMON_TOKEN")
    DATABASE_URL_OVERRIDE: str | None = Field(
        default=None, validation_alias="LANGCHAIN_SEIF_DATABASE_URL"
    )
    STATE_DIR: Path | None = Field(default=None, validation_alias="LANGCHAIN_SEIF_STATE_DIR")
    # C1: em produção, skill por rótulo bloqueia (preflight e carga); em desenvolvimento, avisa.
    AMBIENTE: Literal["desenvolvimento", "producao"] = Field(
        default="desenvolvimento", validation_alias="LANGCHAIN_SEIF_AMBIENTE"
    )

    # Conexão ao engine (api.seifprotocol.com). O token só é necessário para
    # chamar tools engine-gated; listar tools/list não exige token.
    SEIF_ENGINE_URL: str = "https://api.seifprotocol.com"
    SEIF_ENGINE_TOKEN: SecretStr | None = None
    SEIF_WORKSPACE_ID: str | None = None

    # Segurança: token de operador para endpoints de liberação/classificação (S3.1 item 8)
    OPERATOR_TOKEN: str | None = None
    # Token do papel consumidor (S9b): envia mensagens e lê eventos; nunca opera.
    CONSUMER_TOKEN: str | None = None
    # Token do papel observador (F1): só lê o descritor, o grafo e as execuções; nunca escreve.
    OBSERVER_TOKEN: str | None = None
    # Validade de uma aprovação de escrita, em horas (S22); depois disso ela expira.
    APROVACAO_TTL_HORAS: float = Field(default=24, gt=0, le=24 * 30)
    # Ligado por ``servir --host`` fora do loopback: toda rota que não é de consumo exige o
    # token de operador, inclusive as leituras de configuração (S9d).
    SERVIDOR_EXPOSTO: bool = Field(default=False, validation_alias="LANGCHAIN_SEIF_SERVIDOR_EXPOSTO")

    # Host/Origin da API REST (F1). Porta do bind (``servir`` a define; ``8000`` é o padrão), hosts
    # aceitos além do loopback com a porta do bind (só vale com o servidor exposto) e origens de
    # navegador aceitas (vazia por padrão: nenhuma, e nenhum cabeçalho CORS é emitido).
    API_PORTA: int = Field(default=8000, ge=1, le=65535, validation_alias="LANGCHAIN_SEIF_API_PORTA")
    API_HOSTS_PERMITIDOS: list[str] = Field(default=[], validation_alias="LANGCHAIN_SEIF_API_HOSTS_PERMITIDOS")
    API_ORIGENS_PERMITIDAS: list[str] = Field(default=[], validation_alias="LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS")
    # Variáveis que ``token_ref: env:<VAR>`` de uma equipe pode citar, além de ``SEIF_ENGINE_TOKEN``.
    TOKEN_REF_ENV_PERMITIDAS: list[str] = []

    # Lista permitida de adaptadores próprios ("modulo:Classe") configurada pelo operador (S5)
    ADAPTADORES_PERMITIDOS: list[str] = []
    # Adaptadores da porta integracao ("modulo:Classe") registrados pelo operador (S9c).
    INTEGRACOES_PERMITIDAS: list[str] = []
    # Raízes absolutas autorizadas pelo operador para equipe.ctx_caminho externo com seif-ctx (#49).
    CTX_RAIZES_PERMITIDAS: list[str] = Field(
        default=[], validation_alias="LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS"
    )

    # Lista permitida de comandos por fonte (mcp-stdio / cli) configurada pelo operador (S5.1)
    FONTES_COMANDOS_PERMITIDOS: list[dict[str, Any] | str] = [
        {"tipo": "mcp-stdio", "binario": "seif", "args": ["mcp", "serve"]},
        {
            "tipo": "mcp-stdio",
            "binario": "seif",
            "args": ["ctx", "mcp", "--project", "context"],
        },
        {"tipo": "cli", "binario": "seif", "args": []},
    ]

    # Conjunto de flags proibidas por fonte CLI (além do bloqueio global em input, S5.1)
    FLAGS_PROIBIDAS_POR_FONTE: dict[str, list[str]] = {
        "seif": [
            "--engine",
            "--engine-url",
            "--token",
            "--token-file",
            "--workspace",
            "--share-checkout",
        ],
        "gh": ["--hostname", "--token", "--with-token"],
    }

    @property
    def DATABASE_URL(self) -> str:
        """URL configurada para o catálogo ou derivada do projeto aberto."""
        override = self.DATABASE_URL_OVERRIDE
        if override:
            return override
        from langchain_seif.projects import get_project_root

        project_root = get_project_root()
        if project_root is None:
            raise RuntimeError("DATABASE_URL requer um projeto aberto.")
        return f"sqlite:///{pasta_estado(project_root) / 'projeto.sqlite'}"


def pasta_estado(raiz: str | Path | None, *, ignorar_configurada: bool = False) -> Path:
    """Resolve a pasta de estado configurada ou o default dentro da raiz do projeto."""
    if not ignorar_configurada:
        configurada = get_settings().STATE_DIR
        if configurada is not None:
            return configurada.expanduser().resolve()
    if raiz is None:
        return Path(".langchain-seif")
    return Path(raiz).resolve() / ".langchain-seif"


TOKEN_REF_ENV_PADRAO = ("SEIF_ENGINE_TOKEN",)


def token_ref_env_permitidas() -> frozenset[str]:
    """Nomes que ``token_ref: env:<VAR>`` aceita: ``SEIF_ENGINE_TOKEN`` e os que o operador lista."""
    return frozenset(TOKEN_REF_ENV_PADRAO) | frozenset(get_settings().TOKEN_REF_ENV_PERMITIDAS)


def variaveis_sistema_proibidas() -> frozenset[str]:
    """Nomes de variáveis do sistema/Settings proibidos em ``env_refs`` de fontes terceiras."""
    return frozenset(Settings.model_fields.keys()) | {
        "PATH",
        "HOME",
        "PYTHONPATH",
        "DATABASE_URL",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
    }


def _normalizar_entrada_fonte(
    entrada: dict[str, Any] | str,
) -> tuple[str | None, str, tuple[str, ...], frozenset[str] | None]:
    if isinstance(entrada, str):
        partes = shlex.split(entrada)
        return (None, partes[0], tuple(partes[1:]), None) if partes else (None, "", (), None)
    tipo = entrada.get("tipo")
    binario = str(entrada.get("binario") or entrada.get("comando") or "")
    args = tuple(str(a) for a in (entrada.get("args") or []))
    cmds_raw = entrada.get("comandos")
    cmds = (
        frozenset(" ".join(shlex.split(str(c))) for c in cmds_raw if str(c).strip())
        if isinstance(cmds_raw, list)
        else None
    )
    return (str(tipo) if tipo else None, binario, args, cmds)


def validar_comando_fonte_permitido(
    tipo: str,
    binario: str | None,
    args: list[str] | tuple[str, ...] | None = None,
    *,
    verbo: str | None = None,
) -> None:
    """Garante que ``(binario, args)`` de fonte ``mcp-stdio`` ou ``cli`` esteja na allowlist."""
    if tipo not in ("mcp-stdio", "cli"):
        return
    if not binario:
        raise ValueError(
            f"Fonte '{tipo}' exige 'binario' configurado na lista permitida do operador."
        )
    alvo_args = tuple(str(a) for a in (args or []))
    candidatos = [
        _normalizar_entrada_fonte(item)
        for item in get_settings().FONTES_COMANDOS_PERMITIDOS
    ]
    correspondencias = [
        (ent_tipo, ent_bin, ent_args, ent_cmds)
        for ent_tipo, ent_bin, ent_args, ent_cmds in candidatos
        if ent_bin == binario
        and ent_args == alvo_args
        and (ent_tipo is None or ent_tipo == tipo)
    ]
    if not correspondencias:
        raise PermissionError(
            "Comando/binário não autorizado pela lista permitida do operador "
            f"(FONTES_COMANDOS_PERMITIDOS): {binario!r}"
        )
    if verbo is not None:
        verbo_norm = " ".join(shlex.split(verbo))
        if not any(
            cmds is None or verbo_norm in cmds for _, _, _, cmds in correspondencias
        ):
            raise PermissionError(
                f"Subcomando CLI '{verbo_norm}' não autorizado em FONTES_COMANDOS_PERMITIDOS para {binario!r}."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def is_loopback_http_url(base_url: str) -> bool:
    """True para endpoints HTTP OpenAI-compatíveis em loopback (ex.: Ollama local)."""
    from urllib.parse import urlparse

    if not base_url:
        return False
    parsed = urlparse(base_url.strip())
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}


MSG_MODELO_NAO_CONFIGURADO = (
    "Nenhum modelo configurado. Defina LLM_BASE_URL, LLM_MODEL e LLM_API_KEY "
    "(exemplo local: Ollama em LLM_BASE_URL=http://127.0.0.1:11434/v1, "
    "LLM_MODEL=qwen2.5, LLM_API_KEY=ollama). "
    "Guia: docs/publico/instalacao.md#exemplo-com-ollama-local-sem-chave-real"
)


def api_key_para_modelo(base_url: str, api_key: str) -> str | None:
    """Retorna a chave explícita, ou placeholder local apenas para HTTP em loopback.

    Endpoints remotos continuam exigindo ``LLM_API_KEY`` real (fail-closed).
    """
    chave = (api_key or "").strip()
    if chave:
        return chave
    if is_loopback_http_url(base_url):
        return "local-ollama"
    return None


def require_seif_node() -> str:
    """Caminho do Node usado pelo `seif`. Falha com mensagem clara se ausente."""
    settings = get_settings()
    if not settings.SEIF_NODE:
        raise RuntimeError(
            "SEIF_NODE não definida. Informe o caminho do Node 24 do nvm, "
            "ex.: ~/.nvm/versions/node/v24.22.3/bin/node, na variável de ambiente SEIF_NODE."
        )
    return settings.SEIF_NODE


def ambiente_seif(
    *, incluir_token: bool = False
) -> dict[str, str]:
    """
    Monta o ambiente permitido para subprocessos do `seif`.

    Só repassa o mínimo necessário (PATH, HOME, SEIF_NODE, variáveis de
    conexão ao engine). Nunca repassa todo o ambiente do processo pai — isso
    evitaria vazar segredos para servidores MCP de terceiros.

    Parametros:
        incluir_token: se True e houver SEIF_ENGINE_TOKEN definido, coloca
            SEIF_ENGINE_TOKEN / SEIF_ENGINE_URL / SEIF_WORKSPACE_ID no
            ambiente (apenas para servidores "proprio").
    """
    settings = get_settings()
    env: dict[str, str] = {}
    # SEIF_HOME isola o host tier (~/.seif) quando o operador o define.
    for chave in ("PATH", "HOME", "SEIF_HOME"):
        valor = os.environ.get(chave, "")
        if valor:
            env[chave] = valor
    # O subprocesso não deve gravar o cache de checagem de atualização.
    env["SEIF_NO_UPDATE_CHECK"] = "1"
    if settings.SEIF_NODE:
        env["SEIF_NODE"] = settings.SEIF_NODE
    env["SEIF_ENGINE_URL"] = settings.SEIF_ENGINE_URL
    if settings.SEIF_WORKSPACE_ID:
        env["SEIF_WORKSPACE_ID"] = settings.SEIF_WORKSPACE_ID

    if incluir_token and settings.SEIF_ENGINE_TOKEN:
        # SecretStr.get_secret_value() expõe o texto apenas aqui, no momento
        # de montar o ambiente do filho. Nunca logar nem persistir esse valor.
        env["SEIF_ENGINE_TOKEN"] = settings.SEIF_ENGINE_TOKEN.get_secret_value()

    return env
