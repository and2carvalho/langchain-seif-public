"""Manifestos de fontes de ferramentas, digest de contrato e importação (MCP e CLI)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.orm import Session

from langchain_seif.canonico import digest_json
from langchain_seif.config import validar_comando_fonte_permitido
from langchain_seif.models import Categoria, Comando, Fonte
from langchain_seif.schemas_tools import SchemaSeifError, assert_seif_schema_subset
from langchain_seif.services.catalogo import ErroImportacaoFonte, obter_fonte

ROOT = Path(__file__).resolve().parent.parent
FONTES_DIR = ROOT / "fontes"


def calcular_contrato_digest(
    nome: str,
    descricao: str = "",
    input_schema: dict[str, Any] | None = None,
) -> str:
    """Calcula o sha256 canônico de nome + descrição + inputSchema."""
    return digest_json({"nome": nome, "descricao": descricao or "", "inputSchema": input_schema or {}})


def sugerir_efeito_por_anotacoes(annotations: dict[str, Any] | None) -> str:
    """Sugere efeito a partir das anotações declaradas pelo servidor MCP.

    Anotações são apenas proposta; nunca liberam nem classificam sem revisão humana.
    Uma tool sem readOnlyHint=True é sempre sugerida como 'write'.
    """
    if isinstance(annotations, dict) and (
        annotations.get("readOnlyHint") is True or annotations.get("read_only_hint") is True
    ):
        return "read"
    return "write"


def _carregar_yaml(caminho: Path) -> dict[str, Any]:
    if not caminho.exists():
        return {}
    return yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}


def _gravar_yaml(caminho: Path, dados: dict[str, Any]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(
        yaml.safe_dump(dados, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _dir_fonte_do_comando(comando: Comando, fontes_dir: Path) -> Path:
    if comando.fonte is not None:
        nome = comando.fonte.nome
        if nome in ("seif", "seif-context", "seif-cli"):
            return fontes_dir / "seif"
        return fontes_dir / nome
    return fontes_dir / "seif"


def _fontes_base(fontes_dir: Path | None) -> Path:
    if fontes_dir is not None:
        return fontes_dir
    from langchain_seif.config import get_settings
    from langchain_seif.projects import get_project_root

    caminho = Path(get_settings().FONTES_DIR)
    if not caminho.is_absolute():
        raiz_projeto = get_project_root()
        return (raiz_projeto or ROOT) / caminho
    return caminho


def registrar_classificacao_em_manifesto(
    comando: Comando,
    *,
    efeito: str | None = None,
    aprovacao: str | None = None,
    motivo: str | None = None,
    revisor: str | None = None,
    fontes_dir: Path | None = None,
) -> Path | None:
    """Grava a classificação humana em ``fontes/<id>/efeitos.yaml``."""
    base = _fontes_base(fontes_dir)
    pasta = _dir_fonte_do_comando(comando, base)
    if not pasta.exists():
        return None

    arquivo = pasta / "efeitos.yaml"
    dados = _carregar_yaml(arquivo)
    chave = comando.nome_tool or comando.nome
    dados.setdefault("versao", 1)
    dados.setdefault("padroes", {})
    classificacoes = dados.get("classificacoes") or {}
    if isinstance(classificacoes, list):
        classificacoes = {item.get("nome"): item for item in classificacoes}
    else:
        classificacoes = dict(classificacoes)
    classificacoes[chave] = {
        "tipo": comando.executor,
        "nome": chave,
        "efeito": efeito or comando.efeito,
        "aprovacao": aprovacao or comando.aprovacao,
        "motivo": motivo or "",
        "revisor": revisor or "operador",
        "data": datetime.now(UTC).isoformat(),
    }
    dados["classificacoes"] = classificacoes
    _gravar_yaml(arquivo, dados)
    return arquivo


def escrever_manifesto_fonte(
    fonte: Fonte,
    instantaneo: list[dict[str, Any]],
    *,
    fontes_dir: Path | None = None,
    preservar_fonte_yaml: bool = False,
) -> Path:
    """Escreve/atualiza ``fontes/<id>/`` com fonte.yaml, instantaneo.json, efeitos.yaml, verbos.yaml."""
    base = _fontes_base(fontes_dir)
    pasta = base / fonte.nome
    pasta.mkdir(parents=True, exist_ok=True)

    fonte_yaml_path = pasta / "fonte.yaml"
    if not (preservar_fonte_yaml and fonte_yaml_path.exists()):
        tipo = fonte.tipo or ("mcp-http" if fonte.transporte == "http" else "mcp-stdio")
        fonte_meta: dict[str, Any] = {
            "id": fonte.nome,
            "tipo": tipo,
            "confianca": fonte.confianca,
            "env_refs": list(fonte.env_refs or []),
        }
        if tipo in ("mcp-stdio", "cli") or fonte.transporte == "stdio":
            fonte_meta["binario"] = fonte.binario or fonte.comando
            fonte_meta["comando"] = fonte.binario or fonte.comando
            fonte_meta["args"] = list(fonte.args or [])
        else:
            fonte_meta["url"] = fonte.url
        _gravar_yaml(fonte_yaml_path, fonte_meta)

    (pasta / "instantaneo.json").write_text(
        json.dumps(instantaneo, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    efeitos_path = pasta / "efeitos.yaml"
    efeitos = _carregar_yaml(efeitos_path)
    efeitos.setdefault("versao", 1)
    efeitos.setdefault("padroes", {})
    efeitos["padroes"].setdefault(
        "mcp",
        {
            "efeito": "write",
            "aprovacao": "humana",
            "motivo": "Fonte nova permanece negada até revisão individual.",
            "revisor": "sistema",
            "data": None,
        },
    )
    efeitos["padroes"].setdefault(
        "cli",
        {
            "efeito": "write",
            "aprovacao": "humana",
            "motivo": "Fonte nova permanece negada até revisão individual.",
            "revisor": "sistema",
            "data": None,
        },
    )
    efeitos.setdefault("classificacoes", {})
    efeitos["propostas"] = {
        item["name"]: {
            "efeito_sugerido": item["efeito_sugerido"],
            "contrato_digest": item["contrato_digest"],
            "aprovacao_sugerida": item.get("aprovacao_sugerida", "humana"),
            "readOnlyHint": (item.get("annotations") or {}).get("readOnlyHint"),
        }
        for item in instantaneo
    }
    _gravar_yaml(efeitos_path, efeitos)

    verbos_path = pasta / "verbos.yaml"
    if not verbos_path.exists():
        _gravar_yaml(verbos_path, {"cli_verbos": {}})

    return pasta


def _obter_ou_criar_categoria_fonte(
    sessao: Session, fonte: Fonte, *, super_grupo: str, prefixo: str
) -> Categoria:
    nome_cat = f"{prefixo}: {fonte.nome}"
    cat = (
        sessao.query(Categoria)
        .filter_by(super_grupo=super_grupo, nome=nome_cat)
        .first()
    )
    if cat is None:
        cat = Categoria(nome=nome_cat, super_grupo=super_grupo)
        sessao.add(cat)
        sessao.flush()
    return cat


def _carregar_comandos_cli_declarados(
    fonte: Fonte, fontes_dir: Path | None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    base = _fontes_base(fontes_dir)
    pasta = base / fonte.nome
    fonte_yaml_path = pasta / "fonte.yaml"
    manifesto: dict[str, Any] = {}
    if fonte_yaml_path.exists():
        try:
            manifesto = yaml.safe_load(fonte_yaml_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ErroImportacaoFonte(
                f"Manifesto inválido para fonte CLI '{fonte.nome}': {exc}"
            ) from exc

    comandos_cfg = manifesto.get("comandos")
    if comandos_cfg is None and isinstance(fonte.config, dict):
        comandos_cfg = fonte.config.get("comandos")
    if not isinstance(comandos_cfg, list) or not comandos_cfg:
        raise ErroImportacaoFonte(
            f"Fonte CLI '{fonte.nome}' não possui comandos declarados em {fonte_yaml_path}."
        )

    binario_fonte = fonte.binario or fonte.comando
    binario_yaml = manifesto.get("binario") or manifesto.get("comando")
    if binario_yaml and binario_fonte and str(binario_yaml) != str(binario_fonte):
        raise ErroImportacaoFonte(
            f"Binário do manifesto ({binario_yaml!r}) diverge da fonte ({binario_fonte!r})."
        )
    return comandos_cfg, manifesto


def digest_item_cli(item: dict[str, Any]) -> tuple[str, str]:
    """``(nome_tool, contrato_digest)`` de um comando declarado de fonte CLI (sem validar)."""
    nome_raw = str(item.get("nome") or item.get("nome_tool") or "").strip()
    nome_tool = str(item.get("nome_tool") or nome_raw).strip()
    cli_verbo = str(item.get("cli_verbo") or nome_raw).strip()
    flags_raw = item.get("flags") or ""
    flags_str = " ".join(str(f) for f in flags_raw) if isinstance(flags_raw, list) else str(flags_raw)
    input_schema = item.get("args_schema") or item.get("input_schema")
    descricao = str(item.get("descricao") or "")
    return nome_tool, calcular_contrato_digest(
        nome_tool, f"{descricao}|verbo:{cli_verbo}|flags:{flags_str}", input_schema
    )


def _importar_fonte_cli(
    sessao: Session,
    fonte: Fonte,
    *,
    fontes_dir: Path | None = None,
) -> dict[str, Any]:
    binario = fonte.binario or fonte.comando
    args = list(fonte.args or [])
    validar_comando_fonte_permitido("cli", binario, args)

    itens_yaml, manifesto = _carregar_comandos_cli_declarados(fonte, fontes_dir)
    flags_proibidas_yaml = manifesto.get("flags_proibidas")
    if isinstance(flags_proibidas_yaml, list):
        cfg = dict(fonte.config or {})
        cfg["flags_proibidas"] = [str(f) for f in flags_proibidas_yaml]
        fonte.config = cfg

    cat = _obter_ou_criar_categoria_fonte(
        sessao, fonte, super_grupo="cli", prefixo="CLI"
    )
    importadas = 0
    atualizadas = 0
    em_deriva: list[str] = []
    instantaneo: list[dict[str, Any]] = []

    for item in itens_yaml:
        if not isinstance(item, dict):
            continue
        nome_raw = str(item.get("nome") or item.get("nome_tool") or "").strip()
        nome_tool = str(item.get("nome_tool") or nome_raw).strip()
        cli_verbo = str(item.get("cli_verbo") or nome_raw).strip()
        if not nome_tool or not cli_verbo:
            raise ErroImportacaoFonte(
                f"Comando declarado inválido na fonte CLI '{fonte.nome}': exige nome_tool e cli_verbo."
            )
        validar_comando_fonte_permitido("cli", binario, args, verbo=cli_verbo)

        desc_completa = str(item.get("descricao") or "")
        desc_curta = desc_completa[:300]
        flags_raw = item.get("flags") or ""
        flags_str = (
            " ".join(str(f) for f in flags_raw)
            if isinstance(flags_raw, list)
            else str(flags_raw)
        )
        input_schema = item.get("args_schema") or item.get("input_schema")
        if input_schema is not None:
            try:
                assert_seif_schema_subset(input_schema)
            except SchemaSeifError as exc:
                raise ErroImportacaoFonte(
                    f"Esquema inválido em '{nome_tool}': {exc}"
                ) from exc

        efeito_prop = str(item.get("efeito") or "write")
        aprov_prop = str(item.get("aprovacao") or "humana")
        saida_nc = bool(item.get("saida_nao_confiavel", False))
        aceita_fim = bool(item.get("aceita_fim_opcoes", True))
        anotacoes = {
            "aceita_fim_opcoes": aceita_fim,
            "proposta_efeito": efeito_prop,
            "proposta_aprovacao": aprov_prop,
        }
        digest = digest_item_cli(item)[1]

        instantaneo.append(
            {
                "name": nome_tool,
                "cli_verbo": cli_verbo,
                "flags": flags_str,
                "description": desc_completa,
                "inputSchema": input_schema,
                "annotations": anotacoes,
                "efeito_sugerido": efeito_prop if efeito_prop in ("read", "write") else "write",
                "aprovacao_sugerida": aprov_prop if aprov_prop in ("humana", "nenhuma") else "humana",
                "contrato_digest": digest,
            }
        )

        cmd = (
            sessao.query(Comando)
            .filter(
                (Comando.nome_tool == nome_tool)
                | ((Comando.fonte_id == fonte.id) & (Comando.nome == nome_raw))
            )
            .first()
        )
        if cmd is None:
            # Regra: negar por padrão; efeito presumido 'write', quarentena até classificação humana.
            cmd = Comando(
                nome=nome_raw[:300],
                nome_tool=nome_tool[:64],
                executor="cli",
                cli_verbo=cli_verbo[:100],
                fonte_id=fonte.id,
                liberacao="quarentena",
                efeito_classificado=False,
                efeito="write",
                aprovacao="humana",
                saida_nao_confiavel=saida_nc,
                contrato_digest=digest,
                input_schema=input_schema,
                annotations=anotacoes,
                descricao=desc_curta,
                flags=flags_str,
                categoria_id=cat.id,
            )
            sessao.add(cmd)
            importadas += 1
        else:
            if cmd.contrato_digest is not None and cmd.contrato_digest != digest:
                cmd.liberacao = "quarentena"
                cmd.efeito_classificado = False
                em_deriva.append(nome_tool)
            cmd.cli_verbo = cli_verbo[:100]
            cmd.flags = flags_str
            cmd.descricao = desc_curta
            cmd.input_schema = input_schema
            cmd.annotations = anotacoes
            cmd.saida_nao_confiavel = saida_nc
            cmd.contrato_digest = digest
            cmd.fonte_id = fonte.id
            atualizadas += 1

    sessao.flush()
    sessao.commit()
    pasta = escrever_manifesto_fonte(
        fonte, instantaneo, fontes_dir=fontes_dir, preservar_fonte_yaml=True
    )
    return {
        "fonte_id": fonte.id,
        "fonte_nome": fonte.nome,
        "importadas": importadas,
        "atualizadas": atualizadas,
        "em_deriva": em_deriva,
        "manifesto_dir": str(pasta),
    }


def importar_fonte(
    sessao: Session,
    fonte_id: int,
    *,
    tools_descobertas: list[dict[str, Any]] | None = None,
    fontes_dir: Path | None = None,
) -> dict[str, Any]:
    """Importa tools de uma fonte (MCP ou CLI declarativa) em quarentena e grava manifesto.

    Regras:
    - Toda tool nova nasce com ``liberacao='quarentena'``, ``efeito='write'``,
      ``efeito_classificado=False``, ``aprovacao='humana'``.
    - Anotações (ex: ``readOnlyHint``) ou efeitos declarados são guardados apenas como proposta.
    - Na reimportação, mudança no ``contrato_digest`` devolve a tool a ``quarentena``
      e ``efeito_classificado=False``.
    """
    fonte = obter_fonte(sessao, fonte_id)

    if fonte.tipo == "cli":
        return _importar_fonte_cli(sessao, fonte, fontes_dir=fontes_dir)
    if fonte.tipo not in ("mcp-stdio", "mcp-http"):
        raise ErroImportacaoFonte(
            f"Importação automática não suportada para fonte '{fonte.nome}' (tipo={fonte.tipo!r})."
        )

    if tools_descobertas is None:
        from fastmcp.exceptions import FastMCPError
        from mcp.shared.exceptions import MCPError

        from langchain_seif.tools.mcp_provider import listar_tools_fonte

        try:
            tools_descobertas = listar_tools_fonte(fonte)
        except (
            OSError,
            TimeoutError,
            RuntimeError,
            ValueError,
            LookupError,
            FastMCPError,
            MCPError,
        ) as exc:
            raise ErroImportacaoFonte(
                f"Falha ao conectar/listar tools da fonte '{fonte.nome}': {exc}"
            ) from exc

    cat = _obter_ou_criar_categoria_fonte(
        sessao, fonte, super_grupo="mcp", prefixo="MCP"
    )
    importadas = 0
    atualizadas = 0
    em_deriva: list[str] = []
    instantaneo: list[dict[str, Any]] = []

    for tool in tools_descobertas:
        nome = str(tool["name"])
        desc_completa = str(tool.get("description") or "")
        desc_curta = desc_completa[:300]
        input_schema = tool.get("inputSchema") or tool.get("input_schema") or {
            "type": "object",
            "properties": {},
        }
        annotations = tool.get("annotations")
        digest = calcular_contrato_digest(nome, desc_completa, input_schema)
        efeito_sugerido = sugerir_efeito_por_anotacoes(annotations)

        instantaneo.append(
            {
                "name": nome,
                "description": desc_completa,
                "inputSchema": input_schema,
                "annotations": annotations,
                "efeito_sugerido": efeito_sugerido,
                "contrato_digest": digest,
            }
        )

        cmd = (
            sessao.query(Comando)
            .filter(
                (Comando.nome_tool == nome)
                | ((Comando.fonte_id == fonte.id) & (Comando.nome == nome))
            )
            .first()
        )

        if cmd is None:
            cmd = Comando(
                nome=nome[:300],
                nome_tool=nome[:64],
                executor="mcp",
                cli_verbo=None,
                fonte_id=fonte.id,
                liberacao="quarentena",
                efeito_classificado=False,
                efeito="write",
                aprovacao="humana",
                saida_nao_confiavel=False,
                contrato_digest=digest,
                input_schema=input_schema,
                annotations=annotations,
                descricao=desc_curta,
                categoria_id=cat.id,
            )
            sessao.add(cmd)
            importadas += 1
        else:
            if cmd.contrato_digest is not None and cmd.contrato_digest != digest:
                cmd.liberacao = "quarentena"
                cmd.efeito_classificado = False
                em_deriva.append(nome)
            cmd.descricao = desc_curta
            cmd.input_schema = input_schema
            cmd.annotations = annotations
            cmd.contrato_digest = digest
            cmd.fonte_id = fonte.id
            atualizadas += 1

    sessao.flush()
    sessao.commit()

    pasta = escrever_manifesto_fonte(fonte, instantaneo, fontes_dir=fontes_dir)
    return {
        "fonte_id": fonte.id,
        "fonte_nome": fonte.nome,
        "importadas": importadas,
        "atualizadas": atualizadas,
        "em_deriva": em_deriva,
        "manifesto_dir": str(pasta),
    }
