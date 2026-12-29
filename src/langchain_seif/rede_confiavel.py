"""Declarações de endereços da rede confiável do projeto.

O modo é opt-in: só lê ``rede_confiavel`` em ``projeto.yaml`` e as duas listas de
ambiente que já existem. Hosts declarados publicam a API em :8443 e o Workstation
em :10000, atrás do proxy HTTPS do tailnet.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import yaml

from langchain_seif.config import get_settings
from langchain_seif.projects import get_project_root

PORTA_API_PUBLICA = 8443
PORTA_WORKSTATION_PUBLICA = 10000


def _lista_texto(valor: object, chave: str) -> list[str]:
    if not isinstance(valor, list) or any(not isinstance(item, str) or not item.strip() for item in valor):
        raise ValueError(f"rede_confiavel.{chave} precisa ser uma lista de textos não vazios")
    return [item.strip() for item in valor]


def _declaracoes_projeto() -> tuple[list[str], list[str]]:
    raiz = get_project_root()
    if raiz is None:
        return [], []
    try:
        manifesto = yaml.safe_load((raiz / "projeto.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError("Não foi possível ler rede_confiavel em projeto.yaml") from exc
    if not isinstance(manifesto, dict):
        raise TypeError("projeto.yaml precisa conter um objeto")
    declaracao = manifesto.get("rede_confiavel")
    if declaracao is None:
        return [], []
    if not isinstance(declaracao, dict):
        raise TypeError("rede_confiavel precisa ser um objeto")
    desconhecidas = set(declaracao) - {"origens", "hosts"}
    if desconhecidas:
        raise ValueError(f"Chave desconhecida em rede_confiavel: {min(desconhecidas)}")
    return _lista_texto(declaracao.get("origens", []), "origens"), _lista_texto(declaracao.get("hosts", []), "hosts")


def _host_declarado(valor: str) -> tuple[str, int | None] | None:
    valor = valor.strip().lower()
    if not valor or any(c in valor for c in "/@ \\?#"):
        return None
    if valor.startswith("["):
        fim = valor.find("]")
        if fim < 0:
            return None
        nome, resto = valor[1:fim], valor[fim + 1:]
        if resto and not resto.startswith(":"):
            return None
        texto_porta = resto[1:] if resto else ""
        if resto and not texto_porta:
            return None
        nome_url = f"[{nome}]"
    else:
        nome, separador, texto_porta = valor.partition(":")
        if separador and (not texto_porta or ":" in texto_porta):
            return None
        nome_url = nome
    if not nome:
        return None
    if texto_porta and (not texto_porta.isdigit() or not 1 <= int(texto_porta) <= 65535):
        return None
    return nome_url, int(texto_porta) if texto_porta else None


def _origem_valida(valor: str) -> str | None:
    try:
        url = urlsplit(valor)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            return None
        if url.path not in {"", "/"} or url.query or url.fragment:
            return None
        porta = url.port
    except ValueError:
        return None
    esquema = url.scheme.lower()
    host = url.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    padrao = 443 if esquema == "https" else 80
    netloc = f"{host}:{porta}" if porta is not None and porta != padrao else host
    return f"{esquema}://{netloc}"


def declaracoes_rede() -> dict[str, list[str]]:
    """Combina os hosts e origens do projeto com as variáveis de ambiente legadas."""
    origens_projeto, hosts_projeto = _declaracoes_projeto()
    config = get_settings()
    origens: list[str] = []
    for origem in [*origens_projeto, *config.API_ORIGENS_PERMITIDAS]:
        normalizada = _origem_valida(origem)
        if normalizada and normalizada not in origens:
            origens.append(normalizada)
    hosts: list[str] = []
    for host in [*hosts_projeto, *config.API_HOSTS_PERMITIDOS]:
        normalizado = _host_declarado(host)
        if normalizado and normalizado not in hosts:
            hosts.append(normalizado)
    return {"origens": origens, "hosts": [f"{host}:{porta}" if porta else host for host, porta in hosts]}


def rede_confiavel_publica() -> dict[str, list[str]]:
    """Endereços públicos declarados, sem token, caminho local ou informação de projeto."""
    declaracoes = declaracoes_rede()
    api: list[str] = []
    workstation: list[str] = []
    for entrada in declaracoes["hosts"]:
        host = _host_declarado(entrada)
        if host is None:
            continue
        nome, porta_declarada = host
        api_porta = porta_declarada or PORTA_API_PUBLICA
        api_url = f"https://{nome}:{api_porta}"
        station_url = f"https://{nome}:{PORTA_WORKSTATION_PUBLICA}"
        if api_url not in api:
            api.append(api_url)
        if station_url not in workstation:
            workstation.append(station_url)
    return {"api": api, "workstation": workstation}


def host_rede_permitido(host: str, porta: int) -> bool:
    """Host do proxy, na porta pública correspondente ao host declarado."""
    recebido = _host_declarado(host)
    if recebido is None:
        return False
    nome, porta_recebida = recebido
    for entrada in declaracoes_rede()["hosts"]:
        declarado = _host_declarado(entrada)
        if declarado is None:
            continue
        nome_declarado, porta_declarada = declarado
        porta_esperada = porta_declarada or PORTA_API_PUBLICA
        if nome == nome_declarado and (porta_recebida or 80) == porta and porta_esperada == porta:
            return True
    return False
