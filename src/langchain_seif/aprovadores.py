"""Aprovadores do projeto (S22): ``aprovadores.yaml`` com aceite local.

O arquivo guarda ``{id, token_sha256}``; o token em claro nunca é gravado. Como
``membros.yaml``, ele é um arquivo de segurança: editado por fora, fica pendente de aceite
e deixa de valer até o operador aceitar (``projeto aceitar``). O token de aprovador é uma
credencial distinta das de consumidor e operador.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.orm import Session

from langchain_seif.aceites import (
    ARQUIVO_APROVADORES,
    DIGEST_ARQUIVO_AUSENTE,
    digest_aceito,
    registrar_aceite,
    verificar_sessao_do_projeto,
)

CABECALHO_X = "X-Approver-Token"
ID_PADRAO = r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$"


class Aprovador(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Annotated[str, StringConstraints(pattern=ID_PADRAO)]
    token_sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ler_aprovadores(raiz: Path, sessao: Session) -> list[Aprovador]:
    """Lê ``aprovadores.yaml`` após conferir o digest com o aceite local do projeto."""
    verificar_sessao_do_projeto(raiz, sessao)
    arquivo = raiz / ARQUIVO_APROVADORES
    aceito = digest_aceito(sessao, ARQUIVO_APROVADORES)
    if arquivo.is_symlink() or (arquivo.exists() and not arquivo.is_file()):
        raise ValueError("aprovadores.yaml deve ser um arquivo regular do projeto")
    try:
        conteudo = arquivo.read_bytes()
    except FileNotFoundError:
        if aceito not in {None, DIGEST_ARQUIVO_AUSENTE}:
            raise ValueError("aprovadores.yaml ausente: remoção pendente de aceite local") from None
        return []
    if aceito != "sha256:" + hashlib.sha256(conteudo).hexdigest():
        raise ValueError("aprovadores.yaml pendente de aceite local")
    try:
        dados = yaml.safe_load(conteudo)
    except yaml.YAMLError as exc:
        raise ValueError("aprovadores.yaml inválido") from exc
    if isinstance(dados, dict) and set(dados) == {"aprovadores"}:
        dados = dados["aprovadores"]
    if dados is None:
        dados = []
    if not isinstance(dados, list):
        raise ValueError("aprovadores.yaml deve declarar uma lista de aprovadores")  # noqa: TRY004
    try:
        aprovadores = [Aprovador.model_validate(item) for item in dados]
    except ValueError as exc:
        raise ValueError("aprovadores.yaml inválido: cada item exige id e token_sha256") from exc
    if len({a.id for a in aprovadores}) != len(aprovadores):
        raise ValueError("aprovadores.yaml repete um id")
    if len({a.token_sha256 for a in aprovadores}) != len(aprovadores):
        raise ValueError("aprovadores.yaml repete um token")
    return aprovadores


def identificar(token: str | None, aprovadores: list[Aprovador]) -> str | None:
    """Id do aprovador dono do token, em tempo constante (percorre todos, sem parar no primeiro)."""
    if not token:
        return None
    candidato = hash_token(token)
    achado: str | None = None
    for aprovador in aprovadores:
        if secrets.compare_digest(candidato.encode("ascii"), aprovador.token_sha256.encode("ascii")):
            achado = aprovador.id
    return achado


def tokens_em_conflito(aprovadores: list[Aprovador], **outros: str | None) -> list[str]:
    """Papéis (``consumidor``, ``operador``) cujo token é o de algum aprovador."""
    conflitos = []
    for papel, token in outros.items():
        if token and identificar(token, aprovadores) is not None:
            conflitos.append(papel)
    return conflitos


def exigir_tokens_distintos(
    aprovadores: list[Aprovador], *, consumidor: str | None, operador: str | None,
    observador: str | None = None,
) -> None:
    conflitos = tokens_em_conflito(aprovadores, consumidor=consumidor, operador=operador, observador=observador)
    if conflitos:
        raise ValueError(
            "Token de aprovador igual ao de " + " e ".join(conflitos)
            + ": os papéis precisam de tokens diferentes"
        )


def _gravar(raiz: Path, aprovadores: list[Aprovador]) -> None:
    """Grava por arquivo temporário novo (``O_EXCL``, modo 0600) e troca de forma atômica."""
    destino = raiz / ARQUIVO_APROVADORES
    if destino.is_symlink():
        raise ValueError("aprovadores.yaml deve ser um arquivo regular do projeto")
    texto = yaml.safe_dump([a.model_dump() for a in aprovadores], sort_keys=False, allow_unicode=True)
    temporario = raiz / f".{ARQUIVO_APROVADORES}.{secrets.token_hex(8)}.tmp"
    descritor = os.open(temporario, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descritor, "w", encoding="utf-8") as saida:
            saida.write(texto)
        os.replace(temporario, destino)
    finally:
        if temporario.exists():
            temporario.unlink()


def _aceitar(raiz: Path, sessao: Session, motivo: str) -> None:
    registrar_aceite(raiz, [ARQUIVO_APROVADORES], quem="operador", motivo=motivo, sessao=sessao)


def adicionar_aprovador(raiz: Path, sessao: Session, aprovador_id: str) -> str:
    """Cria o aprovador e devolve o token em claro, que só existe nesta chamada."""
    raiz = raiz.resolve()
    novo_id = Aprovador.model_validate({"id": aprovador_id, "token_sha256": "0" * 64}).id
    atuais = ler_aprovadores(raiz, sessao)  # recusa arquivo pendente de aceite
    if any(a.id == novo_id for a in atuais):
        raise ValueError(f"Aprovador '{novo_id}' já existe")
    token = secrets.token_urlsafe(32)
    _gravar(raiz, [*atuais, Aprovador(id=novo_id, token_sha256=hash_token(token))])
    _aceitar(raiz, sessao, f"aprovador {novo_id} adicionado")
    return token


def remover_aprovador(raiz: Path, sessao: Session, aprovador_id: str) -> None:
    raiz = raiz.resolve()
    atuais = ler_aprovadores(raiz, sessao)
    restantes = [a for a in atuais if a.id != aprovador_id]
    if len(restantes) == len(atuais):
        raise ValueError(f"Aprovador '{aprovador_id}' não existe")
    _gravar(raiz, restantes)
    _aceitar(raiz, sessao, f"aprovador {aprovador_id} removido")
