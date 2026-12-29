"""Fluxo declarativo de ``fluxos/<id>.yaml``: carga, herança, achatamento e texto (S7b).

Alvos de ``em_sucesso`` e ``em_falha``: o id de um passo **posterior**, ``fim`` (término
com sucesso) ou ``falha`` (término com falha). Só há saltos para frente, então o fluxo
termina sempre. Sem ``em_sucesso``, segue o próximo passo da lista (ou ``fim``); sem
``em_falha``, termina em ``falha``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from langchain_seif.condicoes import CondicaoInvalida, validar_condicao

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Ids de passos achatados de subfluxos levam "<passo>." de prefixo.
PASSO_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,255}$")
FIM, FALHA = "fim", "falha"
PROFUNDIDADE_MAX = 5
TIPOS = ("tool", "skill", "verificacao", "subfluxo", "humano")


class FluxoInvalido(ValueError):
    pass


class FluxoSemAceite(PermissionError):
    """O arquivo do fluxo não tem aceite local com o digest atual."""


class Passo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    tipo: Literal["tool", "skill", "verificacao", "subfluxo", "humano"] = "tool"
    capacidade: str | None = None
    tool: str | None = None  # só para fluxos montados em código (modo rotina)
    skill: str | None = None
    subfluxo: str | None = None
    mensagem: str | None = None
    verifica: Any = None
    quando: Any = None
    entrada: dict[str, str | int | float | bool] = Field(default_factory=dict)
    em_sucesso: str | None = None
    em_falha: str | None = None
    grava_em: str | None = None
    fixo: bool = False

    @model_validator(mode="after")
    def _coerente(self) -> Passo:
        if not PASSO_ID_RE.match(self.id):
            raise ValueError(f"id de passo inválido: {self.id!r}")
        exigido = {
            "tool": (self.capacidade is not None) != (self.tool is not None),
            "skill": self.skill is not None,
            "verificacao": self.verifica is not None,
            "subfluxo": self.subfluxo is not None,
            "humano": self.mensagem is not None,
        }[self.tipo]
        if not exigido:
            raise ValueError(f"passo '{self.id}': campos incompatíveis com tipo '{self.tipo}'")
        for campo, valor in (
            ("capacidade", self.capacidade), ("tool", self.tool),
            ("skill", self.skill), ("subfluxo", self.subfluxo),
        ):
            if valor is not None and self.tipo != ("tool" if campo in {"capacidade", "tool"} else campo):
                raise ValueError(f"passo '{self.id}': '{campo}' não cabe no tipo '{self.tipo}'")
        if self.tipo == "subfluxo" and self.quando is not None:
            raise ValueError(f"passo '{self.id}': subfluxo não aceita 'quando' (use um passo verificacao)")
        for campo in ("quando", "verifica"):
            valor = getattr(self, campo)
            if valor is not None:
                try:
                    validar_condicao(valor)
                except CondicaoInvalida as exc:
                    raise ValueError(f"passo '{self.id}': {exc}") from exc
        return self


class Fluxo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    extends: str | None = None
    remover: list[str] = Field(default_factory=list)
    passos: list[Passo] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ids(self) -> Fluxo:
        if not ID_RE.match(self.id):
            raise ValueError(f"id de fluxo inválido: {self.id!r}")
        ids = [p.id for p in self.passos]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de passo repetidos")
        return self


def caminho_fluxo(raiz: Path, fluxo_id: str) -> Path:
    if not ID_RE.match(fluxo_id):
        raise FluxoInvalido(f"id de fluxo inválido: {fluxo_id!r}")
    return Path(raiz).resolve() / "fluxos" / f"{fluxo_id}.yaml"


def relativo_fluxo(fluxo_id: str) -> str:
    return f"fluxos/{fluxo_id}.yaml"


def _parse(conteudo: bytes, fluxo_id: str) -> Fluxo:
    try:
        dados = yaml.safe_load(conteudo.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise FluxoInvalido(f"fluxo '{fluxo_id}': YAML inválido") from exc
    if not isinstance(dados, dict):
        raise FluxoInvalido(f"fluxo '{fluxo_id}': o arquivo deve ser um mapa")
    try:
        fluxo = Fluxo.model_validate(dados)
    except ValueError as exc:
        raise FluxoInvalido(f"fluxo '{fluxo_id}': {exc}") from exc
    if any("." in p.id for p in fluxo.passos):
        raise FluxoInvalido(f"fluxo '{fluxo_id}': ids de passo não podem conter '.'")
    if any(p.tool is not None for p in fluxo.passos):
        raise FluxoInvalido(
            f"fluxo '{fluxo_id}': use 'capacidade'; 'tool' só existe em rotinas montadas em código"
        )
    if fluxo.id != fluxo_id:
        raise FluxoInvalido(f"fluxo '{fluxo_id}': o campo id diz {fluxo.id!r}")
    return fluxo


def digest_bytes(conteudo: bytes) -> str:
    return "sha256:" + hashlib.sha256(conteudo).hexdigest()


def _ler_aceito(raiz: Path, fluxo_id: str, aceito: Callable[[str], str | None] | None) -> bytes:
    arquivo = caminho_fluxo(raiz, fluxo_id)
    if not arquivo.is_file() or arquivo.is_symlink():
        raise FluxoInvalido(f"fluxo '{fluxo_id}' inexistente")
    conteudo = arquivo.read_bytes()
    if aceito is not None and aceito(relativo_fluxo(fluxo_id)) != digest_bytes(conteudo):
        raise FluxoSemAceite(f"fluxo '{fluxo_id}' sem aceite local para o conteúdo atual")
    return conteudo


def carregar_fluxo(
    raiz: Path,
    fluxo_id: str,
    *,
    aceito: Callable[[str], str | None] | None = None,
    _cadeia: tuple[str, ...] = (),
) -> Fluxo:
    """Carrega o fluxo resolvendo ``extends``.

    Com ``aceito`` (função arquivo → digest aceito), cada arquivo lido precisa ter aceite
    do **mesmo conteúdo** que foi lido (sem janela entre conferir e usar).
    """
    if fluxo_id in _cadeia or len(_cadeia) >= PROFUNDIDADE_MAX:
        raise FluxoInvalido(f"herança de fluxo cíclica ou profunda demais: {' > '.join((*_cadeia, fluxo_id))}")
    filho = _parse(_ler_aceito(raiz, fluxo_id, aceito), fluxo_id)
    if filho.extends is None:
        if filho.remover:
            raise FluxoInvalido(f"fluxo '{fluxo_id}': 'remover' só vale com 'extends'")
        return _validar_alvos(filho)
    pai = carregar_fluxo(raiz, filho.extends, aceito=aceito, _cadeia=(*_cadeia, fluxo_id))
    por_id = {p.id: p for p in pai.passos}
    for alvo in filho.remover:
        if alvo not in por_id:
            raise FluxoInvalido(f"fluxo '{fluxo_id}': não há passo '{alvo}' para remover")
        if por_id[alvo].fixo:
            raise FluxoInvalido(f"fluxo '{fluxo_id}': o passo '{alvo}' é fixo no pai")
    passos = [p for p in pai.passos if p.id not in set(filho.remover)]
    indices = {p.id: i for i, p in enumerate(passos)}
    for passo in filho.passos:
        original = por_id.get(passo.id)
        if original is not None and original.fixo:
            raise FluxoInvalido(f"fluxo '{fluxo_id}': o passo '{passo.id}' é fixo no pai")
        if passo.id in indices:
            passos[indices[passo.id]] = passo
        else:
            indices[passo.id] = len(passos)
            passos.append(passo)
    return _validar_alvos(Fluxo(id=fluxo_id, passos=passos))


def _validar_alvos(fluxo: Fluxo) -> Fluxo:
    posicao = {p.id: i for i, p in enumerate(fluxo.passos)}
    for i, passo in enumerate(fluxo.passos):
        for alvo in (passo.em_sucesso, passo.em_falha):
            if alvo is None or alvo in {FIM, FALHA}:
                continue
            if alvo not in posicao:
                raise FluxoInvalido(f"fluxo '{fluxo.id}': passo '{passo.id}' aponta para '{alvo}' inexistente")
            if posicao[alvo] <= i:
                raise FluxoInvalido(
                    f"fluxo '{fluxo.id}': passo '{passo.id}' só pode saltar para passos posteriores"
                )
    return fluxo


def ids_envolvidos(
    raiz: Path, fluxo_id: str, *, aceito: Callable[[str], str | None] | None = None
) -> list[str]:
    """Todos os fluxos lidos para resolver ``fluxo_id`` (herança e subfluxos)."""
    vistos: dict[str, None] = {}

    def visitar(identificador: str, cadeia: tuple[str, ...]) -> None:
        if identificador in cadeia or len(cadeia) >= PROFUNDIDADE_MAX:
            raise FluxoInvalido(f"fluxos cíclicos ou profundos demais: {' > '.join((*cadeia, identificador))}")
        vistos[identificador] = None
        carregado = carregar_fluxo(raiz, identificador, aceito=aceito)
        arquivo_bruto = _parse(_ler_aceito(raiz, identificador, aceito), identificador)
        if arquivo_bruto.extends:
            visitar(arquivo_bruto.extends, (*cadeia, identificador))
        for passo in carregado.passos:
            if passo.tipo == "subfluxo" and passo.subfluxo:
                visitar(passo.subfluxo, (*cadeia, identificador))

    visitar(fluxo_id, ())
    return list(vistos)


def achatar(
    fluxo: Fluxo, carregar: Callable[[str], Fluxo], *, _cadeia: tuple[str, ...] = ()
) -> Fluxo:
    """Substitui cada passo ``subfluxo`` pelos passos do subfluxo (ids com prefixo ``<id>.``).

    O ``fim`` do subfluxo leva ao ``em_sucesso`` do passo e a ``falha`` ao ``em_falha``.
    Todos os passos do resultado têm ``em_sucesso`` e ``em_falha`` explícitos.
    """
    if fluxo.id in _cadeia or len(_cadeia) >= PROFUNDIDADE_MAX:
        raise FluxoInvalido(f"subfluxos cíclicos ou profundos demais: {' > '.join((*_cadeia, fluxo.id))}")
    entrada: dict[str, str] = {}  # id do passo subfluxo -> primeiro passo do bloco
    blocos: dict[str, list[Passo]] = {}
    for passo in fluxo.passos:
        if passo.tipo != "subfluxo":
            continue
        interno = achatar(carregar(passo.subfluxo or ""), carregar, _cadeia=(*_cadeia, fluxo.id))
        if not interno.passos:
            raise FluxoInvalido(f"subfluxo '{interno.id}' sem passos")
        blocos[passo.id] = [p.model_copy(update={"id": f"{passo.id}.{p.id}"}) for p in interno.passos]
        entrada[passo.id] = blocos[passo.id][0].id

    def alvo(valor: str | None, padrao: str) -> str:
        escolhido = valor or padrao
        return entrada.get(escolhido, escolhido)

    saida: list[Passo] = []
    for i, passo in enumerate(fluxo.passos):
        if i + 1 < len(fluxo.passos):
            seguinte = alvo(fluxo.passos[i + 1].id, FIM)
        else:
            seguinte = FIM
        sucesso = alvo(passo.em_sucesso, seguinte)
        falha = alvo(passo.em_falha, FALHA)
        if passo.tipo != "subfluxo":
            saida.append(passo.model_copy(update={"em_sucesso": sucesso, "em_falha": falha}))
            continue
        prefixo = f"{passo.id}."
        for interno in blocos[passo.id]:
            novos = []
            for destino in (interno.em_sucesso, interno.em_falha):
                if destino == FIM:
                    novos.append(sucesso)
                elif destino == FALHA:
                    novos.append(falha)
                else:
                    novos.append(prefixo + str(destino))
            saida.append(interno.model_copy(update={"em_sucesso": novos[0], "em_falha": novos[1]}))
    return _validar_alvos(Fluxo(id=fluxo.id, passos=saida))


def renderizar_texto(fluxo: Fluxo) -> str:
    """Texto de instruções do mesmo fluxo que vira grafo."""
    linhas = [f"Fluxo '{fluxo.id}':"]
    for n, p in enumerate(fluxo.passos, 1):
        alvo = {
            "tool": f"executar a capacidade '{p.capacidade or p.tool}'",
            "skill": f"ativar a skill '{p.skill}'",
            "verificacao": f"verificar {p.verifica}",
            "subfluxo": f"executar o subfluxo '{p.subfluxo}'",
            "humano": f"perguntar ao humano: {p.mensagem}",
        }[p.tipo]
        quando = f" (somente se {p.quando})" if p.quando is not None else ""
        sucesso = f"; sucesso: {p.em_sucesso}" if p.em_sucesso else ""
        falha = f"; falha: {p.em_falha}" if p.em_falha else ""
        linhas.append(f"{n}. [{p.id}] {alvo}{quando}{sucesso}{falha}")
    return "\n".join(linhas)
