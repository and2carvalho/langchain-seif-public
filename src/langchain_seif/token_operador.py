"""Token de operador vinculado ao projeto, sem dependência de HTTP."""

import os
import secrets
import stat
from pathlib import Path

from langchain_seif.projects import get_project_root

ARQUIVO_TOKEN_OPERADOR = "operator-token"


def token_operador_do_projeto(raiz: Path | None = None) -> str | None:
    """Token do projeto ativo ou da raiz explícita. O ambiente atende projetos sem arquivo."""
    from langchain_seif.config import get_settings, pasta_estado

    raiz = get_project_root() if raiz is None else raiz
    if raiz is not None:
        pasta = pasta_estado(raiz)
        arquivo = pasta / ARQUIVO_TOKEN_OPERADOR
        if pasta.is_symlink():
            raise ValueError("O arquivo local do token de operador deve pertencer ao projeto")
        try:
            modo = arquivo.lstat().st_mode
        except FileNotFoundError:
            return get_settings().OPERATOR_TOKEN
        except OSError as exc:
            raise ValueError("Não foi possível acessar o token de operador local") from exc
        if not stat.S_ISREG(modo):
            raise ValueError("O token de operador local deve estar em um arquivo regular")
        if stat.S_IMODE(modo) & 0o077:
            raise ValueError(
                f"O token de operador local ({arquivo}) não pode ser acessível a grupo ou outros: "
                f"rode chmod 600 nele (modo atual {stat.S_IMODE(modo):04o})"
            )
        try:
            token = arquivo.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError) as exc:
            raise ValueError("Não foi possível ler o token de operador local") from exc
        if not token or not all(33 <= ord(caractere) <= 126 for caractere in token):
            raise ValueError("Token de operador local inválido")
        return token
    return get_settings().OPERATOR_TOKEN



def gerar_token_operador(raiz: Path, *, rotacionar: bool = False) -> str:
    """Grava um token novo em ``.langchain-seif/operator-token`` (modo 0600) e o devolve.

    Sem ``rotacionar``, recusa se o arquivo existe (``O_EXCL``). Com ela, grava um arquivo
    temporário exclusivo e o troca atomicamente. O token nunca é registrado em log nem em journal.
    """
    from langchain_seif.config import pasta_estado

    pasta = pasta_estado(raiz)
    if pasta.is_symlink():
        raise ValueError("O arquivo local do token de operador deve pertencer ao projeto")
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / ARQUIVO_TOKEN_OPERADOR
    try:
        existente = arquivo.lstat().st_mode
    except FileNotFoundError:
        existente = None
    if existente is not None:
        if not rotacionar:
            raise ValueError(f"Já existe {arquivo}; use --rotacionar para trocar o token")
        if not stat.S_ISREG(existente):
            raise ValueError("O token de operador local deve estar em um arquivo regular")
    token = secrets.token_urlsafe(32)
    destino = arquivo if existente is None else pasta / (ARQUIVO_TOKEN_OPERADOR + ".novo")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descritor = os.open(destino, flags, 0o600)
    except FileExistsError as exc:
        raise ValueError(f"Já existe {destino}; confira e remova antes de tentar de novo") from exc
    except OSError as exc:
        raise ValueError("Não foi possível gravar o token de operador local") from exc
    try:
        with os.fdopen(descritor, "w", encoding="ascii") as saida:
            saida.write(token + "\n")
        if destino != arquivo:
            os.replace(destino, arquivo)
    except OSError as exc:
        if destino != arquivo:
            destino.unlink(missing_ok=True)
        raise ValueError("Não foi possível gravar o token de operador local") from exc
    return token
