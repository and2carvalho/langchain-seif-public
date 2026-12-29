"""Espacial euclidiano (S15a): posição de recursos de contexto e seletor que só reordena.

**E1, posição do recurso.** Um arquivo de contexto declara a posição no front matter

    ---
    espacial: {espaco: contexto, nexusId: n1, location: {x: 1, z: 2}, gravity: 1, magnetism: 0.5}
    ---

ou num ``.espacial.yaml`` da pasta (``{espaco: ..., recursos: {"arquivo.md": {...}}}``); o
front matter vence. ``espaco`` nomeia o espaço (pesos, contexto, topologia e layout visual são
espaços distintos).

**E2, seletor.** A dica de execução nomeia o espaço e traz a posição do ator e do agente:
``inputs["espacial"] = {"espaco": "contexto", "nexusId": "n1", "ator": {"x", "z"}, "agente": {"x", "z"}}``
(``nexusId`` é opcional). Só pontua o recurso do **mesmo espaço** e do **mesmo nexus**: com
``nexusId`` na dica, o do recurso tem de ser igual; sem ele, recurso que declara um nexus fica
de fora. Cada recurso elegível recebe ``score = g/(1 + d_ator) + m/(1 + d_agente)``, com
``d = hypot``, a mesma fórmula do motor de contexto do SEIF. O seletor só **reordena** o que
já foi autorizado e selecionado: os elegíveis trocam de lugar entre si, por score (desempate
pela ordem original); os demais (sem posição, de outro espaço ou de outro nexus) não saem do
lugar; nada entra nem sai. O engine coloca os pontuados antes dos demais. Dica sem espaço,
sem ator ou sem agente é no-op.

Limites do engine: ``|x|`` e ``|z|`` até ``LIMITE_POSICAO`` (100), ``gravity`` e
``magnetism`` de 0 a ``LIMITE_PESO`` (100), ambos com padrão 1. Dica fora dos limites é
ignorada. Uma declaração inválida do espaço e nexus pedidos preserva toda a ordem e gera
evidência com ``aplicado: false`` e ``motivo: posicao_invalida``.

A posição do ator e do agente é de execução: não entra no release nem no aceite, e o espaço
nunca amplia permissão.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ARQUIVO = ".espacial.yaml"
# No release, caminhos ocultos não entram: o construtor grava o mesmo conteúdo sem o ponto.
ARQUIVO_NO_RELEASE = "espacial.yaml"
CHAVE = "espacial"
LIMITE_POSICAO = 100.0
LIMITE_PESO = 100.0
PESO_PADRAO = 1.0


@dataclass(frozen=True)
class PosicaoRecurso:
    espaco: str
    x: float
    z: float
    gravity: float = PESO_PADRAO
    magnetism: float = PESO_PADRAO
    nexus_id: str | None = None

    def como_dict(self) -> dict[str, Any]:
        saida: dict[str, Any] = {"espaco": self.espaco, "location": {"x": self.x, "z": self.z},
                                 "gravity": self.gravity, "magnetism": self.magnetism}
        if self.nexus_id:
            saida["nexusId"] = self.nexus_id
        return saida


def _numero(valor: Any) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, int | float):
        return None
    try:
        return float(valor) if math.isfinite(valor) else None
    except OverflowError:
        return None


def _ponto(valor: Any) -> tuple[float, float] | None:
    if not isinstance(valor, dict):
        return None
    x, z = _numero(valor.get("x")), _numero(valor.get("z"))
    if x is None or z is None or abs(x) > LIMITE_POSICAO or abs(z) > LIMITE_POSICAO:
        return None
    return (x, z)


def _escopo(dados: Any) -> tuple[str, str | None] | None:
    if not isinstance(dados, dict):
        return None
    espaco, nexus = dados.get("espaco"), dados.get("nexusId")
    if not isinstance(espaco, str) or not espaco.strip():
        return None
    if nexus is not None and (not isinstance(nexus, str | int) or isinstance(nexus, bool) or not str(nexus).strip()):
        return None
    return espaco.strip()[:64], str(nexus)[:200] if nexus is not None else None


def ler_posicao(dados: Any) -> PosicaoRecurso | None:
    """``PosicaoRecurso`` de um bloco ``espacial``; ``None`` se faltar ou for inválido."""
    escopo = _escopo(dados)
    if escopo is None:
        return None
    ponto = _ponto(dados.get("location"))
    if ponto is None:
        return None
    pesos = []
    for chave in ("gravity", "magnetism"):
        valor = dados.get(chave, PESO_PADRAO)
        numero = _numero(valor)
        if numero is None or numero < 0 or numero > LIMITE_PESO:
            return None
        pesos.append(numero)
    espaco, nexus = escopo
    return PosicaoRecurso(espaco, ponto[0], ponto[1], pesos[0], pesos[1], nexus)


def metadado_posicao(dados: Any) -> dict[str, Any]:
    """Normaliza a posição e conserva o escopo das declarações inválidas para o seletor."""
    posicao = ler_posicao(dados)
    if posicao is not None:
        return posicao.como_dict()
    escopo = _escopo(dados)
    if escopo is None:
        return {}
    espaco, nexus = escopo
    return {"espaco": espaco, "nexusId": nexus} if nexus is not None else {"espaco": espaco}


def posicoes_da_pasta(pasta: Path) -> dict[str, dict[str, Any]]:
    """Posições declaradas no ``.espacial.yaml`` de uma pasta (nome do arquivo → posição)."""
    arquivo = next((Path(pasta) / n for n in (ARQUIVO, ARQUIVO_NO_RELEASE) if (Path(pasta) / n).is_file()),
                   Path(pasta) / ARQUIVO)
    if not arquivo.is_file() or arquivo.is_symlink():
        return {}
    try:
        dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError):
        return {}
    espaco = dados.get("espaco") if isinstance(dados, dict) else None
    recursos = dados.get("recursos") if isinstance(dados, dict) else None
    saida = {}
    for nome, bloco in recursos.items() if isinstance(recursos, dict) else []:
        declaracao = {"espaco": espaco, **bloco} if isinstance(bloco, dict) else {"espaco": espaco}
        saida[str(nome)] = metadado_posicao(declaracao)
    return saida


def pontuar(posicao: PosicaoRecurso, ator: tuple[float, float], agente: tuple[float, float]) -> float:
    d_ator = math.hypot(posicao.x - ator[0], posicao.z - ator[1])
    d_agente = math.hypot(posicao.x - agente[0], posicao.z - agente[1])
    return posicao.gravity / (1 + d_ator) + posicao.magnetism / (1 + d_agente)


@dataclass(frozen=True)
class DicaEspacial:
    espaco: str
    ator: tuple[float, float]
    agente: tuple[float, float]
    nexus_id: str | None = None

    def elegivel(self, posicao: PosicaoRecurso) -> bool:
        """Mesmo espaço e mesmo nexus (sem nexus na dica, só recurso sem nexus)."""
        return posicao.espaco == self.espaco and posicao.nexus_id == self.nexus_id


def dica_de_execucao(inputs: Any) -> DicaEspacial | None:
    """``DicaEspacial`` de ``inputs["espacial"]``; ``None`` se faltar ou for inválida."""
    bloco = inputs.get(CHAVE) if isinstance(inputs, dict) else None
    if not isinstance(bloco, dict):
        return None
    escopo = _escopo(bloco)
    ator, agente = _ponto(bloco.get("ator")), _ponto(bloco.get("agente"))
    if escopo is None or ator is None or agente is None:
        return None
    espaco, nexus = escopo
    return DicaEspacial(espaco, ator, agente, nexus)


def reordenar(resolucao: Any, dica: Any) -> dict[str, Any] | None:
    """Reordena ``messages`` e ``fontes`` da resolução pelo score; devolve a evidência.

    Só age quando cada fonte tem a sua mensagem (mesmo número, na mesma ordem); a entrada do
    usuário, depois das fontes, não se move.
    """
    pontos = dica if isinstance(dica, DicaEspacial) else dica_de_execucao(dica)
    fontes = list(resolucao.fontes)
    if pontos is None or not fontes:
        return None
    scores = {}
    fora_do_espaco = 0
    for i, fonte in enumerate(fontes):
        declaracao = fonte.get(CHAVE)
        posicao = ler_posicao(declaracao)
        if _escopo(declaracao) != (pontos.espaco, pontos.nexus_id):
            fora_do_espaco += posicao is not None
            continue
        if posicao is None:
            return {"aplicado": False, "motivo": "posicao_invalida"}
        scores[i] = pontuar(posicao, pontos.ator, pontos.agente)
    posicionadas = list(scores)
    if not posicionadas:
        return None
    if len(resolucao.messages) < len(fontes):
        return {"aplicado": False, "motivo": "fontes e mensagens não casam; ordem mantida"}
    ordem = sorted(posicionadas, key=lambda i: (-scores[i], i))
    novas_fontes, novas_mensagens = list(fontes), list(resolucao.messages)
    for destino, origem in zip(posicionadas, ordem, strict=True):
        novas_fontes[destino] = {**fontes[origem], CHAVE: {**fontes[origem][CHAVE], "score": round(scores[origem], 6)}}
        novas_mensagens[destino] = resolucao.messages[origem]
    resolucao.fontes[:] = novas_fontes
    resolucao.messages[:] = novas_mensagens
    evidencia: dict[str, Any] = {"aplicado": True, "formula": "g/(1+d_ator) + m/(1+d_agente)",
                                 "espaco": pontos.espaco, "reordenadas": len(posicionadas),
                                 "fora_do_espaco": fora_do_espaco, "mudou": ordem != posicionadas}
    if pontos.nexus_id is not None:
        evidencia["nexusId"] = pontos.nexus_id
    return evidencia
