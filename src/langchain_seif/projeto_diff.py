"""Comparação somente leitura entre arquivos do projeto e seu índice SQLite."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from langchain_seif.catalog_sync import _carregar_catalogo, _carregar_json, _nome_tool_cli
from langchain_seif.projects import _carregar_manifesto, _encontrar_manifesto
from langchain_seif.services.fontes import calcular_contrato_digest


def _mudanca(tipo: str, identificador: str, **campos: Any) -> dict[str, Any]:
    return {"tipo": tipo, "identificador": identificador, **campos}


def comparar_projeto(caminho: str | Path | None = None) -> dict[str, Any]:
    """Compara fontes, decisões e referências de release sem abrir/escrever o SQLite."""
    manifesto = _encontrar_manifesto(caminho)
    raiz = manifesto.parent
    dados_projeto = _carregar_manifesto(manifesto)
    caminhos = {
        "comandos": raiz / "fontes" / "seif",
        "liberacoes": raiz / "liberacoes.yaml",
        "toolkits": raiz / "releases",
        "skills": raiz / "skills",
        "grafos": raiz / "grafos",
    }
    areas: dict[str, dict[str, Any]] = {
        nome: {"comparavel": True, "mudancas": []}
        for nome in ("comandos", "relacoes", "liberacoes", "efeitos", "toolkits", "skills", "grafos")
    }
    from langchain_seif.config import pasta_estado

    banco = pasta_estado(raiz) / "projeto.sqlite"
    if not banco.is_file():
        for area in areas.values():
            area["mudancas"].append(_mudanca("banco_ausente", str(banco)))
        return {"projeto": dados_projeto["nome"], "diferente": True, "areas": areas}

    catalogo: dict[str, Any] = {"NOS": [], "ARISTAS": []}
    mcp_tools: list[dict[str, Any]] = []
    fontes_dir = caminhos["comandos"]
    if fontes_dir.is_dir():
        catalogo = _carregar_catalogo(fontes_dir)
        probe = _carregar_json(fontes_dir / "mcp-tools.json")
        if isinstance(probe, list):
            mcp_tools = [item for item in probe if isinstance(item, dict) and item.get("name")]
    esperados = {
        item["id"] for item in catalogo["NOS"]
        if item.get("nivel") == 4 and item.get("id")
    }
    esperados.update(item["name"] for item in mcp_tools)
    ferramentas_mcp = {item["name"]: item for item in mcp_tools}
    contratos_arquivo: dict[str, str] = {}
    nomes_tool_usados: set[str] = set()
    for item in catalogo["NOS"]:
        if item.get("nivel") != 4 or not item.get("id"):
            continue
        nome = item["id"]
        if item.get("super") == "mcp" and item.get("tipo") == "tool":
            probe = ferramentas_mcp.get(nome)
            nome_tool = probe.get("name") if probe else nome
            descricao = probe.get("description", item.get("desc", "")) if probe else item.get("desc", "")
            schema = probe.get("inputSchema") if probe else None
            contratos_arquivo[nome] = calcular_contrato_digest(nome_tool, descricao, schema)
        else:
            nome_tool = _nome_tool_cli(nome, nomes_tool_usados)
            contratos_arquivo[nome] = calcular_contrato_digest(
                nome_tool or nome, item.get("desc", ""), None
            )
    for nome, probe in ferramentas_mcp.items():
        if nome not in contratos_arquivo:
            contratos_arquivo[nome] = calcular_contrato_digest(
                nome, probe.get("description", ""), probe.get("inputSchema")
            )

    with sqlite3.connect(f"{banco.as_uri()}?mode=ro", uri=True) as conexao:
        conexao.row_factory = sqlite3.Row
        comandos_db = conexao.execute(
            """SELECT c.id, c.nome, c.nome_tool, c.executor, c.liberacao,
                      c.efeito, c.efeito_classificado, c.contrato_digest,
                      f.nome AS fonte
               FROM comando c LEFT JOIN fonte f ON f.id=c.fonte_id"""
        ).fetchall()
        comando_por_nome = {item["nome"]: item for item in comandos_db}
        ids_proprios = {item["nome"] for item in comandos_db if item["fonte"] in {
            "seif", "seif-cli", "seif-context"
        }}
        for nome in sorted(esperados - ids_proprios):
            areas["comandos"]["mudancas"].append(_mudanca("somente_arquivo", nome))
        for nome in sorted(ids_proprios - esperados):
            areas["comandos"]["mudancas"].append(_mudanca("somente_banco", nome))
        for nome in sorted(ids_proprios & esperados):
            comando = comando_por_nome.get(nome)
            digest_proposto = contratos_arquivo.get(nome)
            if comando and digest_proposto and comando["contrato_digest"] != digest_proposto:
                areas["comandos"]["mudancas"].append(_mudanca(
                    "contrato_divergente", nome,
                    contrato_digest_arquivo=digest_proposto,
                    contrato_digest_banco=comando["contrato_digest"],
                ))

        if comando_por_nome:
            relacoes_db = conexao.execute(
                """SELECT origem.nome AS origem, destino.nome AS destino, r.tipo
                   FROM relacao r
                   JOIN comando origem ON origem.id=r.origem_id
                   JOIN comando destino ON destino.id=r.destino_id"""
            ).fetchall()
        else:
            relacoes_db = []
        relacoes_db_set = {
            (item["origem"], item["destino"])
            for item in relacoes_db if item["tipo"] == "fluxo"
            and item["origem"] in esperados and item["destino"] in esperados
        }
        relacoes_arquivo = {
            (item.get("from"), item.get("to"))
            for item in catalogo["ARISTAS"]
            if item.get("from") and item.get("to")
        }
        for origem, destino in sorted(relacoes_arquivo - relacoes_db_set):
            areas["relacoes"]["mudancas"].append(
                _mudanca("somente_arquivo", f"{origem} -> {destino}")
            )
        for origem, destino in sorted(relacoes_db_set - relacoes_arquivo):
            areas["relacoes"]["mudancas"].append(
                _mudanca("somente_banco", f"{origem} -> {destino}")
            )

        liberacoes = (
            yaml.safe_load(caminhos["liberacoes"].read_text(encoding="utf-8")) or {}
            if caminhos["liberacoes"].is_file()
            else {}
        )
        registros = liberacoes.get("liberacoes", []) if isinstance(liberacoes, dict) else []
        for registro in registros if isinstance(registros, list) else []:
            if not isinstance(registro, dict):
                continue
            nome = registro.get("nome", "")
            fonte = registro.get("fonte", "")
            comando = next((item for item in comandos_db if
                item["fonte"] == fonte and (item["nome_tool"] or item["nome"]) == nome), None)
            atual = comando["liberacao"] if comando else None
            classificado = bool(comando["efeito_classificado"]) if comando else None
            if atual != registro.get("estado") or classificado != registro.get("efeito_classificado"):
                areas["liberacoes"]["mudancas"].append(_mudanca(
                    "divergente", f"{fonte}:{nome}",
                    estado_arquivo=registro.get("estado"), estado_banco=atual,
                    efeito_classificado_arquivo=registro.get("efeito_classificado"),
                    efeito_classificado_banco=classificado,
                ))

        for arquivo in sorted((raiz / "fontes").rglob("efeitos.yaml")) if (raiz / "fontes").is_dir() else []:
            documento = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
            itens = documento.get("classificacoes", {}) if isinstance(documento, dict) else {}
            if isinstance(itens, dict):
                itens = [dict(valor, nome=valor.get("nome", nome)) for nome, valor in itens.items()]
            for item in itens if isinstance(itens, list) else []:
                if not isinstance(item, dict):
                    continue
                tipos_fontes = {"mcp": {"seif", "seif-context"}, "cli": {"seif", "seif-cli"}}
                nome, tipo = item.get("nome"), item.get("tipo")
                comando = next((cmd for cmd in comandos_db if
                    cmd["nome_tool"] == nome or cmd["nome"] == nome
                    if cmd["executor"] == tipo and cmd["fonte"] in tipos_fontes.get(tipo, set())), None)
                if comando and comando["efeito"] != item.get("efeito"):
                    areas["efeitos"]["mudancas"].append(_mudanca(
                        "divergente", str(nome), efeito_arquivo=item.get("efeito"),
                        efeito_banco=comando["efeito"],
                    ))

        toolkits_db = {
            row[0] for row in conexao.execute("SELECT nome FROM toolkit").fetchall()
        }
    releases = sorted(caminhos["toolkits"].glob("*.json"))
    release = json.loads(releases[-1].read_text(encoding="utf-8")) if releases else None
    if release:
        toolkits_release = {str(item.get("id")) for item in release.get("toolkits", [])}
        for nome in sorted(toolkits_release - toolkits_db):
            areas["toolkits"]["mudancas"].append(_mudanca("somente_release", nome))
        for nome in sorted(toolkits_db - toolkits_release):
            areas["toolkits"]["mudancas"].append(_mudanca("somente_banco", nome))
    else:
        areas["toolkits"]["comparavel"] = False
        areas["toolkits"]["referencia"] = "Nenhum ReleaseManifest disponível."

    skills_disponiveis = {
        pasta.name for pasta in caminhos["skills"].iterdir()
        if pasta.is_dir() and (pasta / "SKILL.md").is_file()
    } if caminhos["skills"].is_dir() else set()
    if release:
        skills_release = {str(item.get("id")) for item in release.get("skills", [])}
        for nome in sorted(skills_disponiveis - skills_release):
            areas["skills"]["mudancas"].append(_mudanca("somente_arquivo", nome))
        for nome in sorted(skills_release - skills_disponiveis):
            areas["skills"]["mudancas"].append(_mudanca("somente_release", nome))
    else:
        areas["skills"]["comparavel"] = False
        areas["skills"]["referencia"] = "Nenhum ReleaseManifest disponível."

    if release:
        refs_grafo = {str(item.get("id")): item.get("pin", {}).get("valor")
                      for item in release.get("grafos", [])}
        for nome, pin in refs_grafo.items():
            arquivo = caminhos["grafos"] / f"{nome}.yaml"
            atual = "sha256:" + hashlib.sha256(arquivo.read_bytes()).hexdigest() if arquivo.is_file() else None
            if atual != pin:
                areas["grafos"]["mudancas"].append(_mudanca(
                    "divergente", nome, pin_release=pin, pin_arquivo=atual
                ))
    else:
        areas["grafos"]["comparavel"] = False
        areas["grafos"]["referencia"] = "Nenhum ReleaseManifest disponível."

    diferente = any(area["mudancas"] for area in areas.values())
    return {"projeto": dados_projeto["nome"], "diferente": bool(diferente), "areas": areas}
