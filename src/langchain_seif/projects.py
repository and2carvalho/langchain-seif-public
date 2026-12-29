"""Criação, descoberta e ativação de projetos do langchain-seif."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

FORMATO_PROJETO_ATUAL = 1
_PROJETO_ATIVO: Path | None = None


def get_project_root() -> Path | None:
    if _PROJETO_ATIVO is not None:
        from langchain_seif.config import get_settings

        get_settings().projeto_dir = _PROJETO_ATIVO
        return _PROJETO_ATIVO
    from langchain_seif.config import get_settings

    configured = get_settings().projeto_dir
    return configured.resolve() if configured else None


def set_active_project(path: str | Path | None) -> Path | None:
    """Seleciona o projeto corrente deste processo; um processo serve um projeto."""
    global _PROJETO_ATIVO
    _PROJETO_ATIVO = Path(path).expanduser().resolve() if path is not None else None
    from langchain_seif.config import get_settings

    if _PROJETO_ATIVO is None:
        get_settings.cache_clear()
    else:
        get_settings().projeto_dir = _PROJETO_ATIVO
    return _PROJETO_ATIVO


def _encontrar_manifesto(caminho: str | Path | None) -> Path:
    if caminho is None:
        configured = get_project_root()
        inicio = Path(configured).expanduser() if configured else Path.cwd()
    else:
        inicio = Path(caminho).expanduser()
    if inicio.is_file():
        inicio = inicio.parent
    inicio = inicio.resolve()
    for pasta in (inicio, *inicio.parents):
        manifesto = pasta / "projeto.yaml"
        if manifesto.is_file():
            return manifesto
    raise FileNotFoundError(
        f"Não encontrei projeto.yaml em '{inicio}' nem nos diretórios acima. "
        "Crie um projeto com 'langchain-seif projeto novo'."
    )


def _carregar_manifesto(manifesto: Path) -> dict[str, Any]:
    try:
        dados = yaml.safe_load(manifesto.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Não foi possível ler o manifesto '{manifesto}': {exc}") from exc
    if not isinstance(dados, dict):
        raise TypeError(f"Manifesto '{manifesto}' deve conter um objeto YAML.")
    versao = dados.get("formato_versao")
    if versao != FORMATO_PROJETO_ATUAL:
        raise ValueError(
            f"formato_versao {versao!r} não suportado em '{manifesto}'; "
            f"versão aceita: {FORMATO_PROJETO_ATUAL}."
        )
    if not isinstance(dados.get("nome"), str) or not dados["nome"].strip():
        raise ValueError(f"Manifesto '{manifesto}' precisa de um nome não vazio.")
    return dados


def abrir_projeto(caminho: str | Path | None = None) -> dict[str, Any]:
    """Encontra e valida ``projeto.yaml`` subindo a partir de ``caminho``."""
    manifesto = _encontrar_manifesto(caminho)
    dados = _carregar_manifesto(manifesto)
    raiz = set_active_project(manifesto.parent)
    from langchain_seif.config import pasta_estado

    pasta_estado(raiz).mkdir(parents=True, exist_ok=True)
    from sqlalchemy import func, select

    from langchain_seif.database import criar_sessao_local, init_db
    from langchain_seif.models import Comando, ToolkitRecord, toolkit_fonte

    init_db()
    avisos: list[str] = []
    if dados.get("seif_habilitado", True):
        with criar_sessao_local()() as sessao:
            toolkit = sessao.scalar(select(ToolkitRecord).where(ToolkitRecord.nome == "seif"))
            total = 0
            liberadas = 0
            if toolkit is not None:
                fontes_toolkit = select(toolkit_fonte.c.fonte_id).where(
                    toolkit_fonte.c.toolkit_id == toolkit.id
                )
                total = sessao.scalar(
                    select(func.count(Comando.id)).where(Comando.fonte_id.in_(fontes_toolkit))
                )
                liberadas = sessao.scalar(
                    select(func.count(Comando.id)).where(
                        Comando.fonte_id.in_(fontes_toolkit),
                        Comando.liberacao == "liberado",
                        Comando.efeito_classificado.is_(True),
                        Comando.obsoleto.is_(False),
                    )
                )
            if not total:
                avisos.append("toolkit seif: 0 tools (semente ainda não importada)")
            elif not liberadas:
                avisos.append(
                    "toolkit seif: 0 tools liberadas; revise com 'projeto liberar --perfil leitura'"
                )
    return {**dados, "caminho": str(raiz), "avisos": avisos}


def abrir_projeto_leitura(caminho: str | Path | None = None) -> dict[str, Any]:
    """Como ``abrir_projeto``, mas **sem efeito colateral**: não cria ``.langchain-seif/`` nem roda ``init_db()``.

    Só encontra e valida ``projeto.yaml`` e marca o projeto ativo **na memória** do processo. Quem lê o
    banco usa ``database.sessao_somente_leitura``, que abre o SQLite em modo ``ro`` e devolve ``None``
    quando ele não existe (checkout novo).
    """
    manifesto = _encontrar_manifesto(caminho)
    dados = _carregar_manifesto(manifesto)
    raiz = set_active_project(manifesto.parent)
    return {**dados, "caminho": str(raiz), "avisos": []}


def novo_projeto(
    caminho: str | Path,
    *,
    nome: str | None = None,
    liberar: str = "nada",
    sem_seif: bool = False,
    de: str | Path | None = None,
    digest_esperado: str | None = None,
    contexto_seif_ctx: str | Path | None = None,
    confirmar_contexto: bool = False,
) -> dict[str, Any]:
    """Cria a estrutura inicial e ativa o projeto recém-criado."""
    if de is not None:
        from langchain_seif.services.modelo import novo_de_modelo

        if liberar != "nada":
            raise ValueError("Projetos criados com --de começam em quarentena.")
        contexto_selecionado = validar_contexto_seif_ctx(
            contexto_seif_ctx, confirmado=confirmar_contexto
        )
        resultado = novo_de_modelo(
            Path(caminho).expanduser(), Path(de), nome=nome,
            digest_esperado=digest_esperado, sem_seif=sem_seif,
        )
        if contexto_selecionado is not None:
            gravar_contexto_seif_ctx(resultado["caminho"], contexto_selecionado)
        return resultado
    if digest_esperado is not None:
        raise ValueError("--digest-esperado requer --de.")
    contexto_selecionado = validar_contexto_seif_ctx(
        contexto_seif_ctx, confirmado=confirmar_contexto
    )
    raiz = Path(caminho).expanduser().resolve()
    if nome is None or not nome.strip():
        raise ValueError("O nome do projeto não pode ficar vazio.")
    if liberar not in {"nada", "leitura", "classificadas"}:
        raise ValueError("--liberar aceita nada, leitura ou classificadas.")
    if (raiz / "projeto.yaml").exists():
        raise FileExistsError(f"Já existe projeto.yaml em '{raiz}'.")
    raiz.mkdir(parents=True, exist_ok=True)
    from langchain_seif.config import pasta_estado

    pasta_estado(raiz).mkdir(parents=True, exist_ok=True)
    (raiz / "context").mkdir(exist_ok=True)
    (raiz / "releases").mkdir(exist_ok=True)
    (raiz / "fontes").mkdir(exist_ok=True)
    if not sem_seif:
        from langchain_seif.catalog_sync import semente_seif

        shutil.copytree(semente_seif(), raiz / "fontes" / "seif", dirs_exist_ok=True)
    skills_pacote = resources.files("langchain_seif").joinpath("seed", "skills")
    with resources.as_file(skills_pacote) as skills_pacote_path:
        shutil.copytree(skills_pacote_path, raiz / "skills", dirs_exist_ok=True)
    tipos_grafo = resources.files("langchain_seif").joinpath("seed", "grafos", "tipos.yaml")
    (raiz / "grafos").mkdir(parents=True, exist_ok=True)
    (raiz / "grafos" / "tipos.yaml").write_text(
        tipos_grafo.read_text(encoding="utf-8"), encoding="utf-8"
    )
    fluxo_exemplo = resources.files("langchain_seif").joinpath("seed", "fluxos", "ancoragem.yaml")
    (raiz / "fluxos").mkdir(parents=True, exist_ok=True)
    (raiz / "fluxos" / "ancoragem.yaml").write_text(
        fluxo_exemplo.read_text(encoding="utf-8"), encoding="utf-8"
    )
    manifesto = {
        "nome": nome,
        "formato_versao": FORMATO_PROJETO_ATUAL,
        "criado_em": datetime.now(UTC).isoformat(),
        "seif_habilitado": not sem_seif,
    }
    if contexto_selecionado is not None:
        manifesto["contexto"] = {"seif_ctx": {"caminho": str(contexto_selecionado)}}
        manifesto["adaptadores"] = {"contexto": "seif-ctx"}
    (raiz / "projeto.yaml").write_text(
        yaml.safe_dump(manifesto, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    (raiz / ".gitignore").write_text(".langchain-seif/\n", encoding="utf-8")
    sqlite3.connect(pasta_estado(raiz) / "checkpoints.sqlite").close()
    from langchain_seif.liberacoes import gravar_liberacoes

    gravar_liberacoes([], raiz)
    set_active_project(raiz)
    resumo_liberacao: dict[str, Any] | None = None
    from langchain_seif.database import criar_sessao_local, get_engine, init_db
    from langchain_seif.toolkits import garantir_toolkit_seif

    init_db()
    if not sem_seif:
        from langchain_seif.catalog_sync import sincronizar

        sincronizar(
            engine=get_engine(),
            fontes_dir=raiz / "fontes" / "seif",
            validar_verbos=False,
        )
        with criar_sessao_local()() as sessao:
            from sqlalchemy import select

            from langchain_seif.models import Comando

            comandos = list(sessao.scalars(select(Comando).order_by(Comando.id)))
            registros = []
            for comando in comandos:
                liberar_comando = (
                    liberar == "classificadas" and comando.efeito_classificado
                ) or (
                    liberar == "leitura"
                    and comando.efeito == "read"
                    and comando.efeito_classificado
                )
                comando.liberacao = "liberado" if liberar_comando else "quarentena"
                if liberar_comando:
                    registros.append({
                        "fonte": comando.fonte.nome if comando.fonte else "desconhecida",
                        "nome": comando.nome_tool or comando.nome,
                        "contrato_digest": comando.contrato_digest,
                        "estado": "liberado",
                        "efeito_classificado": comando.efeito_classificado,
                        "quem": "operador",
                        "quando": datetime.now(UTC).isoformat(),
                        "motivo": "perfil inicial",
                    })
            sessao.commit()
            gravar_liberacoes(registros, raiz)
            if liberar != "nada":
                from langchain_seif.liberacoes import resumo_classificacao

                resumo_liberacao = resumo_classificacao(comandos, raiz)
        garantir_toolkit_seif()
    from langchain_seif.tools.contexto_tool import registrar_escrever_contexto

    with criar_sessao_local()() as sessao:
        registrar_escrever_contexto(sessao)  # sempre em quarentena
        sessao.commit()
    from langchain_seif.aceites import registrar_aceites_iniciais

    with criar_sessao_local()() as sessao:
        registrar_aceites_iniciais(raiz, sessao=sessao)
    extra = {"liberacao": resumo_liberacao} if resumo_liberacao is not None else {}
    return {**manifesto, "caminho": str(raiz), **extra}


def validar_contexto_seif_ctx(
    caminho: str | Path | None, *, confirmado: bool
) -> Path | None:
    """Valida um Context Project escolhido explicitamente pelo operador."""
    if caminho is None:
        if confirmado:
            raise ValueError("--confirmar-contexto requer --contexto-seif-ctx.")
        return None
    if not confirmado:
        raise ValueError("Context Project externo requer --confirmar-contexto.")
    alvo = Path(caminho).expanduser().resolve()
    if not alvo.is_dir() or not (alvo / "seif.yaml").is_file():
        raise ValueError("O caminho escolhido precisa ser um Context Project com seif.yaml.")
    return alvo


def contexto_seif_ctx_configurado(raiz: str | Path) -> Path | None:
    """Lê a raiz Context Project confirmada no manifesto do projeto."""
    manifesto = _encontrar_manifesto(raiz)
    dados = _carregar_manifesto(manifesto)
    contexto = dados.get("contexto")
    seif_ctx = contexto.get("seif_ctx") if isinstance(contexto, dict) else None
    caminho = seif_ctx.get("caminho") if isinstance(seif_ctx, dict) else None
    if not isinstance(caminho, str) or not caminho.strip():
        return None
    alvo = Path(caminho).expanduser().resolve()
    if not alvo.is_dir() or not (alvo / "seif.yaml").is_file():
        raise ValueError("O Context Project configurado não existe ou não contém seif.yaml.")
    return alvo


def adaptadores_da_equipe(raiz: str | Path | None, adaptadores: dict[str, Any] | None) -> dict[str, Any]:
    """Aplica os defaults do projeto sem substituir adaptadores explícitos da equipe."""
    resultado = dict(adaptadores or {})
    if "contexto" not in resultado and raiz is not None:
        try:
            manifesto = _encontrar_manifesto(raiz)
            dados = _carregar_manifesto(manifesto)
        except FileNotFoundError:
            return resultado
        contexto = dados.get("contexto")
        seif_ctx = contexto.get("seif_ctx") if isinstance(contexto, dict) else None
        caminho = seif_ctx.get("caminho") if isinstance(seif_ctx, dict) else None
        if isinstance(caminho, str) and caminho.strip():
            resultado["contexto"] = "seif-ctx"
    return resultado


def gravar_contexto_seif_ctx(raiz: str | Path, caminho: str | Path) -> Path:
    """Grava o Context Project confirmado e ativa ``seif-ctx`` como padrão do projeto."""
    alvo = validar_contexto_seif_ctx(caminho, confirmado=True)
    manifesto = _encontrar_manifesto(raiz)
    dados = _carregar_manifesto(manifesto)
    contexto = dados.get("contexto")
    if not isinstance(contexto, dict):
        contexto = {}
    contexto["seif_ctx"] = {"caminho": str(alvo)}
    dados["contexto"] = contexto
    adaptadores = dados.get("adaptadores")
    if not isinstance(adaptadores, dict):
        adaptadores = {}
    adaptadores["contexto"] = "seif-ctx"
    dados["adaptadores"] = adaptadores
    manifesto.write_text(yaml.safe_dump(dados, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return alvo


@contextmanager
def abrir_checkpointer():
    """Abre o SqliteSaver descartável do projeto ativo."""
    raiz = get_project_root()
    if raiz is None:
        raise RuntimeError("Nenhum projeto langchain-seif aberto.")
    from langgraph.checkpoint.sqlite import SqliteSaver

    from langchain_seif.config import pasta_estado

    with SqliteSaver.from_conn_string(str(pasta_estado(raiz) / "checkpoints.sqlite")) as saver:
        yield saver


def listar_projetos(pasta: str | Path) -> list[dict[str, Any]]:
    """Lista apenas projetos filhos diretos da pasta informada."""
    raiz = Path(pasta).expanduser().resolve()
    if not raiz.is_dir():
        raise NotADirectoryError(f"Diretório não encontrado: '{raiz}'.")
    projetos = []
    for filho in sorted(p for p in raiz.iterdir() if p.is_dir()):
        manifesto = filho / "projeto.yaml"
        if manifesto.is_file():
            dados = _carregar_manifesto(manifesto)
            projetos.append({**dados, "caminho": str(filho)})
    return projetos
