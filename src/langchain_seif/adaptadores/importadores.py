"""Importadores de mão única (S6b itens 4 e 5): só leem a origem.

``importar_invariantes``: lê um Product Invariant Registry (``SEIF-PIR-v1``: frontmatter YAML e
corpo JSON com ``invariants[{id, statement, status, tier, forbids_patterns, source}]``) e cria
as invariantes que faltam no projeto. Abre o arquivo só para leitura e nunca grava em
``.seif/``. Uma invariante que já existe com outro enunciado é um conflito: não é alterada.
As importadas não têm ``regras`` executáveis (``forbids_patterns`` vale para texto), então o
preflight as relata como ``INVARIANTE_NAO_EXECUTAVEL`` até o operador escrever as regras.

``propor_importacao``: etapas 1 e 2 do importador de projeto existente. A etapa 1 é o
inventário de ``seif ctx migration scan`` (somente leitura; o motor já omite segredos,
symlinks e pastas ocultas). A etapa 2 lê **só** os arquivos do inventário que casam com a
lista permitida abaixo e propõe persona, regras e fontes. Nada é aplicado: a proposta vai
para ``.langchain-seif/propostas/`` e cada fonte proposta nasce em quarentena quando o
operador a cadastrar.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.contexto import secoes_markdown

PROTOCOLO_PIR = "SEIF-PIR-v1"
ID_INVARIANTE = re.compile(r"^INV-[A-Z0-9][A-Z0-9-]*$")
LIMITE_REGISTRO = 2_000_000
LIMITE_ARQUIVO = 200_000
LIMITE_TRECHO = 4000

PERSONA = ("AGENTS.md", "CLAUDE.md", "*/AGENTS.md", "**/system-prompt*.md", "**/*prompt*.md", "**/*prompt*.txt")
REGRAS = ("README.md", "CONTRIBUTING.md", "docs/*.md", "docs/**/*.md", "policies/**/*.md", "rules/**/*.md")
FONTES = (".mcp.json", "mcp.json", "**/mcp.json", ".cursor/mcp.json")


class RegistroInvalido(ValueError):
    pass


# --------------------------------------------------------------------------- invariantes


def ler_registro_invariantes(caminho: Path | str) -> tuple[list[dict[str, Any]], str]:
    """``(invariantes, sha256)`` de um registro ``SEIF-PIR-v1``; não escreve nada."""
    arquivo = Path(caminho)
    if not arquivo.is_file():
        raise RegistroInvalido(f"registro inexistente: {arquivo}")
    if arquivo.stat().st_size > LIMITE_REGISTRO:
        raise RegistroInvalido("registro grande demais")
    with arquivo.open("rb") as entrada:  # só leitura
        dados = entrada.read()
    texto = dados.decode("utf-8")
    if not texto.startswith("---\n"):
        raise RegistroInvalido("registro sem frontmatter SEIF")
    cabecalho, separador, corpo = texto[4:].partition("\n---\n")
    if not separador:
        raise RegistroInvalido("frontmatter sem fechamento")
    try:
        meta = yaml.safe_load(cabecalho) or {}
        documento = json.loads(corpo)
    except (yaml.YAMLError, ValueError) as exc:
        raise RegistroInvalido(f"registro ilegível: {type(exc).__name__}") from exc
    if not isinstance(meta, dict) or meta.get("protocol") != PROTOCOLO_PIR:
        raise RegistroInvalido(f"protocolo esperado: {PROTOCOLO_PIR}")
    invariantes = documento.get("invariants") if isinstance(documento, dict) else None
    if not isinstance(invariantes, list):
        raise RegistroInvalido("corpo sem 'invariants'")
    saida = []
    for item in invariantes:
        if not isinstance(item, dict) or not ID_INVARIANTE.fullmatch(str(item.get("id") or "")):
            raise RegistroInvalido(f"invariante com id inválido: {item.get('id') if isinstance(item, dict) else item!r}")
        if not isinstance(item.get("statement"), str) or not item["statement"].strip():
            raise RegistroInvalido(f"{item['id']}: sem statement")
        padroes = item.get("forbids_patterns") or []
        if not isinstance(padroes, list) or not all(isinstance(p, str) for p in padroes):
            raise RegistroInvalido(f"{item['id']}: forbids_patterns inválido")
        saida.append({
            "codigo": item["id"], "enunciado": item["statement"].strip(),
            "status": str(item.get("status") or "STARTER-UNRATIFIED")[:30],
            "tier": str(item["tier"])[:30] if item.get("tier") else None, "forbids_patterns": list(padroes),
        })
    return saida, "sha256:" + hashlib.sha256(dados).hexdigest()


def importar_invariantes(sessao: Session, caminho: Path | str) -> dict[str, Any]:
    """Cria as invariantes do registro que faltam; conflitos e existentes ficam como estão."""
    from langchain_seif.models import Invariante

    invariantes, digest = ler_registro_invariantes(caminho)
    criadas, existentes, conflitos = [], [], []
    for dado in invariantes:
        atual = sessao.scalar(select(Invariante).where(Invariante.codigo == dado["codigo"]))
        if atual is None:
            sessao.add(Invariante(**dado, regras=[], origem=f"pir:{Path(caminho).name}@{digest}"))
            criadas.append(dado["codigo"])
        elif atual.enunciado == dado["enunciado"]:
            existentes.append(dado["codigo"])
        else:
            conflitos.append(dado["codigo"])
    sessao.commit()
    return {"registro": Path(caminho).name, "sha256": digest, "criadas": criadas, "existentes": existentes,
            "conflitos": conflitos, "executaveis": 0}


# --------------------------------------------------------------------------- projeto existente


def _casa(relativo: str, padroes: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(relativo, p) or PurePosixPath(relativo).match(p) for p in padroes)


def _ler_permitido(origem: Path, relativo: str) -> bytes | None:
    puro = PurePosixPath(relativo)
    if puro.is_absolute() or ".." in puro.parts:
        return None
    alvo = origem.joinpath(*puro.parts)
    if alvo.is_symlink() or not alvo.is_file() or not alvo.resolve().is_relative_to(origem):
        return None
    if alvo.stat().st_size > LIMITE_ARQUIVO:
        return None
    return alvo.read_bytes()


def _fontes_de_mcp(relativo: str, dados: bytes) -> list[dict[str, Any]]:
    try:
        documento = json.loads(dados.decode("utf-8"))
    except ValueError:
        return []
    servidores = documento.get("mcpServers") if isinstance(documento, dict) else None
    if not isinstance(servidores, dict):
        return []
    propostas = []
    for nome, cfg in sorted(servidores.items()):
        if not isinstance(cfg, dict):
            continue
        tipo = "mcp-http" if cfg.get("url") else "mcp-stdio"
        propostas.append({
            "nome": str(nome)[:100], "tipo": tipo, "origem": relativo,
            "comando": str(cfg.get("command") or "")[:300] or None,
            "args": [str(a)[:300] for a in cfg.get("args") or []][:30],
            "url": str(cfg.get("url") or "")[:500] or None,
            # Só os nomes das variáveis: o valor nunca sai da origem.
            "env_refs": sorted(str(k) for k in (cfg.get("env") or {}) if isinstance(k, str)),
            "estado": "quarentena", "confianca": "terceiro",
        })
    return propostas


def propor_importacao(
    pasta: Path | str, *, inventario: dict[str, Any] | None = None, raiz: Path | None = None,
) -> dict[str, Any]:
    """Etapas 1 e 2: inventário somente leitura e proposta de persona, regras e fontes."""
    origem = Path(pasta).resolve()
    if not origem.is_dir():
        raise ValueError(f"pasta inexistente: {origem}")
    if inventario is None:
        from langchain_seif.adaptadores.seif_ctx import rodar_ctx

        inventario = rodar_ctx(("migration", "scan"), [str(origem)], cwd=origem)
    if not isinstance(inventario, dict) or inventario.get("schema") != "seif.migration-inventory.v1":
        raise ValueError("inventário do seif ctx migration scan inválido")
    persona, regras, fontes, lidos = [], [], [], []
    for entrada in inventario.get("entries") or []:
        relativo = str(entrada.get("path") or "")
        alvo = "persona" if _casa(relativo, PERSONA) else "regras" if _casa(relativo, REGRAS) else (
            "fontes" if _casa(relativo, FONTES) else None)
        if alvo is None:
            continue
        dados = _ler_permitido(origem, relativo)
        if dados is None:
            continue
        lidos.append(relativo)
        digest = "sha256:" + hashlib.sha256(dados).hexdigest()
        texto = dados.decode("utf-8", errors="replace")
        if alvo == "persona":
            persona.append({"arquivo": relativo, "sha256": digest, "trecho": texto[:LIMITE_TRECHO],
                            "truncado": len(texto) > LIMITE_TRECHO})
        elif alvo == "regras":
            regras.append({"arquivo": relativo, "sha256": digest, "secoes": secoes_markdown(texto),
                           "destino_sugerido": f"context/_comum/{PurePosixPath(relativo).name}"})
        else:
            fontes.extend(_fontes_de_mcp(relativo, dados))
    proposta = {
        "formato": "seif-importacao-proposta", "versao": 1, "estado": "proposta",
        "origem": {"nome": origem.name, "digest": (inventario.get("source") or {}).get("digest")},
        "etapa_1": {"arquivos": len(inventario.get("entries") or []),
                    "omitidos": len(inventario.get("omitted") or []),
                    "detectado": inventario.get("detected") or {},
                    "sinais_de_seguranca": inventario.get("securitySignals") or []},
        "etapa_2": {"persona": persona, "regras": regras, "fontes": fontes, "arquivos_lidos": lidos},
        "proximo_passo": "Revisar; cadastrar as fontes (nascem em quarentena), criar o perfil de papel "
                         "e copiar as regras para context/ com aceite do operador.",
    }
    if raiz is not None:
        from langchain_seif.config import pasta_estado

        destino = pasta_estado(raiz) / "propostas" / f"importacao-{_slug(origem.name)}.json"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(proposta, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        proposta["arquivo"] = destino.relative_to(raiz).as_posix()
    return proposta


def _slug(nome: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", nome.lower()).strip("-") or "projeto"
