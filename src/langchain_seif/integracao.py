"""Porta ``integracao`` (S9c): adaptadores externos sobre releases.

O framework não conhece nenhum consumidor. Um adaptador implementa ``Integracao``, mora
**fora** deste repositório e é registrado pelo operador em ``INTEGRACOES_PERMITIDAS``
(``"modulo:Classe"``); nada é importado fora dessa lista. O que for do adaptador fica em
``extensoes`` sob o namespace dele (``x-<nome>``), dentro do digest do release e fora do
``contrato_digest`` das tools. Namespace sem adaptador registrado é aviso, não erro.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import yaml
from pydantic import BaseModel, ValidationError

from langchain_seif.release import NAMESPACE_RE, ReleaseExtensoes

ARQUIVO_EXTENSOES = "extensoes.yaml"


@dataclass
class RelatorioIntegracao:
    ok: bool
    erros: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


@runtime_checkable
class Integracao(Protocol):
    nome: str
    namespace: str
    schema_extensao: type[BaseModel]

    def validar(self, release: Any) -> RelatorioIntegracao: ...

    def exportar(self, release: Any, destino: Path) -> list[Path]: ...


class IntegracaoInvalida(ValueError):
    pass


def carregar_integracao(referencia: str, permitidas: list[str] | None = None) -> Integracao:
    """Importa ``modulo:Classe`` só se estiver na lista permitida do operador."""
    if permitidas is None:
        from langchain_seif.config import get_settings

        permitidas = list(get_settings().INTEGRACOES_PERMITIDAS)
    if referencia not in permitidas:
        raise IntegracaoInvalida(f"integração fora da lista permitida do operador: {referencia}")
    modulo, _, classe = referencia.partition(":")
    if not modulo or not classe:
        raise IntegracaoInvalida(f"referência deve ser 'modulo:Classe': {referencia}")
    try:
        instancia = getattr(importlib.import_module(modulo), classe)()
    except (ImportError, AttributeError, TypeError) as exc:
        raise IntegracaoInvalida(f"não foi possível carregar {referencia}: {type(exc).__name__}") from exc
    if not isinstance(instancia, Integracao):
        raise IntegracaoInvalida(f"{referencia} não implementa a porta Integracao")
    if not NAMESPACE_RE.match(instancia.namespace) or instancia.namespace != f"x-{instancia.nome}":
        raise IntegracaoInvalida(f"namespace de {referencia} deve ser 'x-<nome>': {instancia.namespace!r}")
    if not (isinstance(instancia.schema_extensao, type) and issubclass(instancia.schema_extensao, BaseModel)):
        raise IntegracaoInvalida(f"schema_extensao de {referencia} deve ser um modelo Pydantic")
    return instancia


def integracoes_registradas(permitidas: list[str] | None = None) -> dict[str, Integracao]:
    """Namespace → adaptador, para cada referência da lista permitida."""
    if permitidas is None:
        from langchain_seif.config import get_settings

        permitidas = list(get_settings().INTEGRACOES_PERMITIDAS)
    registradas: dict[str, Integracao] = {}
    for referencia in permitidas:
        instancia = carregar_integracao(referencia, permitidas)
        if instancia.namespace in registradas:
            raise IntegracaoInvalida(f"namespace registrado duas vezes: {instancia.namespace}")
        registradas[instancia.namespace] = instancia
    return registradas


def extensoes_do_projeto(raiz: Path) -> ReleaseExtensoes:
    """``extensoes.yaml`` do projeto (opcional), no formato de ``ReleaseExtensoes``."""
    arquivo = Path(raiz) / ARQUIVO_EXTENSOES
    if not arquivo.is_file() or arquivo.is_symlink():
        return ReleaseExtensoes()
    try:
        dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
        return ReleaseExtensoes.model_validate(dados)
    except (yaml.YAMLError, ValidationError) as exc:
        raise IntegracaoInvalida(f"{ARQUIVO_EXTENSOES} inválido: {exc}") from exc


def conferir_extensoes(
    extensoes: ReleaseExtensoes, registradas: dict[str, Integracao]
) -> RelatorioIntegracao:
    """Valida cada namespace com o schema do adaptador; sem adaptador, só avisa."""
    relatorio = RelatorioIntegracao(ok=True)
    for namespace in sorted(extensoes.namespaces_usados()):
        adaptador = registradas.get(namespace)
        if adaptador is None:
            relatorio.avisos.append(f"namespace {namespace} sem adaptador registrado: guardado sem validação")
            continue
        dados = extensoes.do_namespace(namespace)
        valores = [dados["release"], dados["equipe"], *dados["tool"].values(), *dados["consumer"].values()]
        for valor in (v for v in valores if v is not None):
            try:
                adaptador.schema_extensao.model_validate(valor)
            except ValidationError as exc:
                relatorio.ok = False
                relatorio.erros.append(f"{namespace}: {exc.errors()[0].get('msg')}")
    return relatorio
