"""``unknowns`` com código do descritor e do grafo v2 (F1): ``{code, detail}``.

``code`` é estável e fechado (o vocabulário abaixo é o contrato; um código novo é mudança de
formato); ``detail`` é o texto em português para pessoas e pode mudar. No formato v1 a lista
continuava sendo só os textos, que aqui saem de ``detail``.
"""

from __future__ import annotations

from typing import Any

# código -> o que ele diz (documentado em docs/publico/descritor-de-projeto.md e nos JSON Schemas)
VOCABULARIO: dict[str, str] = {
    "BANCO_AUSENTE": "o banco local (.langchain-seif/projeto.sqlite) não existe: checkout novo, nada foi criado",
    "BANCO_ILEGIVEL": "o banco local existe, mas não pôde ser lido (esquema antigo ou arquivo inválido)",
    "PREFLIGHT_NAO_EXECUTADO": "o preflight das equipes não rodou (--sem-preflight)",
    "MEMBROS_INDISPONIVEIS": "membros.yaml ausente do aceite, inválido ou pendente de aceite local",
    "DESTINOS_INVALIDOS": "execucao.destinos do projeto.yaml é inválido",
    "RELEASES_ALEM_DO_LIMITE": "há releases além do limite listado",
    "CONTEXTO_AUSENTE": "o contexto de um objetivo não está em context/ (outro adaptador ou ausente)",
    "FLUXO_AUSENTE": "um perfil cita um fluxo sem o arquivo fluxos/<id>.yaml",
    "EXECUCAO_ILEGIVEL": "um arquivo em .langchain-seif/execucoes/ não é um registro legível e ficou fora da lista",
    "VIEWS_ALEM_DO_LIMITE": "há views em views/ além do limite listado no descritor",
    "ID_DUPLICADO": "dois recursos diferentes geraram o mesmo id lcs:; só o primeiro entrou no grafo",
}


DETALHE_BANCO_AUSENTE = (
    "o banco local (.langchain-seif/projeto.sqlite) não existe; equipes, agentes, tools e aceites só "
    "aparecem depois que o projeto é aberto"
)
DETALHE_BANCO_ILEGIVEL = "o banco local não pôde ser lido (esquema antigo ou arquivo inválido)"


class Desconhecidos:
    """Acumula ``(code, detail)`` sem repetição; ``v2()`` e ``v1()`` dão as duas formas."""

    def __init__(self) -> None:
        self._itens: dict[tuple[str, str], None] = {}

    def add(self, code: str, detail: str) -> None:
        if code not in VOCABULARIO:
            raise ValueError(f"código de unknown fora do vocabulário: {code}")
        self._itens[(code, detail)] = None

    def tem(self, code: str) -> bool:
        return any(c == code for c, _ in self._itens)

    def v2(self) -> list[dict[str, Any]]:
        return [{"code": code, "detail": detail} for code, detail in sorted(self._itens)]

    def v1(self) -> list[str]:
        return sorted({detail for _, detail in self._itens})
