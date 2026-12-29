"""Aceite local de arquivos de segurança versionados no projeto."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.models import AceiteArquivo

DIGEST_ARQUIVO_AUSENTE = "sha256:" + hashlib.sha256(b"<ausente>").hexdigest()
ARQUIVO_MEMBROS = "membros.yaml"
ARQUIVO_APROVADORES = "aprovadores.yaml"
ARQUIVO_PRINCIPAIS = "principais.yaml"


def digest_arquivo(caminho: Path) -> str:
    if not caminho.is_file():
        return DIGEST_ARQUIVO_AUSENTE
    return "sha256:" + hashlib.sha256(caminho.read_bytes()).hexdigest()


def _relativo_seguro(raiz: Path, caminho: str | Path) -> str:
    texto = str(caminho).replace("\\", "/")
    puro = PurePosixPath(texto)
    if puro.is_absolute() or ".." in puro.parts or not texto:
        raise ValueError("Arquivo de segurança deve ser um caminho relativo ao projeto")
    alvo = (raiz / Path(*puro.parts)).resolve()
    if not alvo.is_relative_to(raiz.resolve()):
        raise ValueError("Arquivo de segurança aponta para fora do projeto")
    relativo = puro.as_posix()
    eh_fluxo = (
        relativo.startswith("fluxos/") and relativo.endswith(".yaml") and relativo.count("/") == 1
    )
    eh_view = (
        relativo.startswith("views/") and relativo.endswith((".view.yaml", ".view.json")) and relativo.count("/") == 1
    )
    if relativo in {ARQUIVO_MEMBROS, ARQUIVO_APROVADORES, ARQUIVO_PRINCIPAIS} and (raiz / relativo).is_symlink():
        raise ValueError(f"{relativo} deve ser um arquivo regular do projeto")
    if relativo not in {"liberacoes.yaml", ARQUIVO_MEMBROS, ARQUIVO_APROVADORES, ARQUIVO_PRINCIPAIS, "skills/fontes.yaml"} and not eh_fluxo and not eh_view and not (
        relativo.startswith("fontes/") and relativo.endswith("/efeitos.yaml")
    ):
        raise ValueError(f"Arquivo de segurança não permitido: {relativo}")
    return relativo


def verificar_sessao_do_projeto(raiz: Path, sessao: Session) -> None:
    """A autoridade de aceite só pode vir do banco do projeto indicado."""
    bind = sessao.get_bind()
    url = getattr(bind, "url", None)
    banco = getattr(url, "database", None)
    from langchain_seif.config import pasta_estado

    pasta = pasta_estado(raiz)
    banco_projeto = pasta / "projeto.sqlite"
    if pasta.is_symlink() or banco_projeto.is_symlink():
        raise ValueError("O banco de aceites não pode ser um link simbólico")
    esperado = banco_projeto.resolve()
    if url is None or url.get_backend_name() != "sqlite" or not banco or banco == ":memory:":
        raise ValueError("A sessão de aceites deve usar o banco SQLite do projeto")
    if Path(banco).resolve() != esperado:
        raise ValueError("A sessão de aceites pertence a outro projeto")


def arquivos_de_seguranca(raiz: Path, sessao: Session | None = None) -> list[str]:
    raiz = raiz.resolve()
    nomes = {"liberacoes.yaml"}
    membros = raiz / ARQUIVO_MEMBROS
    if membros.exists() or membros.is_symlink():
        nomes.add(ARQUIVO_MEMBROS)
    aprovadores = raiz / ARQUIVO_APROVADORES
    if aprovadores.exists() or aprovadores.is_symlink():
        nomes.add(ARQUIVO_APROVADORES)
    principais = raiz / ARQUIVO_PRINCIPAIS
    if principais.exists() or principais.is_symlink():
        nomes.add(ARQUIVO_PRINCIPAIS)
    fontes = raiz / "fontes"
    if fontes.is_dir():
        nomes.update(
            arquivo.relative_to(raiz).as_posix()
            for arquivo in fontes.rglob("efeitos.yaml")
            if arquivo.is_file()
        )
    if (raiz / "skills" / "fontes.yaml").is_file():
        nomes.add("skills/fontes.yaml")
    pasta_fluxos = raiz / "fluxos"
    if pasta_fluxos.is_dir():
        nomes.update(
            arquivo.relative_to(raiz).as_posix()
            for arquivo in pasta_fluxos.glob("*.yaml")
            if arquivo.is_file() and not arquivo.is_symlink()
        )
    # Uma view só é arquivo de segurança se declarar exposição de evidências (spec do contrato de view, seção 3.11).
    from langchain_seif.views import arquivos_de_view_de_seguranca

    nomes.update(arquivos_de_view_de_seguranca(raiz))
    if sessao is not None:
        verificar_sessao_do_projeto(raiz, sessao)
        nomes.update(sessao.scalars(select(AceiteArquivo.arquivo)))
    return sorted(_relativo_seguro(raiz, nome) for nome in nomes)


def digest_aceito(sessao: Session, arquivo: str) -> str | None:
    registro = sessao.scalar(select(AceiteArquivo).where(AceiteArquivo.arquivo == arquivo))
    return registro.digest_aceito if registro else None


def arquivos_pendentes(raiz: Path, sessao: Session) -> list[dict[str, str | None]]:
    raiz = raiz.resolve()
    pendentes = []
    for relativo in arquivos_de_seguranca(raiz, sessao):
        aceito = digest_aceito(sessao, relativo)
        atual = digest_arquivo(raiz / relativo)
        if aceito != atual:
            pendentes.append({"arquivo": relativo, "digest_aceito": aceito, "digest_atual": atual})
    return pendentes


def arquivos_sem_aceite(raiz: Path, sessao: Session | None) -> set[str]:
    """Arquivos de segurança sem aceite local em dia; sem banco, nenhum tem aceite (só leitura)."""
    if sessao is not None:
        return {str(item["arquivo"]) for item in arquivos_pendentes(raiz, sessao)}
    return {nome for nome in arquivos_de_seguranca(raiz) if (raiz / nome).is_file()}


def registrar_aceite(
    raiz: Path,
    arquivos: list[str] | None = None,
    *,
    quem: str,
    motivo: str,
    sessao: Session,
) -> list[str]:
    raiz = raiz.resolve(strict=True)
    disponiveis = arquivos_de_seguranca(raiz, sessao)
    if arquivos is None:
        selecionados = disponiveis
    else:
        selecionados = []
        for arquivo in arquivos:
            texto = str(arquivo).replace("\\", "/")
            if "/" not in texto:
                candidatos = [nome for nome in disponiveis if Path(nome).name == texto]
                if len(candidatos) == 1:
                    selecionados.append(candidatos[0])
                    continue
                opcoes = candidatos or disponiveis
                detalhe = ", ".join(opcoes) if opcoes else "nenhum arquivo disponível"
                raise ValueError(
                    f"Arquivo '{texto}' ambíguo ou não permitido. Opções válidas: {detalhe}"
                )
            try:
                selecionados.append(_relativo_seguro(raiz, arquivo))
            except ValueError as exc:
                opcoes = ", ".join(disponiveis) if disponiveis else "nenhum arquivo disponível"
                raise ValueError(f"{exc}. Opções válidas: {opcoes}") from exc
        selecionados = sorted(set(selecionados))
    if not selecionados:
        raise ValueError("Nenhum arquivo de segurança selecionado")
    for relativo in selecionados:
        if relativo not in disponiveis:
            raise ValueError(f"Arquivo de segurança não encontrado: {relativo}")
        registro = sessao.scalar(
            select(AceiteArquivo).where(AceiteArquivo.arquivo == relativo)
        )
        if registro is None:
            registro = AceiteArquivo(arquivo=relativo)
            sessao.add(registro)
        registro.digest_aceito = digest_arquivo(raiz / relativo)
        registro.quem = quem
        registro.quando = datetime.now(UTC)
        registro.motivo = motivo
    sessao.commit()
    return selecionados


def registrar_aceites_iniciais(raiz: Path, *, sessao: Session) -> list[str]:
    """Aceita somente os arquivos gerados pelo scaffold confiável do pacote."""
    return registrar_aceite(
        raiz,
        [arquivo for arquivo in arquivos_de_seguranca(raiz, sessao) if arquivo not in {ARQUIVO_MEMBROS, ARQUIVO_APROVADORES}],
        quem="pacote langchain-seif",
        motivo="Arquivos iniciais gerados pelo scaffold do pacote.",
        sessao=sessao,
    )


def registrar_aceite_autenticado(
    raiz: Path,
    arquivos: list[str],
    *,
    quem: str,
    motivo: str,
) -> None:
    """Atualiza pins locais de arquivos que acabaram de ser escritos por fluxo autenticado."""
    from langchain_seif.database import criar_sessao_local

    with criar_sessao_local()() as sessao:
        registrar_aceite(raiz, arquivos, quem=quem, motivo=motivo, sessao=sessao)
