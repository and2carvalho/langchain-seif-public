"""Destinos de execução (S20): onde um consumer pode rodar fora do motor, só como proposta.

O projeto declara em ``projeto.yaml`` a chave ``execucao.destinos[]`` com ``tipo``, ``modo``
(``hospedado``, ``ponte``, ``incorporado``) e ``consumers``. A declaração não dá autoridade
nenhuma: não libera tool, não dispensa aceite e não prova que algo rodou. Cada ``tipo`` tem um
adaptador na porta ``integracao`` (``adaptadores/destino_*.py``) que exporta o consumer no
formato do destino e importa de volta **como proposta**.

Este módulo não conhece nenhum destino. Ele guarda o que os adaptadores compartilham: o modelo
da declaração, a leitura confinada, a recusa de segredos (eles ficam no destino), o nível de
observação (``UNAVAILABLE`` ou ``UNKNOWN``, nunca observado, porque nenhum driver deste
framework vê os bytes do destino) e a gravação da proposta em ``.langchain-seif/propostas/``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

FORMATO_EXPORTACAO = "langchain-seif.destino-export.v1"
FORMATO_PROPOSTA = "langchain-seif.destino-proposta.v1"
MODOS = ("hospedado", "ponte", "incorporado")
LIMITE_ENTRADA = 1_000_000
LIMITE_TRECHO = 4000
NIVEL_INDISPONIVEL = "UNAVAILABLE"
NIVEL_DESCONHECIDO = "UNKNOWN"

_TIPO = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
ID_CONSUMER = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SEGREDO_CHAVE = re.compile(
    r"(?i)(?:[\w-]*[_-])?(?:api[_-]?key|[\w-]*token|password|passwd|senha|"
    r"private[_-]?key|secret|segredo|authorization|credentials?)\Z"
)


class DestinosInvalidos(ValueError):
    """``execucao.destinos`` mal formado."""


class DestinoRecusado(ValueError):
    """Entrada de destino recusada (segredo, tamanho, caminho ou formato)."""


class Destino(BaseModel):
    """Uma entrada de ``execucao.destinos[]``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tipo: str
    modo: Literal["hospedado", "ponte", "incorporado"]
    consumers: list[str] = Field(min_length=1, max_length=100)

    @field_validator("tipo")
    @classmethod
    def _tipo_valido(cls, valor: str) -> str:
        if not _TIPO.match(valor):
            raise ValueError(f"tipo de destino inválido: {valor!r}")
        return valor

    @field_validator("consumers")
    @classmethod
    def _consumers_validos(cls, valor: list[str]) -> list[str]:
        ruins = [c for c in valor if not isinstance(c, str) or not ID_CONSUMER.match(c)]
        if ruins:
            raise ValueError(f"consumer com id fora do formato: {ruins}")
        if len(set(valor)) != len(valor):
            raise ValueError("consumers repetidos")
        return valor


# --------------------------------------------------------------------------- segredos


def _percorrer(valor: Any, caminho: str) -> None:
    from langchain_seif.contexto import _SEGREDOS

    if isinstance(valor, dict):
        for chave, item in valor.items():
            if _SEGREDO_CHAVE.fullmatch(str(chave)) and item:
                raise DestinoRecusado(f"possível segredo em {caminho}/{chave}: segredos ficam no destino")
            _percorrer(item, f"{caminho}/{chave}")
    elif isinstance(valor, (list, tuple)):
        for indice, item in enumerate(valor):
            _percorrer(item, f"{caminho}[{indice}]")
    elif isinstance(valor, str) and _SEGREDOS.search(valor):
        raise DestinoRecusado(f"possível segredo em {caminho}: segredos ficam no destino")


def conferir_sem_segredos(valor: Any, onde: str = "documento") -> None:
    """Recusa o valor se alguma chave ou texto parece segredo."""
    _percorrer(valor, onde)


# --------------------------------------------------------------------------- declaração


def destinos_do_manifesto(manifesto: dict[str, Any]) -> list[Destino]:
    """``execucao.destinos[]`` de um ``projeto.yaml`` já lido (vazio se a chave não existe)."""
    execucao = manifesto.get("execucao")
    if execucao is None:
        return []
    if not isinstance(execucao, dict):
        raise DestinosInvalidos("execucao deve ser um objeto")
    bruto = execucao.get("destinos")
    if bruto is None:
        return []
    if not isinstance(bruto, list):
        raise DestinosInvalidos("execucao.destinos deve ser uma lista")
    try:
        conferir_sem_segredos(bruto, "execucao.destinos")
    except DestinoRecusado as exc:
        raise DestinosInvalidos(str(exc)) from exc
    destinos: list[Destino] = []
    for indice, item in enumerate(bruto):
        try:
            destinos.append(Destino.model_validate(item))
        except ValidationError as exc:
            erro = exc.errors()[0]
            local = ".".join(str(p) for p in erro["loc"])
            raise DestinosInvalidos(f"execucao.destinos[{indice}] {local}: {erro['msg']}") from exc
    pares = [(d.tipo, d.modo) for d in destinos]
    if len(set(pares)) != len(pares):
        raise DestinosInvalidos("execucao.destinos repete o mesmo tipo e modo")
    return destinos


def ler_destinos(raiz: Path | str) -> list[Destino]:
    """Lê ``execucao.destinos[]`` de ``<raiz>/projeto.yaml`` (arquivo comum, sem symlink)."""
    arquivo = Path(raiz) / "projeto.yaml"
    if arquivo.is_symlink() or not arquivo.is_file():
        raise DestinosInvalidos("projeto.yaml ausente ou symlink")
    try:
        dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise DestinosInvalidos(f"projeto.yaml ilegível: {type(exc).__name__}") from exc
    if not isinstance(dados, dict):
        raise DestinosInvalidos("projeto.yaml deve conter um objeto")
    return destinos_do_manifesto(dados)


# --------------------------------------------------------------------------- release


def consumers_do_release(release: Any) -> dict[str, dict[str, Any]]:
    """``consumer_id`` → agente, instruções e, por objetivo, as tools liberadas do release.

    A aprovação vem do manifesto do release; tool que ele não lista fica ``humana``.
    """
    from langchain_seif.models import AgenteClasse
    from langchain_seif.services import composicao

    aprovacao = {t.nome: t.aprovacao for t in release.manifesto.tools}
    contratos = release.contratos_das_tools()
    saida: dict[str, dict[str, Any]] = {}
    sessao = release._sessao
    for agente in sorted(sessao.query(AgenteClasse).all(), key=lambda a: a.nome):
        objetivos: dict[str, list[dict[str, Any]]] = {}
        for objetivo in sorted(agente.objetivos, key=lambda o: o.nome):
            comandos = composicao.resolver_comandos_do_objetivo(sessao, objetivo.id, apenas_liberadas=True)
            tools = []
            for comando in comandos:
                nome = comando.nome_tool or comando.nome
                tools.append({
                    "nome": nome, "efeito": comando.efeito,
                    "aprovacao": aprovacao.get(nome, "humana"),
                    "contrato_digest": (contratos.get(nome) or {}).get("contrato_digest"),
                })
            objetivos[objetivo.nome] = sorted(tools, key=lambda t: t["nome"])
        consumer = agente.consumer_id or agente.nome
        saida[consumer] = {"agente": agente.nome, "instrucoes": agente.papel or "", "objetivos": objetivos}
    return saida


def conferir_destinos(destinos: list[Destino], release: Any) -> list[str]:
    """Problemas entre a declaração e o release (lista vazia se confere)."""
    existentes = set(consumers_do_release(release))
    problemas = []
    for destino in destinos:
        for consumer in destino.consumers:
            if consumer not in existentes:
                problemas.append(f"{destino.tipo}/{destino.modo}: consumer fora do release: {consumer}")
    return problemas


# --------------------------------------------------------------------------- observação


def observacao(*, afirmacao_do_destino: bool = False) -> dict[str, Any]:
    """Nível de observação de uma execução num destino externo.

    Nenhum driver deste framework vê os bytes do destino (isso espera o ``ctx serve`` e um
    coletor de traces), então o nível nunca é de observação: ``UNAVAILABLE`` quando nada foi
    informado e ``UNKNOWN`` quando o destino afirma algo (recibo, HTTP 2xx, trace) que não
    pode ser conferido. ``observado_por`` fica vazio: ninguém observou.
    """
    if afirmacao_do_destino:
        return {"observado_por": None, "nivel": NIVEL_DESCONHECIDO,
                "motivo": "o destino afirma algo que nenhum driver conferiu"}
    return {"observado_por": None, "nivel": NIVEL_INDISPONIVEL,
            "motivo": "sem driver que veja os bytes do destino (ctx serve e coletor de traces ausentes)"}


# --------------------------------------------------------------------------- arquivos


def sha256(dados: bytes | str) -> str:
    bruto = dados.encode("utf-8") if isinstance(dados, str) else dados
    return "sha256:" + hashlib.sha256(bruto).hexdigest()


def nome_de_arquivo(consumer: str) -> str:
    """Nome seguro de arquivo para um ``consumer_id`` (sem separadores, sem ponto inicial)."""
    nome = re.sub(r"[^A-Za-z0-9._-]+", "-", consumer).strip("-.")
    if not nome:
        raise DestinoRecusado(f"consumer sem nome de arquivo seguro: {consumer!r}")
    return nome


def escrever_confinado(base: Path, relativo: str, texto: str) -> Path:
    """Grava ``texto`` em ``base/relativo``, recusando o que sair de ``base`` ou passar por symlink."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    raiz = base.resolve()
    alvo = raiz.joinpath(*relativo.split("/"))
    for ancestral in (alvo, *alvo.parents):
        if ancestral == raiz:
            break
        if ancestral.is_symlink():
            raise DestinoRecusado(f"symlink no caminho de saída: {relativo}")
    if not alvo.resolve().is_relative_to(raiz):
        raise DestinoRecusado(f"caminho de saída fora do destino: {relativo}")
    alvo.parent.mkdir(parents=True, exist_ok=True)
    alvo.write_text(texto, encoding="utf-8")
    return alvo


def ler_entrada(caminho: Path | str) -> bytes:
    """Lê um arquivo de entrada estrangeiro: comum, sem symlink e dentro do limite."""
    arquivo = Path(caminho)
    if arquivo.is_symlink() or not arquivo.is_file():
        raise DestinoRecusado(f"entrada ausente ou symlink: {arquivo.name}")
    if arquivo.stat().st_size > LIMITE_ENTRADA:
        raise DestinoRecusado(f"entrada grande demais: {arquivo.name}")
    return arquivo.read_bytes()


def ler_json(caminho: Path | str) -> dict[str, Any]:
    try:
        dados = json.loads(ler_entrada(caminho).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DestinoRecusado(f"JSON ilegível: {Path(caminho).name}") from exc
    if not isinstance(dados, dict):
        raise DestinoRecusado(f"JSON deve ser um objeto: {Path(caminho).name}")
    return dados


# --------------------------------------------------------------------------- proposta


def tool_proposta(nome: str, *, no_release: bool | None) -> dict[str, Any]:
    """Tool pedida por uma origem estrangeira: nasce em quarentena, sem decisão de aprovação."""
    return {"nome": nome, "estado": "quarentena", "aprovacao": "humana", "efeito": None,
            "no_release": no_release}


def montar_proposta(
    *, tipo: str, origem: str, origem_digest: str, consumers: list[dict[str, Any]],
    ignorados: list[str], divergencias: list[str], avisos: list[str], afirmacao_do_destino: bool = False,
) -> dict[str, Any]:
    """Proposta de importação: nada é aplicado e nenhuma tool ganha liberação."""
    proposta = {
        "formato": FORMATO_PROPOSTA, "estado": "proposta", "aplicada": False, "tipo": tipo,
        "origem": {"nome": origem, "digest": origem_digest},
        "consumers": consumers, "ignorados": sorted(set(ignorados)),
        "divergencias": divergencias, "avisos": avisos,
        "observacao": observacao(afirmacao_do_destino=afirmacao_do_destino),
        "proximo_passo": "Revisar. Nada foi aplicado: liberação, aprovação e efeito das tools são "
                         "decisão do operador, com aceite local.",
    }
    conferir_sem_segredos(proposta, "proposta")
    return proposta


def gravar_proposta(proposta: dict[str, Any], raiz: Path | str) -> str:
    """``.langchain-seif/propostas/destino-<tipo>-<digest>.json``; devolve o caminho relativo."""
    raiz = Path(raiz).resolve()
    from langchain_seif.config import pasta_estado

    pasta = pasta_estado(raiz) / "propostas"
    if pasta.is_symlink() or pasta.parent.is_symlink():
        raise DestinoRecusado("pasta de propostas é symlink")
    pasta.mkdir(parents=True, exist_ok=True)
    if not pasta.resolve().is_relative_to(raiz):
        raise DestinoRecusado("pasta de propostas fora do projeto")
    texto = json.dumps(proposta, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    curto = sha256(texto)[7:19]
    destino = pasta / f"destino-{proposta['tipo']}-{curto}.json"
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".prop-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as saida:
            saida.write(texto)
        os.replace(temporario, destino)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)
    return destino.relative_to(raiz).as_posix()
