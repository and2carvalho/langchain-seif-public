"""
scripts/sync_catalog.py

Sincroniza o catalogo de comandos/tools do SEIF no banco de dados (Fase 1a).

Fontes:
  - seed/taxonomia.yaml e seed/catalogo/*.json
  - seed/mcp-tools.json       (tools/list REAL: name, description, inputSchema)
  - seed/efeitos.yaml         (classificação unificada e auditável)
  - seed/cli_verbos.yaml      (mapeamento tool -> verbo CLI completo, issue #539)
  - ../../seif-cli/docs/reference/mcp-tools.md  (coluna "Maps to", fallback)

Regras do seed:
  - executor='mcp' + servidor_mcp_id para tools MCP (fonte: mcp-tools.json)
  - executor='cli' + cli_verbo para comandos CLI (fonte: HTML)
  - cli_verbo nulo com executor='mcp'  =>  mcp_only (gera issue no seif-cli)
  - efeito: lido de efeitos.yaml; padrão MCP read e CLI write
  - servico MCP começa em 'liberado'; comandos CLI começam em 'quarentena'
    com efeito_classificado=False (so sao liberados apos revisao)
  - nome_tool: para comandos CLI, 'seif_' + subcomandos com '_'
    (ex: 'seif config portable' -> 'seif_config_portable')
  - servidores MCP cadastrados com FK servidor_mcp_id; coluna 'servidor'
    textual foi removida do modelo Comando

Upsert idempotente: rodar duas vezes nao duplica linhas nem altera ids.
Nunca executa `seif ctx ... --help` (issue seif-cli#537).
Nunca escreve em .seif/ nem altera o repositorio ../seif-cli.

Uso:
    uv run python -m scripts.sync_catalog          # sincroniza
    uv run python -m scripts.sync_catalog --report  # imprime a deriva e sai 0
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

import yaml
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from langchain_seif.capacidades import garantir_capacidades_padrao
from langchain_seif.database import Base, get_engine
from langchain_seif.liberacoes import ler_liberacoes
from langchain_seif.models import (
    Categoria,
    Comando,
    Fonte,
    Relacao,
    SubGrupo,
    TipoRelacao,
)
from langchain_seif.services.fontes import calcular_contrato_digest

# ---------------------------------------------------------------------------
# Caminhos (relativos à raiz do repositorio langchain-seif)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
SEMENTE_PACOTE = Path(__file__).resolve().parent / "seed" / "seif"


def semente_seif() -> Path:
    """Seed do toolkit ``seif``: ``LANGCHAIN_SEIF_SEED_SEIF`` (pasta privada com o catálogo
    completo e auditado) ou, sem ela, o seed mínimo do pacote (formato e exemplo)."""
    import os

    bruto = os.environ.get("LANGCHAIN_SEIF_SEED_SEIF")
    if bruto and (Path(bruto).expanduser() / "taxonomia.yaml").is_file():
        return Path(bruto).expanduser().resolve()
    return SEMENTE_PACOTE
MCP_TOOLS_MD = ROOT.parent.parent / "seif-cli" / "docs" / "reference" / "mcp-tools.md"

# ---------------------------------------------------------------------------
# Utilitários de leitura
# ---------------------------------------------------------------------------


def _carregar_json(caminho: Path) -> dict | list:
    if not caminho.exists():
        return {}
    return json.loads(caminho.read_text(encoding="utf-8"))


def _carregar_yaml(caminho: Path) -> dict:
    if not caminho.exists():
        return {}
    return yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}


def _carregar_efeitos(caminho: Path) -> dict:
    """Carrega defaults e classificações do manifesto unificado."""
    dados = _carregar_yaml(caminho)
    classificacoes = {}
    itens = dados.get("classificacoes", [])
    if isinstance(itens, dict):
        itens = [dict(item, nome=item.get("nome", nome)) for nome, item in itens.items()]
    for item in itens:
        chave = (item.get("tipo"), item.get("nome"))
        if chave[0] not in {"cli", "mcp", "python"} or not chave[1]:
            raise ValueError(f"Classificação sem tipo/nome válidos em efeitos.yaml: {chave}")
        if item.get("efeito") not in {"read", "write"}:
            raise ValueError(f"Efeito inválido para {chave} em efeitos.yaml")
        if item.get("aprovacao") not in {"humana", "nenhuma"}:
            raise ValueError(f"Aprovação inválida para {chave} em efeitos.yaml")
        if not all(campo in item for campo in ("motivo", "revisor", "data")):
            raise ValueError(f"Classificação sem motivo/revisor/data em efeitos.yaml: {chave}")
        if chave in classificacoes:
            raise ValueError(f"Classificação duplicada em efeitos.yaml: {chave}")
        classificacoes[chave] = item
    return {"padroes": dados.get("padroes", {}), "classificacoes": classificacoes}


def _carregar_cli_verbos(caminho: Path) -> dict[str, str | None]:
    """Devolve {nome_tool: verbo_cli_completo|None} a partir de cli_verbos.yaml."""
    return _carregar_yaml(caminho).get("cli_verbos", {})


def _carregar_catalogo(fontes_dir: Path) -> dict:
    """Monta a visão em memória da taxonomia e dos arquivos por categoria."""
    taxonomia = _carregar_yaml(fontes_dir / "taxonomia.yaml")
    if not taxonomia:
        raise FileNotFoundError(f"taxonomia.yaml não encontrado em {fontes_dir}")
    nos: list[dict] = []
    arestas: list[dict] = []
    diretorio = fontes_dir / "catalogo"
    for arquivo in sorted(diretorio.glob("*.json")):
        dados = _carregar_json(arquivo)
        if not isinstance(dados, dict):
            raise TypeError(f"Catálogo inválido em {arquivo}: objeto esperado")
        nos.extend(dados.get("NOS", []))
        arestas.extend(dados.get("ARISTAS", []))
    if not nos:
        raise ValueError(f"Nenhum nó de catálogo encontrado em {diretorio}")
    return {
        "SUPERGRUPOS": taxonomia.get("SUPERGRUPOS", []),
        "CATEGORIAS": taxonomia.get("CATEGORIAS", []),
        "SUBGRUPOS": taxonomia.get("SUBGRUPOS", []),
        "NOS": nos,
        "ARISTAS": arestas,
        "extraido_em": taxonomia.get("extraido_em"),
        "fonte": taxonomia.get("fonte"),
    }


def _mapear_maps_to(md: Path) -> dict[str, str | None]:
    """
    Lê a coluna "Maps to" do mcp-tools.md (fallback quando cli_verbos.yaml
    nao tem a tool) e devolve {nome_tool: cli_verbo|None}.
    """
    mapa: dict[str, str | None] = {}
    if not md.exists():
        return mapa
    texto = md.read_text(encoding="utf-8")
    for linha in texto.splitlines():
        m = re.match(r"\s*\`([^`]+)\`\s*\|\s*([^|]*)\|", linha)
        if not m:
            continue
        nome_tool = m.group(1).strip()
        maps_to = m.group(2).strip()
        if maps_to in ("—", "-", ""):
            mapa[nome_tool] = None
            continue
        mv = re.match(r"seif\s+(.+)", maps_to)
        mapa[nome_tool] = mv.group(1).strip() if mv else None
    return mapa


# ---------------------------------------------------------------------------
# Validacao de verbo CLI (nunca para ctx)
# ---------------------------------------------------------------------------


def _verbo_valido(verbo: str) -> bool:
    """Retorna True se `seif <verbo> --help` existir (saída 0, sem erro de verbo)."""
    if not verbo or verbo.startswith("ctx"):
        return False
    try:
        resultado = subprocess.run(
            ["seif", verbo, "--help"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        saida = (resultado.stdout + resultado.stderr).lower()
        if resultado.returncode != 0:
            return False
        # Erros reais de verbo inexistente: palavras isoladas, nao substring
        # (ex: saida de ajuda pode conter "unknown key" sem ser erro de verbo).
        import re as _re

        invalido = _re.search(
            r"\b(unknown (command|verb)|no such (command|verb)|não reconhecido)\b",
            saida,
        )
        return invalido is None
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------------------
# Derivacoes
# ---------------------------------------------------------------------------


def _nome_tool_cli(nome_cmd: str, usados: set[str]) -> str | None:
    """Nome do modelo para comando CLI: 'seif_' + subcomandos com '_'.

    Ex: 'seif init [path]' -> 'seif_init'
        'seif config portable' -> 'seif_config_portable'
        'seif key <generate|show>' -> 'seif_key'
        'seif stamp <file>' -> 'seif_stamp_file' (argumento posicional)
        'seif stamp' -> 'seif_stamp'

    Se houver colisao com um nome ja usado, usa o argumento posicional para
    diferenciar (sem sufixo numerico tipo _2).
    """
    m = re.match(r"seif\s+(.+)", nome_cmd)
    if not m:
        return None
    resto = m.group(1).strip()
    # Remover sufixos opcionais como <generate|show> ou <get|set|list>
    resto_base = re.sub(r"[<\[].*", "", resto).strip()
    if not resto_base:
        return None

    # Capturar argumentos posicionais (palavras entre < >) para diferenciar
    # comandos com mesmo verbo base (ex: 'seif stamp <file>' vs 'seif stamp').
    args_posicionais = re.findall(r"<(\w+)>", resto)
    sufixo_arg = "_" + args_posicionais[0] if args_posicionais else ""

    partes = resto_base.split()
    base = "seif_" + "_".join(p.replace("-", "_") for p in partes) + sufixo_arg

    if base not in usados:
        usados.add(base)
        return base
    # Colisao: tentar sufixo descritivo em vez de numerico.
    # Usar a ultima palavra do comando original como diferencial.
    ultima_palavra = partes[-1].replace("-", "_")
    candidato = f"{base}_{ultima_palavra}"
    if candidato not in usados:
        usados.add(candidato)
        return candidato
    # Fallback: sufixo sequencial (muito raro).
    contador = 2
    while True:
        candidato = f"{base}_{contador}"
        if candidato not in usados:
            usados.add(candidato)
            return candidato
        contador += 1


def _cli_verbo(nome_cmd: str) -> str | None:
    """Deriva o cli_verbo simples (primeiro token apos seif)."""
    m = re.match(r"seif\s+(\S+)", nome_cmd)
    if not m:
        return None
    verbo = m.group(1)
    verbo = re.sub(r"[<\[].*", "", verbo).strip()
    return verbo or None


def _cli_verbo_completo(
    nome_tool_mcp: str | None,
    mapa_verbos: dict[str, str | None],
    mapa_maps_to: dict[str, str | None],
    flags: str,
) -> str | None:
    """
    Devolve o cli_verbo completo (caminho mais longo) para uma tool MCP, ou
    None se mcp_only (sem verbo CLI conhecido).

    Ordem de preferencia: cli_verbos.yaml > mcp-tools.md > flags do HTML.
    """
    if nome_tool_mcp in mapa_verbos:
        verbo = mapa_verbos[nome_tool_mcp]
        if verbo is not None:
            return verbo
        return None  # explicitamente nulo -> mcp_only

    if nome_tool_mcp in mapa_maps_to:
        verbo = mapa_maps_to[nome_tool_mcp]
        if verbo is not None:
            return verbo
        return None

    return _extrair_cli_verbo_flags(flags) if flags else None


def _extrair_cli_verbo_flags(flags: str) -> str | None:
    """Ultimo recurso: extrai o primeiro verbo das flags do HTML."""
    m = re.match(r"seif\s+(\S+)", flags)
    if not m:
        return None
    return m.group(1).strip()


def _classificacao(nome: str, tipo: str, efeitos: dict) -> dict:
    item = efeitos["classificacoes"].get((tipo, nome))
    if item is not None:
        return item
    return efeitos["padroes"].get(tipo, {"efeito": "write", "aprovacao": "humana"})


def _efeito(nome: str, tipo: str, efeitos: dict) -> str:
    return str(_classificacao(nome, tipo, efeitos).get("efeito", "write"))


# ---------------------------------------------------------------------------
# Sincronizacao
# ---------------------------------------------------------------------------


def sincronizar(
    report: bool = False,
    engine: Engine | None = None,
    *,
    fontes_dir: Path | None = None,
    validar_verbos: bool = True,
    preservar_decisoes_operador: bool = False,
    preservar_efeitos_operador: bool = False,
    efeitos_override: dict | None = None,
    forcar_quarentena: bool = False,
) -> dict:
    engine_informado = engine is not None
    if engine is None:
        engine = get_engine()
    if fontes_dir is None:
        if not engine_informado:
            from langchain_seif.projects import get_project_root

            raiz = get_project_root()
            candidata = raiz / "fontes" / "seif" if raiz else None
            fontes_dir = candidata if candidata and candidata.is_dir() else semente_seif()
        else:
            fontes_dir = semente_seif()
    fontes_dir = Path(fontes_dir)
    Base.metadata.create_all(engine)

    catalogo = _carregar_catalogo(fontes_dir)
    mcp_tools = _carregar_json(fontes_dir / "mcp-tools.json")
    mapa_verbos = _carregar_cli_verbos(fontes_dir / "cli_verbos.yaml")
    mapa_maps_to = _mapear_maps_to(MCP_TOOLS_MD)
    efeitos = efeitos_override or _carregar_efeitos(fontes_dir / "efeitos.yaml")

    # Indexar tools MCP reais por nome (servidor do probe)
    mcp_por_nome: dict[str, dict] = {}
    if isinstance(mcp_tools, list):
        for t in mcp_tools:
            mcp_por_nome[t.get("name")] = t

    relatorios: list[str] = []
    deriva_contrato: list[str] = []

    with Session(engine) as session:
        # ------------------------- FONTES -------------------------
        fontes_mapa: dict[str, Fonte] = {}
        fontes_cfg = {
            "seif": {
                "tipo": "mcp-stdio",
                "transporte": "stdio",
                "binario": "seif",
                "args": ["mcp", "serve"],
            },
            "seif-context": {
                "tipo": "mcp-stdio",
                "transporte": "stdio",
                "binario": "seif",
                "args": ["ctx", "mcp", "--project", "context"],
            },
            "seif-cli": {
                "tipo": "cli",
                "transporte": "stdio",
                "binario": "seif",
                "args": [],
            },
        }
        for fonte_nome, cfg in fontes_cfg.items():
            fn = session.query(Fonte).filter_by(nome=fonte_nome).first()
            if not fn:
                fn = Fonte(
                    nome=fonte_nome,
                    tipo=str(cfg["tipo"]),
                    transporte=str(cfg["transporte"]),
                    binario=str(cfg["binario"]),
                    comando=str(cfg["binario"]),
                    args=list(cfg["args"]),
                    confianca="proprio",
                    estado="liberado",
                    env_refs=["SEIF_NODE", "PATH", "HOME"],
                )
                session.add(fn)
                session.flush()
            else:
                fn.tipo = str(cfg["tipo"])
                fn.binario = str(cfg["binario"])
                fn.comando = str(cfg["binario"])
                fn.args = list(cfg["args"])
            fontes_mapa[fonte_nome] = fn
            relatorios.append(f"fonte {fonte_nome}")

        # ------------------------- CATEGORIAS -------------------------
        cats_html: dict[str, Categoria] = {}
        for c in catalogo.get("CATEGORIAS", []):
            cat = (
                session.query(Categoria)
                .filter_by(nome=c["label"], super_grupo=c["super"])
                .first()
            )
            if not cat:
                cat = Categoria(
                    nome=c["label"],
                    super_grupo=c["super"],
                    cor=c.get("cor"),
                )
                session.add(cat)
                session.flush()
            cats_html[c["id"]] = cat
            relatorios.append(f"categoria {c['label']} ({c['super']})")

        # ------------------------- SUB-GRUPOS -------------------------
        for s in catalogo.get("SUBGRUPOS", []):
            cat = cats_html.get(s["categoria"])
            if not cat:
                continue
            sub = (
                session.query(SubGrupo)
                .filter_by(nome=s["label"], categoria_id=cat.id)
                .first()
            )
            if not sub:
                sub = SubGrupo(nome=s["label"], categoria_id=cat.id)
                session.add(sub)
                session.flush()
            relatorios.append(f"sub-grupo {s['label']}")

        # ------------------------- COMANDOS -------------------------
        # Conjunto para garantir nome_tool unico entre comandos CLI.
        nomes_tool_usados: set[str] = set()

        # Indexar nomes de comandos HTML para nao duplicar com as tools MCP
        # que vem so da sonda (nao estao no HTML).
        nomes_html: set[str] = set()

        for n in catalogo.get("NOS", []):
            if n.get("nivel") != 4:
                continue
            cat = cats_html.get(n.get("categoria"))
            if not cat:
                continue
            sub = None
            if n.get("subgrupo"):
                sub = (
                    session.query(SubGrupo)
                    .filter_by(id=n["subgrupo"], categoria_id=cat.id)
                    .first()
                )

            is_mcp = n.get("super") == "mcp" and n.get("tipo") == "tool"
            nome_cmd = n["id"]
            nomes_html.add(nome_cmd)
            descricao = n.get("desc", "")
            flags = n.get("flags", "")
            subfuncionalidades = n.get("sub", [])

            if is_mcp:
                executor = "mcp"
                fonte_cmd = fontes_mapa.get("seif")
                real = mcp_por_nome.get(nome_cmd)
                nome_tool = real.get("name") if real else nome_cmd
                input_schema = real.get("inputSchema") if real else None
                annotations = real.get("annotations") if real else None
                cli_verbo = _cli_verbo_completo(
                    nome_tool, mapa_verbos, mapa_maps_to, flags
                )
                # Catálogo é dado; nenhum comando recebe autoridade implicitamente.
                liberacao = "quarentena"
                efeito_classificado = True
                classificacao = _classificacao(nome_tool, "mcp", efeitos)
                efeito = str(classificacao.get("efeito", "read"))
                aprovacao = str(classificacao.get("aprovacao", "nenhuma"))
                novo_digest = calcular_contrato_digest(
                    nome_tool or nome_cmd,
                    real.get("description", descricao) if real else descricao,
                    input_schema,
                )
            else:
                executor = "cli"
                fonte_cmd = fontes_mapa.get("seif-cli")
                nome_tool = _nome_tool_cli(nome_cmd, nomes_tool_usados)
                input_schema = None
                annotations = None
                cli_verbo = _cli_verbo(nome_cmd)
                if validar_verbos and cli_verbo and not _verbo_valido(cli_verbo):
                    cli_verbo = None
                # Comandos CLI nascem em quarentena, sem efeito classificado
                liberacao = "quarentena"
                efeito_classificado = False
                classificacao = _classificacao(nome_cmd, "cli", efeitos)
                efeito = str(classificacao.get("efeito", "write"))
                aprovacao = str(classificacao.get("aprovacao", "humana"))
                novo_digest = calcular_contrato_digest(
                    nome_tool or nome_cmd, descricao, None
                )

            cmd = (
                session.query(Comando)
                .filter_by(categoria_id=cat.id, nome=nome_cmd)
                .first()
            )
            if (
                cmd is not None
                and cmd.contrato_digest is not None
                and cmd.contrato_digest != novo_digest
            ):
                # Deriva de contrato devolve a tool para quarentena
                liberacao = "quarentena"
                efeito_classificado = False
                deriva_contrato.append(nome_tool or nome_cmd)
                relatorios.append(f"DERIVA contrato {nome_tool or nome_cmd} -> quarentena")

            defaults = {
                "nome_tool": nome_tool,
                "executor": executor,
                "cli_verbo": cli_verbo,
                "fonte_id": fonte_cmd.id if fonte_cmd else None,
                "liberacao": liberacao,
                "efeito_classificado": efeito_classificado,
                "aprovacao": aprovacao,
                "contrato_digest": novo_digest,
                "input_schema": input_schema,
                "annotations": annotations,
                "descricao": descricao[:300],
                "flags": flags,
                "subfuncionalidades": subfuncionalidades,
                "efeito": efeito,
                "max_chamadas": 1 if efeito == "write" else 3,
                "max_chamadas_thread": None,
                "retry_max": 0,
                "idempotencia": "registro" if efeito == "write" else "nenhuma",
                "timeout_ms": 5000,
                "pago": bool(n.get("paid")),
                "esqueleto": bool(n.get("skeleton")),
                "engine": bool(n.get("engine")),
                "local": bool(n.get("local")),
                "sub_grupo_id": sub.id if sub else None,
                "saida_nao_confiavel": bool(classificacao.get("saida_nao_confiavel", False)),
            }
            if cmd is not None and preservar_decisoes_operador:
                defaults["liberacao"] = cmd.liberacao
                defaults["efeito_classificado"] = cmd.efeito_classificado
            if cmd is not None and preservar_efeitos_operador:
                defaults["efeito"] = cmd.efeito
                defaults["aprovacao"] = cmd.aprovacao
                defaults["max_chamadas"] = cmd.max_chamadas
                defaults["max_chamadas_thread"] = cmd.max_chamadas_thread
                defaults["retry_max"] = cmd.retry_max
                defaults["idempotencia"] = cmd.idempotencia
            if not cmd:
                cmd = Comando(categoria_id=cat.id, nome=nome_cmd, **defaults)
                session.add(cmd)
                relatorios.append(f"comando {nome_cmd} ({executor})")
            else:
                for chave, valor in defaults.items():
                    setattr(cmd, chave, valor)

        # ------------------------- TOOLS MCP SO DA SONDA -------------------------
        # Tools que a sonda conhece mas nao estao no HTML (ex: as 8 do
        # seif-context, seif_invoke, ollama_chat). Cadastradas sem categoria
        # (ategoria_id NULL nao e permitido, entao colocamos na categoria
        # mcp raiz ou pulamos se nao houver categoria mcp).
        if isinstance(mcp_tools, list):
            cat_mcp = next(
                (c for c in cats_html.values() if c.super_grupo == "mcp"),
                None,
            )
            for t in mcp_tools:
                nome_tool = t.get("name")
                if not nome_tool or nome_tool in nomes_html:
                    continue
                if not cat_mcp:
                    relatorios.append(
                        f"comando {nome_tool} (mcp) ignorado: sem categoria mcp"
                    )
                    continue
                fonte_nome_tool = t.get("servidor", "seif")
                fonte_cmd = fontes_mapa.get(
                    fonte_nome_tool, fontes_mapa.get("seif")
                )
                cli_verbo = _cli_verbo_completo(
                    nome_tool, mapa_verbos, mapa_maps_to, ""
                )
                liberacao = "quarentena"
                efeito_classificado = True
                classificacao = _classificacao(nome_tool, "mcp", efeitos)
                efeito = str(classificacao.get("efeito", "read"))
                aprovacao = str(classificacao.get("aprovacao", "nenhuma"))
                input_schema = t.get("inputSchema")
                annotations = t.get("annotations")
                desc_raw = t.get("description", "")
                novo_digest = calcular_contrato_digest(nome_tool, desc_raw, input_schema)

                cmd = (
                    session.query(Comando)
                    .filter_by(categoria_id=cat_mcp.id, nome=nome_tool)
                    .first()
                )
                if (
                    cmd is not None
                    and cmd.contrato_digest is not None
                    and cmd.contrato_digest != novo_digest
                ):
                    liberacao = "quarentena"
                    efeito_classificado = False
                    deriva_contrato.append(nome_tool)
                    relatorios.append(f"DERIVA contrato {nome_tool} -> quarentena")

                defaults = {
                    "nome_tool": nome_tool,
                    "executor": "mcp",
                    "cli_verbo": cli_verbo,
                    "fonte_id": fonte_cmd.id if fonte_cmd else None,
                    "liberacao": liberacao,
                    "efeito_classificado": efeito_classificado,
                    "aprovacao": aprovacao,
                    "contrato_digest": novo_digest,
                    "input_schema": input_schema,
                    "annotations": annotations,
                    "descricao": desc_raw[:300],
                    "flags": "",
                    "subfuncionalidades": [],
                    "efeito": efeito,
                    "max_chamadas": 1 if efeito == "write" else 3,
                    "max_chamadas_thread": None,
                    "retry_max": 0,
                    "idempotencia": "registro" if efeito == "write" else "nenhuma",
                    "timeout_ms": 5000,
                    "pago": False,
                    "esqueleto": False,
                    "engine": False,
                    "local": True,
                    "sub_grupo_id": None,
                    "saida_nao_confiavel": bool(classificacao.get("saida_nao_confiavel", False)),
                }
                if cmd is not None and preservar_decisoes_operador:
                    defaults["liberacao"] = cmd.liberacao
                    defaults["efeito_classificado"] = cmd.efeito_classificado
                if cmd is not None and preservar_efeitos_operador:
                    defaults["efeito"] = cmd.efeito
                    defaults["aprovacao"] = cmd.aprovacao
                    defaults["max_chamadas"] = cmd.max_chamadas
                    defaults["max_chamadas_thread"] = cmd.max_chamadas_thread
                    defaults["retry_max"] = cmd.retry_max
                    defaults["idempotencia"] = cmd.idempotencia
                if not cmd:
                    cmd = Comando(
                        categoria_id=cat_mcp.id, nome=nome_tool, **defaults
                    )
                    session.add(cmd)
                    relatorios.append(f"comando {nome_tool} (mcp, sonda)")
                else:
                    for chave, valor in defaults.items():
                        setattr(cmd, chave, valor)

        session.commit()

        if forcar_quarentena:
            session.query(Comando).update({
                Comando.liberacao: "quarentena",
                Comando.efeito_classificado: False,
                Comando.obsoleto: False,
            })
            session.commit()

        # ------------------------- RELACOES (fluxo) -------------------------
        nome_para_id: dict[str, int] = {}
        for cmd in session.query(Comando).all():
            nome_para_id[cmd.nome] = cmd.id

        relacoes_catalogo = catalogo.get("ARISTAS", [])
        for aresta in relacoes_catalogo:
            origem_nome = aresta.get("from")
            destino_nome = aresta.get("to")
            tipo = TipoRelacao.FLUXO
            oid = nome_para_id.get(origem_nome)
            did = nome_para_id.get(destino_nome)
            if not oid or not did:
                relatorios.append(
                    f"relacao ignorada (comando ausente): {origem_nome} -> {destino_nome}"
                )
                continue
            rel = (
                session.query(Relacao)
                .filter_by(origem_id=oid, destino_id=did, tipo=tipo.value)
                .first()
            )
            if not rel:
                session.add(
                    Relacao(
                        origem_id=oid,
                        destino_id=did,
                        tipo=tipo.value,
                        label=(aresta.get("label") or "")[:100] or None,
                    )
                )
                relatorios.append(f"relacao {tipo.value}: {origem_nome} -> {destino_nome}")
            else:
                rel.label = (aresta.get("label") or "")[:100] or None
        caps = garantir_capacidades_padrao(session)
        for cap in caps:
            relatorios.append(f"capacidade {cap.nome}")
        session.commit()

    # ------------------------- RELATORIO -------------------------
    resumo = {
        "categorias": len(catalogo.get("CATEGORIAS", [])),
        "categorias_cli": sum(
            1 for c in catalogo.get("CATEGORIAS", []) if c.get("super") == "cli"
        ),
        "categorias_mcp": sum(
            1 for c in catalogo.get("CATEGORIAS", []) if c.get("super") == "mcp"
        ),
        "comandos_cli": sum(
            1 for n in catalogo.get("NOS", [])
            if n.get("nivel") == 4 and n.get("super") == "cli" and n.get("tipo") == "cmd"
        ),
        "tools_mcp_html": sum(
            1 for n in catalogo.get("NOS", [])
            if n.get("nivel") == 4 and n.get("super") == "mcp" and n.get("tipo") == "tool"
        ),
        "tools_mcp_probe": len(mcp_tools) if isinstance(mcp_tools, list) else 0,
        "relacoes": len(catalogo.get("ARISTAS", [])),
        "deriva_contrato": deriva_contrato,
    }

    if report:
        print("=== RELATORIO DE DERIVA DO CATALOGO ===")
        for linha in relatorios:
            print(f"  {linha}")
        print()
        print("Resumo:")
        for chave, valor in resumo.items():
            print(f"  {chave}: {valor}")
        print()
        print("Fonte taxonomia:", fontes_dir / "taxonomia.yaml")
        print("Fontes de catálogo:", fontes_dir / "catalogo")
        print("Fonte probe MCP:", fontes_dir / "mcp-tools.json")
        print("Fonte Maps to:", MCP_TOOLS_MD)
    return resumo


def reconstruir_banco(
    engine: Engine | None = None,
    *,
    fontes_dir: Path | None = None,
    validar_verbos: bool = False,
    forcar: bool = False,
) -> dict:
    """Reconcilia o catálogo próprio do SEIF com os arquivos da fonte.

    Registros mantidos preservam IDs e liberações do manifesto. Comandos
    removidos e ainda referenciados tornam-se obsoletos, sem apagar chamadas.
    """
    engine_informado = engine is not None
    if engine is None:
        engine = get_engine()
    if fontes_dir is None:
        if not engine_informado:
            from langchain_seif.projects import get_project_root

            raiz = get_project_root()
            candidata = raiz / "fontes" / "seif" if raiz else None
            fontes_dir = candidata if candidata and candidata.is_dir() else semente_seif()
        else:
            fontes_dir = semente_seif()
    fontes_dir = Path(fontes_dir)
    catalogo = _carregar_catalogo(fontes_dir)
    mcp_tools = _carregar_json(fontes_dir / "mcp-tools.json")
    nomes_html = {
        node.get("id") for node in catalogo.get("NOS", [])
        if node.get("nivel") == 4
    }
    desejados = nomes_html | {
        tool.get("name") for tool in mcp_tools
        if isinstance(tool, dict) and tool.get("name")
    }

    from langchain_seif.aceites import arquivos_pendentes, digest_aceito

    if not engine_informado:
        from langchain_seif.projects import get_project_root

        raiz_projeto = get_project_root()
    else:
        raiz_projeto = fontes_dir.parents[1] if fontes_dir.name == "seif" else None
    if raiz_projeto is None:
        raiz_projeto = fontes_dir.parent
    raiz_projeto = Path(raiz_projeto).resolve()
    rel_liberacoes = "liberacoes.yaml"
    rel_efeitos = (fontes_dir.resolve().relative_to(raiz_projeto) / "efeitos.yaml").as_posix()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        pendentes_arquivos = arquivos_pendentes(raiz_projeto, session)
        pendentes_por_nome = {item["arquivo"]: item for item in pendentes_arquivos}
        banco_vazio = session.query(Comando).count() == 0
        aceite_liberacoes = (
            rel_liberacoes not in pendentes_por_nome
            and digest_aceito(session, rel_liberacoes) is not None
        )
        aceite_efeitos = (
            rel_efeitos not in pendentes_por_nome
            and digest_aceito(session, rel_efeitos) is not None
        )
        estados_atuais = {
            (cmd.fonte.nome if cmd.fonte else "", cmd.executor, cmd.nome_tool or cmd.nome): {
                "comando": cmd.nome_tool or cmd.nome,
                "executor": cmd.executor,
                "estado_atual": cmd.liberacao,
                "efeito_atual": cmd.efeito,
            }
            for cmd in session.query(Comando).all()
        }

    erro_liberacoes: str | None = None
    try:
        liberacoes_propostas = ler_liberacoes(raiz_projeto, forcar=True)
    except (OSError, TypeError, ValueError) as exc:
        liberacoes_propostas = []
        erro_liberacoes = str(exc)
    liberacoes = liberacoes_propostas if aceite_liberacoes and erro_liberacoes is None else []

    efeitos_override = None
    if not aceite_efeitos:
        # O catálogo do pacote é a linha de base confiável para clones sem aceite local.
        efeitos_override = _carregar_efeitos(semente_seif() / "efeitos.yaml")

    propostas: list[dict] = []
    for pendencia in pendentes_arquivos:
        arquivo = str(pendencia["arquivo"])
        mudancas: list[dict] = []
        if arquivo == rel_liberacoes:
            for registro in liberacoes_propostas:
                chave = (registro.get("fonte", ""), registro.get("nome", ""))
                atual = next((
                    estado for (fonte_nome, _executor, nome_cmd), estado in estados_atuais.items()
                    if (fonte_nome, nome_cmd) == chave
                ), {
                    "comando": chave[1], "estado_atual": None, "efeito_atual": None,
                })
                mudancas.append({
                    **atual,
                    "estado_proposto": registro.get("estado"),
                    "efeito_proposto": atual["efeito_atual"],
                })
            if erro_liberacoes:
                mudancas.append({"erro": erro_liberacoes})
        elif arquivo.endswith("/efeitos.yaml"):
            try:
                dados_efeitos = _carregar_efeitos(raiz_projeto / arquivo)
                fonte_manifesto = Path(arquivo).parent.name
                for (tipo, nome), registro in dados_efeitos["classificacoes"].items():
                    correspondentes = [
                        atual for (fonte_nome, executor, nome_cmd), atual in estados_atuais.items()
                        if nome_cmd == nome
                        and fonte_nome == fonte_manifesto
                        and executor == tipo
                    ]
                    for atual in correspondentes:
                        mudancas.append({
                            **atual,
                            "estado_proposto": atual["estado_atual"],
                            "efeito_proposto": registro.get("efeito"),
                        })
            except (OSError, TypeError, ValueError) as exc:
                mudancas.append({"erro": str(exc)})
        propostas.append({**pendencia, "mudancas": mudancas})

    resumo = sincronizar(
        engine=engine,
        fontes_dir=fontes_dir,
        validar_verbos=validar_verbos,
        preservar_decisoes_operador=not aceite_liberacoes,
        preservar_efeitos_operador=not aceite_efeitos,
        efeitos_override=efeitos_override,
        forcar_quarentena=banco_vazio and not aceite_liberacoes,
    )
    # Aplica classificações de manifests de fontes após aceite local explícito.
    # O nome da pasta identifica a fonte; o executor impede que uma classificação
    # de outro tipo seja aplicada a um comando homônimo.
    fontes_projeto = raiz_projeto / "fontes"
    if fontes_projeto.is_dir():
        from langchain_seif.aceites import digest_arquivo

        with Session(engine) as session:
            fontes_por_nome = {
                fonte.nome: fonte for fonte in session.scalars(select(Fonte)).all()
            }
            for caminho_efeitos in fontes_projeto.glob("*/efeitos.yaml"):
                relativo = caminho_efeitos.relative_to(raiz_projeto).as_posix()
                fonte = fontes_por_nome.get(caminho_efeitos.parent.name)
                if fonte is None or digest_aceito(session, relativo) != digest_arquivo(caminho_efeitos):
                    continue
                try:
                    classificacoes = _carregar_efeitos(caminho_efeitos)["classificacoes"]
                except (OSError, TypeError, ValueError):
                    continue
                for (tipo, nome), registro in classificacoes.items():
                    comando = session.scalar(
                        select(Comando).where(
                            Comando.fonte_id == fonte.id,
                            Comando.executor == tipo,
                            (Comando.nome_tool == nome) | (Comando.nome == nome),
                        )
                    )
                    if comando is not None:
                        comando.efeito = registro["efeito"]
                        comando.aprovacao = registro["aprovacao"]
                        comando.efeito_classificado = True
            session.commit()
    fontes_proprias = select(Fonte.id).where(Fonte.nome.in_(["seif", "seif-cli", "seif-context"]))
    with Session(engine) as session:
        fonte_ids = list(session.scalars(fontes_proprias))
        if fonte_ids:
            comandos_proprios = session.scalars(
                select(Comando).where(Comando.fonte_id.in_(fonte_ids))
            ).all()
            ids_proprios = {cmd.id for cmd in comandos_proprios}
            por_nome = {
                (cmd.fonte.nome, nome): cmd
                for cmd in comandos_proprios
                for nome in {cmd.nome, cmd.nome_tool}
                if nome
            }
            entradas_aplicadas: set[tuple[str, str]] = set()
            liberacoes_orfas: list[str] = []
            for registro in liberacoes:
                chave = (registro.get("fonte", ""), registro.get("nome", ""))
                cmd = por_nome.get(chave)
                if cmd is None:
                    continue
                if registro.get("contrato_digest") != cmd.contrato_digest:
                    cmd.liberacao = "quarentena"
                    cmd.efeito_classificado = False
                    liberacoes_orfas.append(f"{chave[0]}:{chave[1]} (contrato divergente)")
                    resumo.setdefault("deriva_contrato", []).append(cmd.nome_tool or cmd.nome)
                    continue
                if registro.get("estado") == "obsoleto":
                    cmd.obsoleto = True
                    cmd.liberacao = "quarentena"
                    cmd.efeito_classificado = False
                else:
                    cmd.obsoleto = False
                    cmd.liberacao = registro["estado"]
                    cmd.efeito_classificado = bool(registro.get("efeito_classificado", False))
                entradas_aplicadas.add(chave)

            # Ausência no arquivo equivale a quarentena: o banco é um índice
            # reconstruível e a liberação só existe no manifesto do operador.
            for cmd in comandos_proprios:
                chave_tool = (cmd.fonte.nome, cmd.nome_tool or cmd.nome)
                chave_nome = (cmd.fonte.nome, cmd.nome)
                if chave_tool not in entradas_aplicadas and chave_nome not in entradas_aplicadas:
                    cmd.liberacao = "quarentena"
                    cmd.efeito_classificado = False
                    cmd.obsoleto = False

            stale_ids = list(session.scalars(
                select(Comando.id).where(
                    Comando.fonte_id.in_(fonte_ids),
                    Comando.nome.not_in(desejados),
                )
            ))
            obsoletos_ids: set[int] = set()
            if stale_ids:
                tabelas_uso = (
                    Base.metadata.tables["equipe_comando"],
                    Base.metadata.tables["grupo_comando"],
                    Base.metadata.tables["objetivo_comando"],
                    Base.metadata.tables["chamada_tool"],
                )
                toolkit_fontes = Base.metadata.tables["toolkit_fonte"]
                fontes_em_toolkit = set(session.scalars(select(toolkit_fontes.c.fonte_id)))
                mantidos_obsoletos = 0
                removidos = 0
                for comando_id in stale_ids:
                    comando = session.get(Comando, comando_id)
                    usado = comando.fonte_id in fontes_em_toolkit or any(
                        session.execute(
                            select(tabela.c.comando_id).where(
                                tabela.c.comando_id == comando_id
                            ).limit(1)
                        ).first()
                        for tabela in tabelas_uso
                    )
                    usado = usado or session.execute(
                        select(Relacao.id).where(
                            (Relacao.origem_id == comando_id)
                            | (Relacao.destino_id == comando_id)
                        ).limit(1)
                    ).first() is not None
                    if usado:
                        comando.obsoleto = True
                        comando.liberacao = "quarentena"
                        comando.efeito_classificado = False
                        mantidos_obsoletos += 1
                        obsoletos_ids.add(comando_id)
                        resumo.setdefault("comandos_obsoletos", []).append(comando.nome)
                        continue
                    session.delete(comando)
                    removidos += 1
                resumo["comandos_obsoletos_total"] = mantidos_obsoletos
                resumo["comandos_removidos"] = removidos
            pares_desejados = {
                (aresta.get("from"), aresta.get("to"))
                for aresta in catalogo.get("ARISTAS", [])
            }
            relacoes_proprias = session.scalars(
                select(Relacao).where(
                    Relacao.origem_id.in_(ids_proprios),
                    Relacao.destino_id.in_(ids_proprios),
                )
            ).all()
            nomes_por_id = {cmd.id: cmd.nome for cmd in comandos_proprios}
            for relacao in relacoes_proprias:
                if relacao.origem_id in obsoletos_ids or relacao.destino_id in obsoletos_ids:
                    continue
                par = (
                    nomes_por_id.get(relacao.origem_id),
                    nomes_por_id.get(relacao.destino_id),
                )
                if par not in pares_desejados:
                    session.delete(relacao)
            session.commit()
    from sqlalchemy.orm import Session as _Sessao

    from langchain_seif.tools.contexto_tool import FONTE_NUCLEO, registrar_escrever_contexto

    with _Sessao(engine) as sessao_nucleo:
        registrar_escrever_contexto(sessao_nucleo)
        sessao_nucleo.commit()
    existentes = {
        (r.get("fonte"), r.get("nome")) for r in liberacoes if r.get("fonte") != FONTE_NUCLEO
    }
    liberacoes_orfas.extend(
        f"{fonte}:{nome}"
        for fonte, nome in sorted(existentes - set(por_nome))
    )
    resumo["liberacoes_orfas"] = liberacoes_orfas
    resumo["pendente_de_aceite"] = propostas
    return resumo


def main() -> int:
    parser = argparse.ArgumentParser(description="Sincroniza o catalogo SEIF no banco.")
    parser.add_argument(
        "--report",
        action="store_true",
        help="Imprime o relatorio de deriva e termina com codigo 0.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Reconcilia comandos SEIF removidos com os arquivos do projeto.",
    )
    parser.add_argument("--fontes-dir", type=Path, default=None)
    parser.add_argument(
        "--forcar",
        action="store_true",
        help="Lê proposta com checksum interno divergente; continua pendente de aceite local.",
    )
    parser.add_argument(
        "--seif-cli", type=Path, default=None,
        help="Clone do seif-cli para a deriva de verbos (padrão: SEIF_CLI_CLONE, ../seif-cli ou o binário).",
    )
    parser.add_argument(
        "--contra-pin", action="store_true",
        help="Com --report, compara com o catálogo do commit do pin do seed (git show no clone), não com o checkout.",
    )
    args = parser.parse_args()
    resumo = reconstruir_banco(fontes_dir=args.fontes_dir, forcar=args.forcar)
    if args.report:
        from langchain_seif.deriva_cli import deriva_verbos
        from langchain_seif.projects import get_project_root

        fontes_dir = args.fontes_dir
        if fontes_dir is None:
            raiz = get_project_root()
            candidata = raiz / "fontes" / "seif" if raiz else None
            fontes_dir = candidata if candidata and candidata.is_dir() else semente_seif()
        resumo["deriva_verbos_cli"] = deriva_verbos(Path(fontes_dir), clone=args.seif_cli,
                                                     commit="pin" if args.contra_pin else None)
        print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 1 if resumo.get("pendente_de_aceite") else 0


if __name__ == "__main__":
    raise SystemExit(main())
