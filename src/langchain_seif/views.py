"""Arquivos de view do projeto (``views/*.view.yaml``): leitura estrita, validação, digest e gravação.

Contrato: ``seif.view.v1`` (``seif-protocol/spec/core/view-manifest.md``). O JSON Schema vendorizado fica em
``contratos/view/v1/`` (com digest conferido por teste). O schema só confere a forma; aqui estão também as regras
semânticas que **não dependem** de catálogo de componentes nem de registro de source types:

- R1 leitura (UTF-8 sem BOM, chave duplicada, perfil de números, chaves booleanas do YAML 1.1, YAML 1.2 sem
  âncora, alias, tag explícita, chave de mesclagem e chave que não é texto), R2 tamanho, R3 profundidade;
- R4 ids únicos, R5 integridade referencial, R6 grade, R7 textos inertes, R12 resumo de ``compat``, R14 variáveis,
  R15 interações.

Ficam de fora (precisam do catálogo do player ou do registro confiável): R8 a R11 e R13, e a resolução R16/R17/R24.
Quem valida por completo é o player. Uma view que passa aqui **não** é uma view autorizada: o manifesto nunca concede nada.

O digest de uma view é ``H(J(valor))`` (R19), o mesmo para o YAML e para o JSON do mesmo valor.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import tempfile
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Iterator
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

PASTA = "views"
SUFIXOS = (".view.yaml", ".view.json")
LIMITE_ARQUIVO = 262_144
LIMITE_PROFUNDIDADE = 16
LIMITE_VIEWS_LISTADAS = 32
INTEIRO_MAXIMO = 2**53 - 1
BASE_SCHEMAS = "https://seifprotocol.com/schema/experiments/view/"
PASTA_SCHEMAS = Path(__file__).parent / "contratos" / "view" / "v1"
ARQUIVOS_DE_SCHEMA = ("common.schema.json", "view-v1.schema.json", "view-app-v1.schema.json",
                      "view-source-type-v1.schema.json")


class ViewInvalida(ValueError):
    """O arquivo ou o manifesto não passa; ``violacoes`` tem ``{codigo, caminho, mensagem}``."""

    def __init__(self, violacoes: list[dict[str, str]]):
        self.violacoes = violacoes
        super().__init__("; ".join(f"{v['codigo']} {v['caminho']}: {v['mensagem']}".strip() for v in violacoes[:5]))


class ConflitoDeView(ValueError):
    """O arquivo mudou desde a última leitura, ou a versão não cresce."""


def _violacao(codigo: str, caminho: str, mensagem: str) -> dict[str, str]:
    return {"codigo": codigo, "caminho": caminho, "mensagem": mensagem}


# --------------------------------------------------------------------------------------------- schemas


@lru_cache(maxsize=1)
def _registro() -> Registry:
    registro: Registry = Registry()
    for nome in ARQUIVOS_DE_SCHEMA:
        conteudo = json.loads((PASTA_SCHEMAS / nome).read_text(encoding="utf-8"))
        registro = registro.with_resource(BASE_SCHEMAS + nome, Resource.from_contents(conteudo))
    return registro


@lru_cache(maxsize=8)
def validador_de_schema(nome: str) -> Draft202012Validator:
    """Validador do schema vendorizado ``nome`` (``view-v1.schema.json``, ``view-app-v1...``)."""
    esquema = json.loads((PASTA_SCHEMAS / nome).read_text(encoding="utf-8"))
    return Draft202012Validator(esquema, registry=_registro())


def violacoes_de_schema(valor: Any, nome: str) -> list[dict[str, str]]:
    erros = sorted(validador_de_schema(nome).iter_errors(valor), key=lambda e: [str(p) for p in e.absolute_path])
    return [_violacao("SCHEMA", _caminho(e.absolute_path), e.message[:300]) for e in erros[:20]]


def _caminho(partes: Any) -> str:
    saida = ""
    for parte in partes:
        saida += f"[{parte}]" if isinstance(parte, int) else (f".{parte}" if saida else str(parte))
    return saida


# --------------------------------------------------------------------------------------------- R1 leitura


def _sem_bom_utf8(dados: bytes) -> str:
    if dados.startswith(b"\xef\xbb\xbf"):
        raise ViewInvalida([_violacao("R1", "", "o arquivo começa com BOM")])
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ViewInvalida([_violacao("R1", "", "o arquivo não é UTF-8")]) from exc


def _numero_ok(valor: Any, caminho: str) -> None:
    if isinstance(valor, bool):
        return
    if isinstance(valor, int):
        if abs(valor) > INTEIRO_MAXIMO:
            raise ViewInvalida([_violacao("R1", caminho, "inteiro fora de [-(2^53-1), 2^53-1]")])
    elif isinstance(valor, float) and not math.isfinite(valor):
        raise ViewInvalida([_violacao("R1", caminho, "número não finito")])


_CHAVES_BOOLEANAS = {"on", "off", "yes", "no", "y", "n"}


def _conferir_leitura(valor: Any, caminho: str = "") -> None:
    """Chaves proibidas e perfil de números em qualquer profundidade (YAML e JSON)."""
    if isinstance(valor, dict):
        for chave, item in valor.items():
            if not isinstance(chave, str):
                raise ViewInvalida([_violacao("R1", caminho, "chave que não é texto")])
            if chave.lower() in _CHAVES_BOOLEANAS:
                raise ViewInvalida([_violacao("R1", caminho, f"a chave {chave!r} é booleana no YAML 1.1")])
            _conferir_leitura(item, f"{caminho}.{chave}" if caminho else chave)
    elif isinstance(valor, list):
        for indice, item in enumerate(valor):
            _conferir_leitura(item, f"{caminho}[{indice}]")
    else:
        _numero_ok(valor, caminho)


class _Yaml12(yaml.SafeLoader):
    """YAML 1.2 (esquema core): ``yes``/``no``/``on``/``off`` são texto, sem data, sem mesclagem, sem ``_`` em número."""

    yaml_implicit_resolvers: ClassVar[dict[str, list[tuple[str, re.Pattern[str]]]]] = {}


_Yaml12.add_implicit_resolver("tag:yaml.org,2002:null", re.compile(r"^(?:~|null|Null|NULL|)$"), ["~", "n", "N", ""])
_Yaml12.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
                              list("tTfF"))
_Yaml12.add_implicit_resolver("tag:yaml.org,2002:int",
                              re.compile(r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$"), list("-+0123456789"))
_Yaml12.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"),
    list("-+0123456789."),
)


def _construir_int(carregador: yaml.SafeLoader, no: yaml.ScalarNode) -> int:
    texto = carregador.construct_scalar(no)
    sinal = -1 if texto.startswith("-") else 1
    texto = texto.lstrip("+-")
    if texto.startswith("0o"):
        return sinal * int(texto, 0)
    if texto.startswith("0x"):
        return sinal * int(texto, 0)
    return sinal * int(texto, 10)


def _construir_float(carregador: yaml.SafeLoader, no: yaml.ScalarNode) -> float:
    texto = carregador.construct_scalar(no).lower()
    if "inf" in texto or "nan" in texto:
        raise ViewInvalida([_violacao("R1", "", "número não finito (.inf ou .nan)")])
    numero = float(texto)
    if numero == 0.0 and re.search(r"[1-9]", texto.split("e")[0]):
        raise ViewInvalida([_violacao("R1", "", "literal não nulo que vira zero (underflow)")])
    return numero


def _construir_mapa(carregador: yaml.SafeLoader, no: yaml.MappingNode, deep: bool = False) -> dict[str, Any]:
    mapa: dict[str, Any] = {}
    for no_chave, no_valor in no.value:
        chave = carregador.construct_object(no_chave, deep=True)
        if not isinstance(chave, str):
            raise ViewInvalida([_violacao("R1", "", f"chave que não é texto: {chave!r}")])
        if chave == "<<":
            raise ViewInvalida([_violacao("R1", "", "chave de mesclagem '<<'")])
        if chave in mapa:
            raise ViewInvalida([_violacao("R1", chave, "chave duplicada")])
        mapa[chave] = carregador.construct_object(no_valor, deep=True)
    return mapa


_Yaml12.add_constructor("tag:yaml.org,2002:int", _construir_int)
_Yaml12.add_constructor("tag:yaml.org,2002:float", _construir_float)
_Yaml12.add_constructor("tag:yaml.org,2002:map", _construir_mapa)


def ler_yaml(texto: str) -> Any:
    """YAML como o valor JSON que ele denota (R1); um só documento, sem recursos que dois leitores leem diferente."""
    try:
        documentos = 0
        for evento in yaml.parse(texto, Loader=_Yaml12):
            if isinstance(evento, yaml.DocumentStartEvent):
                documentos += 1
                if documentos > 1:
                    raise ViewInvalida([_violacao("R1", "", "mais de um documento YAML")])
            elif isinstance(evento, yaml.AliasEvent):
                raise ViewInvalida([_violacao("R1", "", "alias YAML")])
            elif isinstance(evento, (yaml.ScalarEvent, yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                if evento.anchor is not None:
                    raise ViewInvalida([_violacao("R1", "", "âncora YAML")])
                if evento.tag is not None:
                    raise ViewInvalida([_violacao("R1", "", "tag YAML explícita")])
        valor = yaml.load(texto, Loader=_Yaml12)
    except yaml.YAMLError as exc:
        raise ViewInvalida([_violacao("R1", "", f"YAML inválido: {str(exc)[:200]}")]) from exc
    return valor


def ler_json_estrito(texto: str) -> Any:
    def objeto(pares: list[tuple[str, Any]]) -> dict[str, Any]:
        resultado: dict[str, Any] = {}
        for chave, valor in pares:
            if chave in resultado:
                raise ViewInvalida([_violacao("R1", chave, "chave duplicada")])
            resultado[chave] = valor
        return resultado

    def constante(nome: str) -> Any:
        raise ViewInvalida([_violacao("R1", "", f"constante não finita: {nome}")])

    try:
        return json.loads(texto, object_pairs_hook=objeto, parse_constant=constante)
    except json.JSONDecodeError as exc:
        raise ViewInvalida([_violacao("R1", "", f"JSON inválido: {str(exc)[:200]}")]) from exc


def ler_arquivo_de_view(dados: bytes, nome: str) -> Any:
    """Lê ``dados`` como o valor JSON do arquivo (R2 tamanho, R1 leitura, R3 profundidade)."""
    if len(dados) > LIMITE_ARQUIVO:
        raise ViewInvalida([_violacao("R2", "", f"o arquivo passa de {LIMITE_ARQUIVO} bytes")])
    texto = _sem_bom_utf8(dados)
    valor = ler_json_estrito(texto) if nome.endswith(".json") else ler_yaml(texto)
    _conferir_leitura(valor)
    if _profundidade(valor) > LIMITE_PROFUNDIDADE:
        raise ViewInvalida([_violacao("R3", "", f"mais de {LIMITE_PROFUNDIDADE} níveis de objetos e listas")])
    return valor


def _profundidade(valor: Any) -> int:
    if isinstance(valor, dict):
        return 1 + max((_profundidade(v) for v in valor.values()), default=0)
    if isinstance(valor, list):
        return 1 + max((_profundidade(v) for v in valor), default=0)
    return 0


# --------------------------------------------------------------------------------------------- digest (JCS)


def _numero_es6(numero: float) -> str:
    """Número como o ECMAScript escreve (RFC 8785, seção 3.2.2.3)."""
    if numero == 0:
        return "0"
    _, digitos, expoente = Decimal(repr(abs(numero))).normalize().as_tuple()
    texto = "".join(str(d) for d in digitos)
    k, n = len(texto), len(texto) + int(expoente)
    if k <= n <= 21:
        saida = texto + "0" * (n - k)
    elif 0 < n <= 21:
        saida = texto[:n] + "." + texto[n:]
    elif -6 < n <= 0:
        saida = "0." + "0" * (-n) + texto
    else:
        e = n - 1
        saida = texto[0] + ("." + texto[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return ("-" if numero < 0 else "") + saida


def _jcs(valor: Any) -> str:
    if valor is None:
        return "null"
    if valor is True:
        return "true"
    if valor is False:
        return "false"
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, float):
        return _numero_es6(valor)
    if isinstance(valor, str):
        return json.dumps(valor, ensure_ascii=False)
    if isinstance(valor, list):
        return "[" + ",".join(_jcs(item) for item in valor) + "]"
    if isinstance(valor, dict):
        chaves = sorted(valor, key=lambda c: c.encode("utf-16-be"))
        return "{" + ",".join(json.dumps(c, ensure_ascii=False) + ":" + _jcs(valor[c]) for c in chaves) + "}"
    raise ValueError(f"valor fora do JSON: {type(valor).__name__}")


def jcs(valor: Any) -> bytes:
    """``J(valor)``: UTF-8 do RFC 8785, sem BOM e sem LF final."""
    return _jcs(valor).encode("utf-8")


def digest_do_valor(valor: Any) -> str:
    """``H(J(valor))`` (R19)."""
    return "sha256:" + hashlib.sha256(jcs(valor)).hexdigest()


# --------------------------------------------------------------------------------------------- R7 textos inertes

_PROGRAMAS = ["sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "cmd", "powershell", "pwsh", "node", "deno", "bun", "python", "python3", "perl", "ruby", "php", "lua", "osascript", "npx", "npm", "pnpm", "yarn", "pip", "pip3", "uv", "docker", "kubectl", "curl", "wget", "nc", "ncat", "ssh", "scp", "rm", "dd", "sudo", "su", "chmod", "chown", "kill", "xargs", "eval", "exec"]
_RE_PROGRAMA_NA_LINHA = re.compile(r"(?im)^[ \t]*(?:" + "|".join(_PROGRAMAS) + r")[ \t]+\S")
_RE_OPCAO = re.compile(r"(?:^|(?<=\s))[A-Za-z][A-Za-z0-9_.+\-]*[ \t]+--?[A-Za-z]")
# O contrato escreve ``[A-Za-z][A-Za-z0-9+.-]*://`` sem âncora, o que dá custo quadrático num texto longo sem ``://``.
# Aqui o início do esquema só vale no começo de um token (nada de ``[A-Za-z0-9+.-]`` antes), que é linear. A segunda
# expressão cobre o token que começa por dígito, ``+``, ``.`` ou ``-`` e tem uma letra depois (``1http://``): o contrato
# também recusa esse texto, e a âncora sozinha o deixaria passar.
_RE_ESQUEMA_URL = re.compile(r"(?<![A-Za-z0-9+.\-])[A-Za-z][A-Za-z0-9+.\-]*://")
_RE_ESQUEMA_URL_COM_PREFIXO = re.compile(r"(?<![A-Za-z0-9+.\-])[0-9+.\-]+[A-Za-z][A-Za-z0-9+.\-]*://")
_RE_ESQUEMA_PERIGOSO = re.compile(r"(?<![A-Za-z0-9+.\-])(?:javascript|vbscript|data|file|blob):", re.IGNORECASE)
_RE_CAMINHO_ABSOLUTO = re.compile(
    r"(?<![A-Za-z0-9._\-])(?:/(?:Users|home|root|etc|var|tmp|private|Volumes|opt|usr)/|[A-Za-z]:\\)")
_RE_INICIO_DE_CAMINHO = re.compile(r"^ *(?:[/\\~]|[A-Za-z]:\\)")
_RE_SHEBANG = re.compile(r"(?m)^[ \t]*#!")
_RE_MARCACAO = re.compile(r"<[A-Za-z!/?]")
_OPERADORES = (";", "|", "&&", "`", "$(", "${", ">", "<(")
_CHAVES_DE_CREDENCIAL = {
    "token", "access_token", "refresh_token", "id_token", "api_key", "apikey", "password", "passwd", "secret",
    "client_secret", "authorization", "cookie", "credential", "credentials", "private_key", "bearer", "session",
}
_SUFIXOS_DE_CREDENCIAL = ("_token", "_secret", "_password", "_api_key", "_apikey")


def motivo_de_texto_nao_inerte(texto: str, *, expressao_regular: bool = False) -> str | None:
    """Primeiro motivo de R7 que o texto viola, ou ``None``. Em expressão regular ``|`` é alternância."""
    if any(unicodedata.category(c) == "Cc" and c != "\n" for c in texto):
        return "caractere de controle"
    if (_RE_ESQUEMA_URL.search(texto) or _RE_ESQUEMA_URL_COM_PREFIXO.search(texto)
            or _RE_ESQUEMA_PERIGOSO.search(texto)):
        return "URL ou esquema perigoso"
    if _RE_INICIO_DE_CAMINHO.search(texto) or _RE_CAMINHO_ABSOLUTO.search(texto):
        return "caminho absoluto"
    if ".." in re.split(r"[/\\]", texto):
        return "segmento '..' de caminho"
    for operador in _OPERADORES:
        if operador == "|" and expressao_regular:
            continue
        if operador in texto:
            return f"operador de shell {operador!r}"
    if _RE_SHEBANG.search(texto):
        return "shebang"
    if _RE_OPCAO.search(texto):
        return "opção depois de um programa"
    if _RE_PROGRAMA_NA_LINHA.search(texto):
        return "linha que começa com um programa"
    if _RE_MARCACAO.search(texto):
        return "marcação"
    return None


def chave_de_credencial(chave: str) -> bool:
    normal = chave.lower().replace("-", "_")
    return normal in _CHAVES_DE_CREDENCIAL or normal.endswith(_SUFIXOS_DE_CREDENCIAL)


def _percorrer_textos(valor: Any, caminho: str = "") -> Iterator[tuple[str, str, bool, bool]]:
    """``(caminho, texto, eh_chave, eh_regex)`` de todo texto do valor, chaves incluídas."""
    if isinstance(valor, dict):
        for chave, item in valor.items():
            sub = f"{caminho}.{chave}" if caminho else str(chave)
            yield sub, chave, True, False
            if chave == "patternProperties" and isinstance(item, dict):
                for padrao, esquema in item.items():
                    yield f"{sub}.{padrao}", padrao, True, True
                    yield from _percorrer_textos(esquema, f"{sub}.{padrao}")
            elif chave == "pattern" and isinstance(item, str):
                yield sub, item, False, True
            else:
                yield from _percorrer_textos(item, sub)
    elif isinstance(valor, list):
        for indice, item in enumerate(valor):
            yield from _percorrer_textos(item, f"{caminho}[{indice}]")
    elif isinstance(valor, str):
        yield caminho, valor, False, False


def violacoes_de_textos(valor: Any) -> list[dict[str, str]]:
    """R7: textos inertes e chaves que não nomeiam credencial, em qualquer lugar do arquivo."""
    saida: list[dict[str, str]] = []
    for caminho, texto, eh_chave, eh_regex in _percorrer_textos(valor):
        motivo = motivo_de_texto_nao_inerte(texto, expressao_regular=eh_regex)
        if motivo is None and eh_chave and not eh_regex and chave_de_credencial(texto):
            motivo = "chave que nomeia credencial"
        if motivo is not None:
            saida.append(_violacao("R7", caminho, motivo))
            if len(saida) >= 20:
                break
    return saida


# --------------------------------------------------------------------------------------------- regras R4 a R15


def _duplicados(ids: list[str]) -> list[str]:
    vistos: set[str] = set()
    repetidos: list[str] = []
    for item in ids:
        if item in vistos and item not in repetidos:
            repetidos.append(item)
        vistos.add(item)
    return repetidos


def _vars_usadas(valor: Any) -> Iterator[str]:
    if isinstance(valor, dict):
        if set(valor) == {"var"} and isinstance(valor["var"], str):
            yield valor["var"]
        else:
            for item in valor.values():
                yield from _vars_usadas(item)
    elif isinstance(valor, list):
        for item in valor:
            yield from _vars_usadas(item)


def _sobrepoe(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (a["col"] < b["col"] + b["width"] and b["col"] < a["col"] + a["width"]
            and a["row"] < b["row"] + b["height"] and b["row"] < a["row"] + a["height"])


def _versao_tupla(versao: str) -> tuple[int, int, int]:
    a, b, c = versao.split(".")
    return int(a), int(b), int(c)


def violacoes_semanticas(m: dict[str, Any]) -> list[dict[str, str]]:
    """R4, R5, R6, R12, R14 e R15 de um manifesto que já passou no schema."""
    v: list[dict[str, str]] = []
    paineis = m.get("panels", [])
    views = m.get("views", [])
    operacoes = m.get("operations", [])
    variaveis = m.get("variables", [])
    interacoes = m.get("interactions", [])
    perspectivas = m.get("perspectives", [])
    fontes = m.get("sources", {})

    # R4
    for escopo, itens in (("views", views), ("panels", paineis), ("operations", operacoes),
                          ("variables", variaveis), ("perspectives", perspectivas), ("interactions", interacoes)):
        for repetido in _duplicados([i["id"] for i in itens]):
            v.append(_violacao("R4", escopo, f"id repetido: {repetido}"))
    for indice, vista in enumerate(views):
        layout = vista["layout"]
        for escopo in ("tabs", "regions"):
            for repetido in _duplicados([i["id"] for i in layout.get(escopo, [])]):
                v.append(_violacao("R4", f"views[{indice}].layout.{escopo}", f"id repetido: {repetido}"))

    ids_paineis = {p["id"] for p in paineis}
    ids_views = {x["id"] for x in views}
    ids_ops = {o["id"] for o in operacoes}
    ids_vars = {x["id"] for x in variaveis}

    # R5
    for i, persp in enumerate(perspectivas):
        for ref in persp.get("views", []):
            if ref not in ids_views:
                v.append(_violacao("R5", f"perspectives[{i}].views", f"view inexistente: {ref}"))
    for i, painel in enumerate(paineis):
        if "source" in painel and painel["source"] not in fontes:
            v.append(_violacao("R5", f"panels[{i}].source", f"fonte inexistente: {painel['source']}"))
        for ref in painel.get("operations", []):
            if ref not in ids_ops:
                v.append(_violacao("R5", f"panels[{i}].operations", f"operação inexistente: {ref}"))
        for usada in _vars_usadas(painel.get("transform", [])):
            if usada not in ids_vars:
                v.append(_violacao("R5", f"panels[{i}].transform", f"variável inexistente: {usada}"))
    for nome, fonte in fontes.items():
        for usada in _vars_usadas(fonte.get("params", {})):
            if usada not in ids_vars:
                v.append(_violacao("R5", f"sources.{nome}.params", f"variável inexistente: {usada}"))
    for i, op in enumerate(operacoes):
        if op["ref"]["source"] not in fontes:
            v.append(_violacao("R5", f"operations[{i}].ref.source", f"fonte inexistente: {op['ref']['source']}"))
    for i, it in enumerate(interacoes):
        base = f"interactions[{i}]"
        for campo, conjunto, rotulo in (("panel", ids_paineis, "painel"), ("target", ids_paineis, "painel"),
                                        ("view", ids_views, "view"), ("variable", ids_vars, "variável"),
                                        ("operation", ids_ops, "operação")):
            if campo in it and it[campo] not in conjunto:
                v.append(_violacao("R5", f"{base}.{campo}", f"{rotulo} inexistente: {it[campo]}"))
    colocados: set[str] = set()
    for indice, vista in enumerate(views):
        layout = vista["layout"]
        regioes = {r["id"]: r for r in layout.get("regions", [])}
        abas = {t["id"] for t in layout.get("tabs", [])}
        for j, celula in enumerate(layout["items"]):
            base = f"views[{indice}].layout.items[{j}]"
            colocados.add(celula["panel"])
            if celula["panel"] not in ids_paineis:
                v.append(_violacao("R5", f"{base}.panel", f"painel inexistente: {celula['panel']}"))
            if "region" in celula and celula["region"] not in regioes:
                v.append(_violacao("R5", f"{base}.region", f"região inexistente: {celula['region']}"))
            if "tab" in celula and celula["tab"] not in abas:
                v.append(_violacao("R5", f"{base}.tab", f"aba inexistente: {celula['tab']}"))
    for painel_id in sorted(ids_paineis - colocados):
        v.append(_violacao("R5", "panels", f"painel sem lugar em nenhuma view: {painel_id}"))

    # R6
    for indice, vista in enumerate(views):
        layout = vista["layout"]
        base = f"views[{indice}].layout"
        regioes = {r["id"]: r for r in layout.get("regions", [])}
        papeis = [r["role"] for r in layout.get("regions", [])]
        for repetido in _duplicados(papeis):
            v.append(_violacao("R6", f"{base}.regions", f"papel repetido: {repetido}"))
        tem_abas = bool(layout.get("tabs"))
        for j, c in enumerate(layout["items"]):
            local = f"{base}.items[{j}]"
            if c["col"] + c["width"] > 24:
                v.append(_violacao("R6", local, "col + width passa de 24"))
            if regioes and "region" not in c:
                v.append(_violacao("R6", local, "a view tem regiões e a célula não nomeia uma"))
            if not regioes and "region" in c:
                v.append(_violacao("R6", local, "a view não tem regiões e a célula nomeia uma"))
            principal = (not regioes) or regioes.get(c.get("region", ""), {}).get("role") == "main"
            if tem_abas and principal and "tab" not in c:
                v.append(_violacao("R6", local, "a célula da região principal precisa nomear uma aba"))
            if "tab" in c and (not tem_abas or not principal):
                v.append(_violacao("R6", local, "aba só vale na região principal de uma view com abas"))
        if tem_abas and regioes and "main" not in papeis:
            v.append(_violacao("R6", f"{base}.regions", "há abas e nenhuma região main"))
        itens = layout["items"]
        for j, a in enumerate(itens):
            for k in range(j + 1, len(itens)):
                b = itens[k]
                if (a.get("region"), a.get("tab")) == (b.get("region"), b.get("tab")) and _sobrepoe(a, b):
                    v.append(_violacao("R6", f"{base}.items[{k}]", f"sobrepõe a célula {j}"))
        vistos = _duplicados([c["panel"] for c in itens])
        for repetido in vistos:
            v.append(_violacao("R6", f"{base}.items", f"painel colocado mais de uma vez: {repetido}"))

    # R12
    resumo: dict[str, str] = {}
    for painel in paineis:
        atual = resumo.get(painel["component"])
        if atual is None or _versao_tupla(painel["version"]) > _versao_tupla(atual):
            resumo[painel["component"]] = painel["version"]
    if m["compat"].get("components", {}) != resumo:
        v.append(_violacao("R12", "compat.components",
                           "precisa ter exatamente os componentes dos painéis, cada um com a maior versão"))

    # R14
    for i, var in enumerate(variaveis):
        opcoes = var.get("options", [])
        if len(set(opcoes)) != len(opcoes):
            v.append(_violacao("R14", f"variables[{i}].options", "opções repetidas"))
        if var["type"] == "enum" and "default" in var and var["default"] not in opcoes:
            v.append(_violacao("R14", f"variables[{i}].default", "o padrão não é uma das opções"))

    # R15
    pares = _duplicados([f"{it['panel']}/{it['trigger']}" for it in interacoes])
    for par in pares:
        v.append(_violacao("R15", "interactions", f"mais de uma interação para {par}"))
    por_painel = {p["id"]: p for p in paineis}
    for i, it in enumerate(interacoes):
        if it["do"] == "select" and it.get("target") == it["panel"]:
            v.append(_violacao("R15", f"interactions[{i}].target", "select precisa mirar outro painel"))
        if it["do"] == "invoke-operation":
            lista = por_painel.get(it["panel"], {}).get("operations", [])
            if it.get("operation") not in lista:
                v.append(_violacao("R15", f"interactions[{i}].operation", "o painel não lista essa operação"))
    return v


def validar_manifesto(valor: Any) -> list[dict[str, str]]:
    """Schema e, se passar, R4 a R7, R12, R14 e R15. Lista vazia: sem violação conhecida aqui."""
    if not isinstance(valor, dict):
        return [_violacao("SCHEMA", "", "o manifesto precisa ser um objeto")]
    if _profundidade(valor) > LIMITE_PROFUNDIDADE:
        return [_violacao("R3", "", f"mais de {LIMITE_PROFUNDIDADE} níveis de objetos e listas")]
    erros = violacoes_de_schema(valor, "view-v1.schema.json")
    if erros:
        return erros
    return violacoes_de_textos(valor) + violacoes_semanticas(valor)


def exige_aceite_local(manifesto: Any) -> bool:
    """O arquivo de view é de segurança só se declarar exposição de evidências (``exposure.evidence`` ≠ ``none``)."""
    exposicao = manifesto.get("exposure") if isinstance(manifesto, dict) else None
    return isinstance(exposicao, dict) and exposicao.get("evidence") in {"summary", "full"}


# --------------------------------------------------------------------------------------------- arquivos


def _arquivos_de_view(raiz: Path) -> list[Path]:
    pasta = Path(raiz) / PASTA
    if not pasta.is_dir() or pasta.is_symlink():
        return []
    return sorted(a for a in pasta.iterdir()
                  if a.name.endswith(SUFIXOS) and a.is_file() and not a.is_symlink())


def arquivos_de_view_de_seguranca(raiz: Path) -> list[str]:
    """Caminhos relativos das views que declaram exposição de evidências (arquivos de segurança)."""
    saida = []
    for arquivo in _arquivos_de_view(raiz):
        try:
            valor, _, _ = _ler_e_validar(arquivo)
        except OSError:
            continue  # ilegível: o descritor mostra o motivo; não dá para saber o que ela declara
        if exige_aceite_local(valor):
            saida.append(f"{PASTA}/{arquivo.name}")
    return saida


_CACHE_DE_LEITURA: OrderedDict[tuple[str, str], tuple[Any, list[dict[str, str]], str | None]] = OrderedDict()
_CACHE_DE_LEITURA_MAXIMO = 128
_TRAVA_DO_CACHE = threading.Lock()


def _ler_e_validar(arquivo: Path) -> tuple[Any, list[dict[str, str]], str | None]:
    """``(valor, violacoes, digest)`` do arquivo (``digest`` só se não houver violação). R2 vem antes de qualquer leitura; o resultado é guardado por digest dos bytes.

    A chave é ``(nome, sha256 dos bytes)``: o mesmo conteúdo não é lido, validado nem digerido de novo a cada ``GET``.
    O valor guardado nunca sai do cache: quem chama recebe uma cópia.
    """
    if arquivo.stat().st_size > LIMITE_ARQUIVO:
        return None, [_violacao("R2", "", f"o arquivo passa de {LIMITE_ARQUIVO} bytes")], None
    dados = arquivo.read_bytes()
    chave = (arquivo.name.rsplit(".", 1)[-1], hashlib.sha256(dados).hexdigest())
    with _TRAVA_DO_CACHE:
        achado = _CACHE_DE_LEITURA.get(chave)
        if achado is not None:
            _CACHE_DE_LEITURA.move_to_end(chave)
    if achado is None:
        try:
            valor = ler_arquivo_de_view(dados, arquivo.name)
            violacoes = validar_manifesto(valor)
            achado = (valor, violacoes, None if violacoes else digest_do_valor(valor))
        except ViewInvalida as exc:
            achado = (None, exc.violacoes, None)
        with _TRAVA_DO_CACHE:
            _CACHE_DE_LEITURA[chave] = achado
            while len(_CACHE_DE_LEITURA) > _CACHE_DE_LEITURA_MAXIMO:
                _CACHE_DE_LEITURA.popitem(last=False)
    valor, violacoes, digest = achado
    return copy.deepcopy(valor), [dict(v) for v in violacoes], digest


def listar_views(raiz: Path, *, incluir_manifesto: bool = True) -> tuple[list[dict[str, Any]], int]:
    """``(itens, total)`` das views do projeto, até ``LIMITE_VIEWS_LISTADAS``; só leitura.

    A validação de cada arquivo fica em cache pelo digest dos bytes (ver ``_ler_e_validar``).
    """
    arquivos = _arquivos_de_view(raiz)
    itens: list[dict[str, Any]] = []
    for arquivo in arquivos[:LIMITE_VIEWS_LISTADAS]:
        item: dict[str, Any] = {"arquivo": f"{PASTA}/{arquivo.name}"}
        try:
            valor, violacoes, digest = _ler_e_validar(arquivo)
        except OSError:
            valor, violacoes, digest = None, [_violacao("R1", "", "arquivo ilegível")], None
        if violacoes or not isinstance(valor, dict):
            item.update({"id": None, "valida": False, "codigos": sorted({x["codigo"] for x in violacoes}),
                         "aceite_local": False})
        else:
            item.update({"id": valor["id"], "versao": valor["version"], "titulo": valor["title"], "valida": True,
                         "codigos": [], "digest": digest, "aceite_local": exige_aceite_local(valor)})
            if incluir_manifesto:
                item["manifesto"] = valor
        itens.append(item)
    return itens, len(arquivos)


def caminho_da_view(raiz: Path, view_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", view_id):
        raise ValueError(f"id de view inválido: {view_id!r}")
    return Path(raiz) / PASTA / f"{view_id}.view.yaml"


def texto_yaml(manifesto: dict[str, Any]) -> str:
    """O YAML que será gravado. Confere que ler de volta dá o mesmo valor (senão recusa)."""
    texto = yaml.safe_dump(manifesto, sort_keys=False, allow_unicode=True, default_flow_style=False, width=110)
    if ler_yaml(texto) != manifesto:
        raise ViewInvalida([_violacao("R1", "", "o manifesto não sobrevive à ida e volta em YAML")])
    return texto


def ref_do_projeto(nome: str | None, raiz: Path | None = None) -> str:
    """``project.ref`` das views do projeto: ``project:lcs:<nome em minúsculas, sem o que o Id não aceita>``.

    Sem nome no manifesto usa o nome da pasta, como o descritor faz para o id do projeto.
    """
    base = str(nome) if nome else (Path(raiz).resolve().name if raiz is not None else "")
    slug = re.sub(r"[^a-z0-9_-]+", "-", base.lower())
    slug = re.sub(r"^[^a-z0-9]+", "", slug)[:64]
    return f"project:lcs:{slug or 'projeto'}"


def _tamanho_do_manifesto(manifesto: Any) -> list[dict[str, str]]:
    """R2 do manifesto ainda sem validar nada: vem primeiro, porque a validação custa mais quanto maior o texto."""
    try:
        tamanho = len(jcs(manifesto))
    except RecursionError:
        return [_violacao("R3", "", f"mais de {LIMITE_PROFUNDIDADE} níveis de objetos e listas")]
    except (ValueError, TypeError):
        return [_violacao("R1", "", "o manifesto não é um valor JSON")]
    if tamanho > LIMITE_ARQUIVO:
        return [_violacao("R2", "", f"o manifesto passa de {LIMITE_ARQUIVO} bytes")]
    return []


def gravar_view(
    raiz: Path, view_id: str, manifesto: Any, digest_esperado: str | None, *, project_ref: str,
) -> dict[str, Any]:
    """Valida e grava ``views/<id>.view.yaml`` (nunca aceita nada: quem aceita é ``projeto aceitar``).

    ``project_ref`` é o ref do projeto aberto (``ref_do_projeto``): a view precisa falar dele.

    ``digest_esperado`` é o digest da view como o cliente a leu (``None``: o cliente diz que ela não existe).
    A ``version`` não pode diminuir; com a mesma ``version`` o conteúdo precisa ser o mesmo.
    """
    violacoes = _tamanho_do_manifesto(manifesto) or validar_manifesto(manifesto)
    if not violacoes and manifesto["id"] != view_id:
        violacoes = [_violacao("ID", "id", f"o id do manifesto ({manifesto['id']}) difere do da rota ({view_id})")]
    if not violacoes and manifesto["project"]["ref"] != project_ref:
        violacoes = [_violacao("PROJECT_REF", "project.ref",
                               f"a view fala de {manifesto['project']['ref']}, e o projeto aberto é {project_ref}")]
    if violacoes:
        raise ViewInvalida(violacoes)
    alvo = caminho_da_view(raiz, view_id)
    if alvo.parent.is_symlink():
        raise ValueError("views/ não pode ser um link simbólico")
    if alvo.is_symlink():
        raise ValueError("o arquivo da view é um link simbólico")
    anterior: dict[str, Any] | None = None
    if alvo.is_file():
        # Arquivo ilegível ou inválido conta como sem versão anterior: o cliente o substitui com digest nulo.
        try:
            lido, achados, _ = _ler_e_validar(alvo)
        except OSError:
            lido, achados = None, [_violacao("R1", "", "arquivo ilegível")]
        anterior = lido if isinstance(lido, dict) and not achados else None
    existente = digest_do_valor(anterior) if anterior is not None else None
    if existente != digest_esperado:
        raise ConflitoDeView("a view mudou desde a última leitura (digest diferente)")
    novo = digest_do_valor(manifesto)
    if anterior is not None:
        if manifesto["version"] < anterior["version"]:
            raise ConflitoDeView(f"a version não pode diminuir ({anterior['version']} para {manifesto['version']})")
        if manifesto["version"] == anterior["version"] and novo != existente:
            raise ConflitoDeView("o conteúdo mudou e a version não cresceu")
    texto = texto_yaml(manifesto)
    if len(texto.encode("utf-8")) > LIMITE_ARQUIVO:
        raise ViewInvalida([_violacao("R2", "", f"o arquivo passa de {LIMITE_ARQUIVO} bytes")])
    alvo.parent.mkdir(parents=True, exist_ok=True)
    descritor, temporario = tempfile.mkstemp(dir=alvo.parent, prefix=".view-")
    try:
        with os.fdopen(descritor, "w", encoding="utf-8") as saida:
            saida.write(texto)
        os.replace(temporario, alvo)
    except BaseException:
        Path(temporario).unlink(missing_ok=True)
        raise
    return {"id": view_id, "arquivo": f"{PASTA}/{alvo.name}", "digest": novo, "digest_anterior": existente,
            "versao": manifesto["version"], "aceite_local": exige_aceite_local(manifesto)}


# --------------------------------------------------------------------------------------------- source types (R21, R22)


def _refs_nao_locais(valor: Any, caminho: str = "") -> Iterator[str]:
    if isinstance(valor, dict):
        for chave, item in valor.items():
            if chave == "$ref" and not (isinstance(item, str) and item.startswith("#")):
                yield f"{caminho}.$ref" if caminho else "$ref"
            yield from _refs_nao_locais(item, f"{caminho}.{chave}" if caminho else str(chave))
    elif isinstance(valor, list):
        for indice, item in enumerate(valor):
            yield from _refs_nao_locais(item, f"{caminho}[{indice}]")


def _resolver_ref_local(raiz: Any, ref: str) -> Any:
    alvo = raiz
    for parte in ref[1:].lstrip("/").split("/") if ref[1:] else []:
        alvo = alvo[parte.replace("~1", "/").replace("~0", "~")]
    return alvo


def _candidatos(esquema: Any, raiz: Any) -> list[dict[str, Any]]:
    vistos: list[dict[str, Any]] = []
    pilha = [esquema]
    while pilha:
        atual = pilha.pop()
        if not isinstance(atual, dict) or any(atual is v for v in vistos):
            continue
        vistos.append(atual)
        ref = atual.get("$ref")
        if isinstance(ref, str) and ref.startswith("#"):
            try:
                pilha.append(_resolver_ref_local(raiz, ref))
            except (KeyError, TypeError):
                pass
        for chave in ("allOf", "anyOf", "oneOf"):
            if isinstance(atual.get(chave), list):
                pilha.extend(atual[chave])
        if isinstance(atual.get("items"), dict):
            pilha.append(atual["items"])
    return vistos


def caminho_declarado(esquema: dict[str, Any], caminho: str) -> bool:
    """R22: cada segmento do caminho é chave de ``properties`` (``additionalProperties`` não declara nada)."""
    atuais: list[Any] = [esquema]
    for segmento in caminho.split("."):
        proximos: list[Any] = []
        for atual in atuais:
            for candidato in _candidatos(atual, esquema):
                propriedades = candidato.get("properties")
                if isinstance(propriedades, dict) and segmento in propriedades:
                    proximos.append(propriedades[segmento])
        if not proximos:
            return False
        atuais = proximos
    return True


def validar_source_type(definicao: Any) -> list[dict[str, str]]:
    """Schema, R4 (operações únicas), R7, R21 e R22 de uma definição ``seif.view-source-type.v1``."""
    if not isinstance(definicao, dict):
        return [_violacao("SCHEMA", "", "a definição precisa ser um objeto")]
    erros = violacoes_de_schema(definicao, "view-source-type-v1.schema.json")
    if erros:
        return erros
    saida = violacoes_de_textos(definicao)
    ids = [o["id"] for o in definicao.get("operations", [])]
    for repetido in _duplicados(ids):
        saida.append(_violacao("R4", "operations", f"id repetido: {repetido}"))
    embutidos = {"params": definicao["params"]}
    if "schema" in definicao["response"]:
        embutidos["response.schema"] = definicao["response"]["schema"]
    for nome, esquema in embutidos.items():
        for caminho in _refs_nao_locais(esquema):
            saida.append(_violacao("R22", f"{nome}.{caminho}", "$ref que não é local"))
        try:
            Draft202012Validator.check_schema(esquema)
        except Exception as exc:  # noqa: BLE001 - jsonschema.SchemaError e derivados
            saida.append(_violacao("R22", nome, f"não é JSON Schema 2020-12: {str(exc)[:120]}"))
    id_major = re.search(r"\.v([1-9][0-9]*)$", definicao["id"])
    if id_major and int(definicao["version"].split(".")[0]) != int(id_major.group(1)):
        saida.append(_violacao("R22", "version", "o MAJOR da versão precisa ser o <n> de v<n> do id"))
    propriedades = definicao["params"].get("properties", {})
    for nome in definicao.get("variables", {}):
        if nome not in propriedades:
            saida.append(_violacao("R22", f"variables.{nome}", "variável de um parâmetro que params não declara"))
    if "schema" in definicao["response"]:
        esquema_resposta = definicao["response"]["schema"]
        caminhos = [(f"outputs.{k}.path", o["path"]) for k, o in definicao["outputs"].items() if "path" in o]
        if "dynamic_operations" in definicao:
            caminhos.append(("dynamic_operations.path", definicao["dynamic_operations"]["path"]))
        observacoes = [("freshness.observed_at.field", definicao["freshness"]["observed_at"])]
        observacoes += [(f"outputs.{k}.freshness.observed_at.field", o["freshness"]["observed_at"])
                        for k, o in definicao["outputs"].items() if "freshness" in o]
        caminhos += [(n, f["field"]) for n, f in observacoes if f.get("from") == "response" and "field" in f]
        for onde, caminho in caminhos:
            if not caminho_declarado(esquema_resposta, caminho):
                saida.append(_violacao("R22", onde, f"o caminho {caminho!r} não é declarado no schema da resposta"))
    return saida
