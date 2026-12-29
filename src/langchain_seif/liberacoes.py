"""Manifesto auditável de liberações de comandos por projeto."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from langchain_seif.canonico import digest_json


class DigestLiberacoesDivergente(ValueError):
    """O arquivo foi editado fora dos caminhos autorizados."""


def caminho_liberacoes(raiz: Path | None = None) -> Path:
    if raiz is None:
        from langchain_seif.projects import get_project_root

        raiz = get_project_root()
    if raiz is None:
        raise RuntimeError("Nenhum projeto langchain-seif aberto.")
    return Path(raiz) / "liberacoes.yaml"


def _digest(registros: list[dict[str, Any]]) -> str:
    return digest_json(registros)


def ler_liberacoes(raiz: Path | None = None, *, forcar: bool = False) -> list[dict[str, Any]]:
    arquivo = caminho_liberacoes(raiz)
    if not arquivo.exists():
        return []
    documento = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    if not isinstance(documento, dict):
        raise TypeError("liberacoes.yaml deve conter um objeto YAML")
    if documento.get("versao", 1) != 1:
        raise ValueError("Versão de liberacoes.yaml não suportada")
    registros = documento.get("liberacoes", [])
    if not isinstance(registros, list):
        raise TypeError("liberacoes.yaml: 'liberacoes' deve ser uma lista")
    digest_atual = _digest(registros)
    if documento.get("digest") != digest_atual and not forcar:
        raise DigestLiberacoesDivergente(
            "Digest de liberacoes.yaml divergente; revise as mudanças ou use --forcar."
        )
    for registro in registros:
        if not isinstance(registro, dict):
            raise TypeError("liberacoes.yaml contém item que não é objeto")
        obrigatorios = {"fonte", "nome", "contrato_digest", "estado", "efeito_classificado", "quem", "quando", "motivo"}
        if obrigatorios - set(registro):
            raise ValueError(f"liberacoes.yaml sem campos: {sorted(obrigatorios - set(registro))}")
        if not isinstance(registro["fonte"], str) or not registro["fonte"].strip():
            raise ValueError("liberacoes.yaml contém fonte vazia")
        if not isinstance(registro["nome"], str) or not registro["nome"].strip():
            raise ValueError("liberacoes.yaml contém nome vazio")
        if not isinstance(registro["efeito_classificado"], bool):
            raise TypeError("efeito_classificado deve ser booleano")
        if any(not isinstance(registro[campo], str) for campo in ("quem", "quando", "motivo")):
            raise TypeError("quem, quando e motivo devem ser textos")
        if registro.get("estado") not in {"quarentena", "liberado", "bloqueado", "obsoleto"}:
            raise ValueError("liberacoes.yaml contém estado inválido")
        if registro["estado"] == "liberado" and not registro["efeito_classificado"]:
            raise ValueError("Tool liberada precisa de efeito_classificado=true")
        digest = registro.get("contrato_digest")
        if digest is not None and (not isinstance(digest, str) or not digest.startswith("sha256:")):
            raise ValueError("contrato_digest deve ser sha256 ou null")
    return registros


def gravar_liberacoes(
    registros: list[dict[str, Any]], raiz: Path | None = None, *, forcar: bool = False
) -> Path:
    arquivo = caminho_liberacoes(raiz)
    existentes = ler_liberacoes(raiz, forcar=forcar) if arquivo.exists() else []
    # Preserva entradas órfãs até um operador removê-las explicitamente.
    por_chave = {(r["fonte"], r["nome"]): r for r in existentes}
    por_chave.update({(r["fonte"], r["nome"]): r for r in registros})
    lista = sorted(por_chave.values(), key=lambda r: (r["fonte"], r["nome"]))
    documento = {"versao": 1, "digest": _digest(lista), "liberacoes": lista}
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    conteudo = yaml.safe_dump(documento, sort_keys=False, allow_unicode=True)
    fd, temporario = tempfile.mkstemp(dir=arquivo.parent, prefix=".liberacoes-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(conteudo)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporario, arquivo)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)
    return arquivo


def registrar_liberacao(
    comando: Any,
    *,
    motivo: str = "",
    quem: str = "operador",
    sessao: Any | None = None,
    raiz: Path | None = None,
) -> Path:
    from langchain_seif.projects import get_project_root

    raiz = Path(raiz or get_project_root())
    registro = {
        "fonte": comando.fonte.nome if comando.fonte else "desconhecida",
        "nome": comando.nome_tool or comando.nome,
        "contrato_digest": comando.contrato_digest,
        "estado": "obsoleto" if comando.obsoleto else comando.liberacao,
        "efeito_classificado": comando.efeito_classificado,
        "quem": quem,
        "quando": datetime.now(UTC).isoformat(),
        "motivo": motivo,
    }
    arquivo = gravar_liberacoes([registro], raiz)
    from langchain_seif.aceites import registrar_aceite
    from langchain_seif.database import criar_sessao_local

    nomes_fonte = {comando.fonte.nome} if comando.fonte else {"seif"}
    diretorio_fonte = "seif" if nomes_fonte & {"seif", "seif-cli", "seif-context"} else next(
        iter(nomes_fonte), ""
    )
    caminhos = ["liberacoes.yaml"]
    if diretorio_fonte:
        efeito = raiz / "fontes" / diretorio_fonte / "efeitos.yaml"
        if efeito.is_file():
            caminhos.append(efeito.relative_to(raiz).as_posix())
    argumentos = {
        "quem": quem,
        "motivo": motivo or "Atualizado por fluxo autenticado de liberação/classificação.",
    }
    if sessao is not None:
        registrar_aceite(raiz, caminhos, sessao=sessao, **argumentos)
    else:
        with criar_sessao_local()() as sessao_local:
            registrar_aceite(raiz, caminhos, sessao=sessao_local, **argumentos)
    return arquivo


def classificacoes_herdadas(raiz: Path) -> tuple[set[tuple[str, str]], set[str]]:
    """(entradas explícitas com ``revisor: legado``, tipos cujo padrão é herdado) em ``fontes/*/efeitos.yaml``."""
    import yaml

    explicitas: set[tuple[str, str]] = set()
    padroes: set[str] = set()
    for arquivo in sorted((Path(raiz) / "fontes").glob("*/efeitos.yaml")):
        dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
        for tipo, padrao in (dados.get("padroes") or {}).items():
            if isinstance(padrao, dict) and padrao.get("revisor") == "legado":
                padroes.add(str(tipo))
        itens = dados.get("classificacoes") or {}
        valores = itens.values() if isinstance(itens, dict) else itens
        for item in valores:
            if isinstance(item, dict) and item.get("revisor") == "legado":
                explicitas.add((str(item.get("tipo")), str(item.get("nome"))))
    return explicitas, padroes


def resumo_classificacao(comandos: list[Any], raiz: Path) -> dict[str, Any]:
    """Quantas tools liberadas têm classificação herdada (``revisor: legado``), sem revisão aqui."""
    explicitas: set[tuple[str, str]] = set()
    try:
        explicitas, _ = classificacoes_herdadas(raiz)
    except (OSError, ValueError):
        pass
    liberadas = [c for c in comandos if c.liberacao == "liberado"]
    herdadas = sorted(
        c.nome_tool or c.nome for c in liberadas
        if ("mcp" if c.executor == "mcp" else "cli", c.nome) in explicitas
    )
    return {
        "tools_liberadas": len(liberadas),
        "classificacao_herdada": len(herdadas),
        "tools_herdadas": herdadas,
        "mensagem": mensagem_herdadas(len(herdadas), len(liberadas)),
    }


def mensagem_herdadas(herdadas: int, liberadas: int) -> str:
    """Texto do aviso (I1), igual na CLI e no front."""
    return f"{herdadas} de {liberadas} com classificação herdada"
