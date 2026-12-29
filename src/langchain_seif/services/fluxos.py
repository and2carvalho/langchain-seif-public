"""Fluxos pela API do operador (S9b): leitura, grafo, gravação com digest e aceite, histórico.

Gravar pela API autenticada conta como decisão do operador: o arquivo é validado, gravado
de forma atômica com guarda de digest e aceito localmente. Editar o
arquivo à mão continua gerando uma pendência de aceite.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.aceites import digest_aceito, registrar_aceite
from langchain_seif.auditoria import AuditoriaArquivo
from langchain_seif.fluxo import (
    FALHA,
    FIM,
    FluxoInvalido,
    achatar,
    caminho_fluxo,
    carregar_fluxo,
    relativo_fluxo,
    renderizar_texto,
)
from langchain_seif.models import AceiteArquivo, PerfilPapel

LIMITE = 200_000


class ConflitoFluxo(RuntimeError):
    pass


def _sha(dados: bytes) -> str:
    return "sha256:" + hashlib.sha256(dados).hexdigest()


def _auditoria(raiz: Path) -> AuditoriaArquivo:
    from langchain_seif.config import pasta_estado

    return AuditoriaArquivo(pasta_estado(raiz) / "auditoria.jsonl")


def listar_fluxos(raiz: Path, sessao: Session) -> list[dict[str, Any]]:
    pasta = Path(raiz) / "fluxos"
    saida = []
    for arquivo in sorted(pasta.glob("*.yaml")) if pasta.is_dir() else []:
        if arquivo.is_symlink() or not arquivo.is_file():
            continue
        digest = _sha(arquivo.read_bytes())
        saida.append({"id": arquivo.stem, "digest": digest,
                      "aceito": digest_aceito(sessao, relativo_fluxo(arquivo.stem)) == digest})
    return saida


def grafo_do_fluxo(raiz: Path, fluxo_id: str) -> dict[str, Any]:
    """Nós e arestas do fluxo achatado (herança e subfluxos resolvidos), para visualização."""
    fluxo = achatar(carregar_fluxo(raiz, fluxo_id), lambda i: carregar_fluxo(raiz, i))
    nos = [{"id": p.id, "tipo": p.tipo, "alvo": p.capacidade or p.tool or p.skill or p.mensagem,
            "quando": p.quando, "fixo": p.fixo} for p in fluxo.passos]
    nos += [{"id": FIM, "tipo": "fim"}, {"id": FALHA, "tipo": "falha"}]
    arestas = []
    for passo in fluxo.passos:
        arestas.append({"de": passo.id, "para": passo.em_sucesso, "rotulo": "sucesso"})
        arestas.append({"de": passo.id, "para": passo.em_falha, "rotulo": "falha"})
    return {"nos": nos, "arestas": arestas, "texto": renderizar_texto(fluxo)}


def obter_fluxo(raiz: Path, fluxo_id: str, sessao: Session) -> dict[str, Any]:
    arquivo = caminho_fluxo(raiz, fluxo_id)
    if not arquivo.is_file() or arquivo.is_symlink():
        raise LookupError(f"Fluxo inexistente: {fluxo_id}")
    dados = arquivo.read_bytes()
    resposta: dict[str, Any] = {
        "id": fluxo_id, "conteudo": dados.decode("utf-8"), "digest": _sha(dados),
        "aceito": digest_aceito(sessao, relativo_fluxo(fluxo_id)) == _sha(dados),
    }
    try:
        resposta["grafo"] = grafo_do_fluxo(raiz, fluxo_id)
    except FluxoInvalido as exc:
        resposta["erro"] = str(exc)
    return resposta


def gravar_fluxo(
    raiz: Path, fluxo_id: str, conteudo: str, digest_esperado: str | None, sessao: Session,
    *, quem: str = "operador (API)",
) -> dict[str, Any]:
    """Cria (``digest_esperado=None``) ou substitui o fluxo, validado e aceito."""
    dados = conteudo.encode("utf-8")
    if len(dados) > LIMITE:
        raise ValueError("Fluxo grande demais")
    arquivo = caminho_fluxo(raiz, fluxo_id)
    if arquivo.is_symlink():
        raise ValueError("O arquivo do fluxo é um symlink")
    anterior = arquivo.read_bytes() if arquivo.is_file() else None
    if (_sha(anterior) if anterior is not None else None) != digest_esperado:
        raise ConflitoFluxo("O fluxo mudou desde a última leitura (digest diferente)")
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    descritor, temporario = tempfile.mkstemp(dir=arquivo.parent, prefix=".fluxo-")
    with os.fdopen(descritor, "wb") as saida:
        saida.write(dados)
    os.replace(temporario, arquivo)
    try:
        carregar_fluxo(raiz, fluxo_id)  # valida, inclusive herança e alvos
        grafo_do_fluxo(raiz, fluxo_id)  # e os subfluxos
    except FluxoInvalido:
        if anterior is None:
            arquivo.unlink()
        else:
            arquivo.write_bytes(anterior)
        raise
    registrar_aceite(raiz, [relativo_fluxo(fluxo_id)], quem=quem, motivo="gravado pela API", sessao=sessao)
    _auditoria(raiz).registrar(
        "fluxo.gravado", fluxo=fluxo_id, digest_anterior=_sha(anterior) if anterior else None,
        digest=_sha(dados),
    )
    return obter_fluxo(raiz, fluxo_id, sessao)


def remover_fluxo(raiz: Path, fluxo_id: str, digest_esperado: str, sessao: Session) -> None:
    usado = sessao.scalars(select(PerfilPapel.nome).where(PerfilPapel.fluxo_id == fluxo_id)).all()
    if usado:
        raise ConflitoFluxo(f"O fluxo é usado pelos perfis: {', '.join(sorted(usado))}")
    arquivo = caminho_fluxo(raiz, fluxo_id)
    if not arquivo.is_file():
        raise LookupError(f"Fluxo inexistente: {fluxo_id}")
    if _sha(arquivo.read_bytes()) != digest_esperado:
        raise ConflitoFluxo("O fluxo mudou desde a última leitura (digest diferente)")
    arquivo.unlink()
    registro = sessao.scalar(select(AceiteArquivo).where(AceiteArquivo.arquivo == relativo_fluxo(fluxo_id)))
    if registro is not None:
        sessao.delete(registro)
    sessao.commit()
    _auditoria(raiz).registrar("fluxo.removido", fluxo=fluxo_id, digest_anterior=digest_esperado)


def historico_do_fluxo(raiz: Path, fluxo_id: str) -> list[dict[str, Any]]:
    return [e for e in _auditoria(raiz).ler()
            if e.get("evento") in {"fluxo.gravado", "fluxo.removido"} and e.get("fluxo") == fluxo_id]
