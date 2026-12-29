"""Testes de contexto (S6c): regressão de **seleção**, agnóstica do formato.

Nossos resolvedores escolhem por consumer e objetivo (prioridade e corte por orçamento), não
por relevância à pergunta. Um teste pega o caso em que uma edição faz uma seção importante
sair (ou entrar onde não devia). Arquivos em ``context/tests/*.yaml`` do projeto:

    consumer: guia
    objetivo: orientar
    entrada: o que o produto faz?       # opcional
    deve_incluir:                       # caminho, ou caminho#titulo
      - policies/conduta/regras.md#conduta
    nao_deve_incluir:
      - knowledge/produto/interno.md
    unknowns_esperados: [retrieve]      # opcional: trechos que devem aparecer nos unknowns
    espacial:                           # opcional: dica de execução do seletor euclidiano
      espaco: contexto                  # obrigatório na dica; nexusId opcional
      ator: {x: 0, z: 0}
      agente: {x: 5, z: 5}
    ordem_esperada: [perto.md, longe.md]  # opcional: ordem relativa das fontes
    obrigatorio: true                   # padrão false

O caminho casa por sufixo de caminho (``a.md`` casa ``context/c/o/a.md``); o título é
normalizado (minúsculas, sem acento, espaços e pontuação em hífen). O arquivo de teste é
verificação, não autoridade: não precisa de aceite, mas entra no digest do projeto.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from langchain_seif.contexto import (
    ConsumerDesconhecido,
    ContextoBloqueado,
    ObjetivoDesconhecido,
    Resolucao,
    normalizar_titulo,
)

PASTA = "context/tests"


class TesteContexto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consumer: str = Field(min_length=1, max_length=100)
    objetivo: str = Field(min_length=1, max_length=100)
    entrada: str = ""
    deve_incluir: list[str] = Field(default_factory=list)
    nao_deve_incluir: list[str] = Field(default_factory=list)
    unknowns_esperados: list[str] = Field(default_factory=list)
    espacial: dict[str, Any] | None = None
    ordem_esperada: list[str] = Field(default_factory=list)
    obrigatorio: bool = False


@dataclass
class ResultadoTeste:
    arquivo: str
    teste: TesteContexto | None
    ok: bool
    falhas: list[str] = field(default_factory=list)

    @property
    def obrigatorio(self) -> bool:
        return bool(self.teste and self.teste.obrigatorio)

    def como_dict(self) -> dict[str, Any]:
        return {"arquivo": self.arquivo, "ok": self.ok, "obrigatorio": self.obrigatorio,
                "consumer": self.teste.consumer if self.teste else None,
                "objetivo": self.teste.objetivo if self.teste else None, "falhas": self.falhas}


class TestesInvalidos(ValueError):
    pass


def carregar_testes(raiz: Path) -> list[tuple[str, TesteContexto | None, str | None]]:
    """``(arquivo, teste ou None, erro)`` de cada ``context/tests/*.yaml``."""
    pasta = Path(raiz) / PASTA
    saida: list[tuple[str, TesteContexto | None, str | None]] = []
    if not pasta.is_dir():
        return saida
    for arquivo in sorted(list(pasta.glob("*.yaml")) + list(pasta.glob("*.yml"))):
        relativo = f"{PASTA}/{arquivo.name}"
        if arquivo.is_symlink():
            saida.append((relativo, None, "symlink não é aceito"))
            continue
        try:
            dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
            saida.append((relativo, TesteContexto.model_validate(dados), None))
        except (yaml.YAMLError, ValidationError, UnicodeDecodeError) as exc:
            saida.append((relativo, None, f"teste inválido: {str(exc).splitlines()[0][:200]}"))
    return saida


def _casa_caminho(caminho: str, alvo: str) -> bool:
    return caminho == alvo or caminho.endswith("/" + alvo)


def _presente(fontes: list[dict[str, Any]], referencia: str) -> bool:
    caminho, _, titulo = referencia.partition("#")
    for fonte in fontes:
        if _casa_caminho(str(fonte.get("caminho", "")), caminho.strip()):
            if not titulo:
                return True
            if normalizar_titulo(titulo) in (fonte.get("secoes") or []):
                return True
    return False


def avaliar(teste: TesteContexto, resolucao: Resolucao) -> list[str]:
    falhas = [f"faltou: {r}" for r in teste.deve_incluir if not _presente(resolucao.fontes, r)]
    falhas += [f"não devia incluir: {r}" for r in teste.nao_deve_incluir if _presente(resolucao.fontes, r)]
    for trecho in teste.unknowns_esperados:
        if not any(trecho.lower() in u.lower() for u in resolucao.unknowns):
            falhas.append(f"unknown esperado ausente: {trecho}")
    posicoes = []
    for referencia in teste.ordem_esperada:
        indice = next((i for i, f in enumerate(resolucao.fontes)
                       if _casa_caminho(str(f.get("caminho", "")), referencia.partition("#")[0].strip())), None)
        if indice is None:
            falhas.append(f"ordem: faltou {referencia}")
        posicoes.append(indice)
    if None not in posicoes and posicoes != sorted(posicoes):
        falhas.append(f"ordem diferente da esperada: {teste.ordem_esperada}")
    return falhas


def rodar_testes(
    raiz: Path,
    resolver_para: Callable[[str], Any],
    *,
    consumers: set[str] | None = None,
) -> list[ResultadoTeste]:
    """Roda os testes (só dos ``consumers`` dados, se informados) com o resolvedor de cada um."""
    resultados = []
    for arquivo, teste, erro in carregar_testes(raiz):
        if teste is None:
            resultados.append(ResultadoTeste(arquivo, None, False, [erro or "teste inválido"]))
            continue
        if consumers is not None and teste.consumer not in consumers:
            continue
        try:
            resolver = resolver_para(teste.consumer)
            if resolver is None:
                raise ConsumerDesconhecido(teste.consumer)
            resolucao = resolver.resolver_contexto(teste.consumer, teste.objetivo, teste.entrada)
            if teste.espacial is not None:
                from langchain_seif.espacial import reordenar

                reordenar(resolucao, {"espacial": teste.espacial})
        except (ConsumerDesconhecido, ObjetivoDesconhecido, ContextoBloqueado) as exc:
            resultados.append(ResultadoTeste(arquivo, teste, False, [f"não resolveu: {type(exc).__name__}: {exc}"]))
            continue
        falhas = avaliar(teste, resolucao)
        resultados.append(ResultadoTeste(arquivo, teste, not falhas, falhas))
    return resultados


def resolvedor_do_projeto(raiz: Path, sessao: Any) -> Callable[[str], Any]:
    """Para cada consumer, o resolvedor da equipe do agente que o declara (``pasta`` se nenhum)."""
    from langchain_seif.contexto import PastaResolver, criar_resolver_contexto
    from langchain_seif.models import AgenteClasse
    from langchain_seif.policy import Adaptadores

    cache: dict[str, Any] = {}

    def resolver_para(consumer: str) -> Any:
        if consumer not in cache:
            agente = sessao.query(AgenteClasse).filter(AgenteClasse.consumer_id == consumer).first()
            if agente is None:
                cache[consumer] = PastaResolver(raiz)
            else:
                from langchain_seif.projects import adaptadores_da_equipe

                adaptador = Adaptadores.model_validate(
                    adaptadores_da_equipe(raiz, agente.equipe.adaptadores)
                ).contexto
                cache[consumer] = criar_resolver_contexto(
                    adaptador, raiz, ctx_caminho=agente.equipe.ctx_caminho
                )
        return cache[consumer]

    return resolver_para


def testar_context_projects(raiz: Path, equipes: list[Any] | None = None) -> list[dict[str, Any]]:
    """Executa os testes dos Context Projects declarados no manifesto e nas equipes.

    A declaração do projeto é suficiente para rodar seus testes, mesmo quando a base ainda
    não tem agentes. As equipes podem acrescentar Context Projects próprios; caminhos são
    usados apenas como chaves internas de deduplicação e nunca aparecem na saída.
    """
    from langchain_seif.contexto import AdaptadorIndisponivel, criar_resolver_contexto
    from langchain_seif.policy import Adaptadores
    from langchain_seif.projects import adaptadores_da_equipe, contexto_seif_ctx_configurado

    resolvers: dict[str, Any] = {}
    erros: set[str] = set()
    configurado = None
    try:
        configurado = contexto_seif_ctx_configurado(raiz)
    except FileNotFoundError:
        pass
    except (OSError, TypeError, ValueError) as exc:
        erros.add(type(exc).__name__)

    entradas: list[tuple[str, str | None]] = []
    if configurado is not None:
        entradas.append(("seif-ctx", str(configurado)))
    for equipe in equipes or []:
        raw = getattr(equipe, "adaptadores", {}) or {}
        raw_map = raw if isinstance(raw, dict) else {}
        try:
            porta = Adaptadores.model_validate(adaptadores_da_equipe(raiz, raw)).contexto
        except (TypeError, ValueError) as exc:
            if raw_map.get("contexto") == "seif-ctx" or configurado is not None:
                erros.add(type(exc).__name__)
            continue
        if porta == "seif-ctx":
            caminho = getattr(equipe, "ctx_caminho", None) or (str(configurado) if configurado else None)
            entradas.append((porta, caminho))

    for porta, caminho in entradas:
        chave = caminho or "<projeto>"
        try:
            resolver = criar_resolver_contexto(porta, raiz, ctx_caminho=caminho)
            testar = getattr(resolver, "testar", None)
            if testar is not None:
                resolvers.setdefault(str(getattr(resolver, "projeto", chave)), resolver)
        except (AdaptadorIndisponivel, ValueError) as exc:
            codigo = getattr(exc, "codigo", None)
            erros.add(str(codigo or type(exc).__name__)[:100])

    saida: list[dict[str, Any]] = []
    for resolver in resolvers.values():
        try:
            bruto = resolver.testar()
            campos = ("total", "passed", "failed", "unknown", "requiredFailed")
            if not isinstance(bruto, dict) or any(chave not in bruto for chave in campos):
                saida.append({"adaptador": "seif-ctx", "erro": "RESULTADO_DE_TESTE_INVALIDO"})
                continue
            fonte = {chave: int(bruto.get(chave) or 0)
                     for chave in campos}
            fonte["adaptador"] = "seif-ctx"
            saida.append(fonte)
        except (OSError, RuntimeError, TypeError, ValueError, AttributeError) as exc:
            codigo = getattr(exc, "codigo", None)
            saida.append({"adaptador": "seif-ctx", "erro": str(codigo or type(exc).__name__)[:100]})
    saida.extend({"adaptador": "seif-ctx", "erro": erro} for erro in sorted(erros))
    return saida
