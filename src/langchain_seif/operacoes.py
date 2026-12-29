"""``operations[]`` declaradas no descritor v2 (F1, decisão D6).

Cada operação que o framework já oferece é declarada pela **fonte** (este projeto), nunca por quem a
consome: um manifesto de view só referencia ``{source, id}``. Campos:

- ``id``: estável (``<dominio>.<acao>``); muda só por decisão de formato.
- ``effect``: ``read`` (não grava nada), ``write_local`` (grava no projeto: banco, arquivos),
  ``write_remote`` (grava fora da máquina) ou ``approve`` (decide uma escrita pendente).
- ``gate``: a autoridade mínima. ``none`` (nenhuma), ``operator`` (token de operador; para
  ``read`` HTTP vale também o de observador) ou ``approver`` (token de aprovador). O gate descreve o
  bind padrão (loopback); com ``servir --host`` fora dele, toda rota fora das de consumo exige operador.
- ``roles``: os papéis cujo token a superfície aceita de fato (``operator``, ``observer``, ``approver``, ``consumer``).
- ``availability``: ``available`` ou ``unavailable`` (este vem com ``reason_code``). Hoje toda operação
  declarada existe e está ``available``; ``unavailable`` fica reservado para o que a fonte
  declarar sem implementar.
- ``surface``: a rota HTTP (``POST /api/aprovacoes/{id}/decidir``) ou o verbo da CLI
  (``langchain-seif projeto diff``).

Cobertura: leituras do projeto, views, execuções, aprovações, o catálogo (as 17 escritas REST e a classificação),
fontes, toolkits, perfis, ligações, fluxos, pacote de equipe e os verbos de CLI de projeto e release.
Os chats (papel consumidor) ficam fora desta versão. O teste de contrato confere cada rota HTTP daqui
contra o OpenAPI da API.
"""

from __future__ import annotations

from typing import Any

OP = "operator"
OBS = "observer"
APR = "approver"
CON = "consumer"

# (id, effect, gate, roles, surface)
_TABELA: tuple[tuple[str, str, str, tuple[str, ...], str], ...] = (
    # --- leituras do projeto (operador ou observador)
    ("projeto.descritor.ler", "read", "operator", (OP, OBS), "GET /api/projeto/descritor"),
    ("projeto.grafo.ler", "read", "operator", (OP, OBS), "GET /api/projeto/grafo"),
    ("execucao.listar", "read", "operator", (OP, OBS), "GET /api/execucoes"),
    ("execucao.ler", "read", "operator", (OP, OBS), "GET /api/execucoes/{execucao_id}"),
    # --- views do projeto (seif.view.v1): a leitura é do descritor
    ("view.salvar", "write_local", "operator", (OP,), "PUT /api/projeto/views/{view_id}"),
    ("view.pacote.ler", "read", "operator", (OP, OBS), "GET /api/projeto/views/pacote"),
    ("view.pacote.exportar", "write_local", "operator", (OP,), "langchain-seif projeto views exportar"),
    # --- aprovações (S22)
    ("aprovacao.listar", "read", "approver", (CON, OBS, APR), "GET /api/aprovacoes"),
    ("aprovacao.ler", "read", "approver", (CON, OBS, APR), "GET /api/aprovacoes/{aprovacao_id}"),
    ("aprovacao.decidir", "approve", "approver", (APR,), "POST /api/aprovacoes/{aprovacao_id}/decidir"),
    # --- catálogo: as 17 escritas REST (F1: operador em qualquer bind)
    ("categoria.criar", "write_local", "operator", (OP,), "POST /api/categorias"),
    ("subgrupo.criar", "write_local", "operator", (OP,), "POST /api/subgrupos"),
    ("comando.criar", "write_local", "operator", (OP,), "POST /api/comandos"),
    ("comando.atualizar", "write_local", "operator", (OP,), "PUT /api/comandos/{comando_id}"),
    ("relacao.criar", "write_local", "operator", (OP,), "POST /api/relacoes"),
    ("equipe.criar", "write_local", "operator", (OP,), "POST /api/equipes"),
    ("equipe.atualizar", "write_local", "operator", (OP,), "PUT /api/equipes/{equipe_id}"),
    ("equipe.comando.associar", "write_local", "operator", (OP,), "PUT /api/equipes/{equipe_id}/comandos/{comando_id}"),
    ("equipe.comando.desassociar", "write_local", "operator", (OP,),
     "DELETE /api/equipes/{equipe_id}/comandos/{comando_id}"),
    ("grupo.criar", "write_local", "operator", (OP,), "POST /api/grupos"),
    ("agente.criar", "write_local", "operator", (OP,), "POST /api/agentes"),
    ("objetivo.criar", "write_local", "operator", (OP,), "POST /api/agentes/{agente_id}/objetivos"),
    ("objetivo.comando.associar", "write_local", "operator", (OP,), "POST /api/objetivos/{objetivo_id}/comandos"),
    ("capacidade.criar", "write_local", "operator", (OP,), "POST /api/capacidades"),
    ("agente.capacidade.associar", "write_local", "operator", (OP,), "POST /api/agentes/{agente_id}/capacidades"),
    ("invariante.criar", "write_local", "operator", (OP,), "POST /api/invariantes"),
    ("equipe.invariante.associar", "write_local", "operator", (OP,), "POST /api/equipes/{equipe_id}/invariantes"),
    # --- operação do catálogo (já exigiam operador)
    ("comando.classificar", "write_local", "operator", (OP,), "PATCH /api/comandos/{comando_id}"),
    ("fonte.criar", "write_local", "operator", (OP,), "POST /api/fontes"),
    ("fonte.atualizar", "write_local", "operator", (OP,), "PATCH /api/fontes/{fonte_id}"),
    ("fonte.importar", "write_local", "operator", (OP,), "POST /api/fontes/{fonte_id}/importar"),
    ("toolkit.criar", "write_local", "operator", (OP,), "POST /api/toolkits"),
    ("toolkit.atualizar", "write_local", "operator", (OP,), "PUT /api/toolkits/{toolkit_id}"),
    ("toolkit.excluir", "write_local", "operator", (OP,), "DELETE /api/toolkits/{toolkit_id}"),
    ("equipe.toolkit.associar", "write_local", "operator", (OP,), "POST /api/equipes/{equipe_id}/toolkits"),
    ("equipe.toolkit.substituir", "write_local", "operator", (OP,), "PUT /api/equipes/{equipe_id}/toolkits"),
    ("perfil.criar", "write_local", "operator", (OP,), "POST /api/perfis"),
    ("perfil.atualizar", "write_local", "operator", (OP,), "PUT /api/perfis/{perfil_id}"),
    ("perfil.excluir", "write_local", "operator", (OP,), "DELETE /api/perfis/{perfil_id}"),
    ("objetivo.perfil.definir", "write_local", "operator", (OP,), "PUT /api/objetivos/{objetivo_id}/perfil"),
    ("ligacao.definir", "write_local", "operator", (OP,), "PUT /api/ligacoes/{capacidade}"),
    ("ligacao.remover", "write_local", "operator", (OP,), "DELETE /api/ligacoes/{capacidade}"),
    ("fluxo.salvar", "write_local", "operator", (OP,), "PUT /api/fluxos/{fluxo_id}"),
    ("fluxo.remover", "write_local", "operator", (OP,), "DELETE /api/fluxos/{fluxo_id}"),
    ("equipe.pacote.exportar", "read", "operator", (OP,), "GET /api/equipes/{equipe_id}/pacote"),
    ("equipe.pacote.importar", "write_local", "operator", (OP,), "POST /api/equipes/pacote"),
    ("equipe.vocabulario.atualizar", "write_local", "operator", (OP,), "PUT /api/equipes/{equipe_id}/vocabulario"),
    # --- verbos da CLI (o operador local)
    ("projeto.diff", "read", "operator", (OP,), "langchain-seif projeto diff"),
    ("projeto.reconstruir", "write_local", "operator", (OP,), "langchain-seif projeto reconstruir"),
    ("projeto.aceitar", "write_local", "operator", (OP,), "langchain-seif projeto aceitar"),
    ("projeto.liberar", "write_local", "operator", (OP,), "langchain-seif projeto liberar"),
    ("projeto.aprovador.adicionar", "write_local", "operator", (OP,), "langchain-seif projeto aprovador adicionar"),
    ("projeto.token.gerar", "write_local", "operator", (OP,), "langchain-seif projeto token gerar"),
    ("release.construir", "write_local", "operator", (OP,), "langchain-seif release construir"),
    ("release.verificar", "read", "none", (), "langchain-seif release verificar"),
    ("release.ancora", "read", "none", (), "langchain-seif release ancora"),
    ("execucao.verificar", "read", "none", (), "langchain-seif execucao verificar"),
)


def operacoes_declaradas() -> list[dict[str, Any]]:
    """As operações declaradas, na ordem da tabela (estável)."""
    return [{"id": id_, "effect": efeito, "gate": gate, "roles": list(papeis), "availability": "available",
             "surface": superficie}
            for id_, efeito, gate, papeis, superficie in _TABELA]


def rotas_http_declaradas() -> list[tuple[str, str]]:
    """``(método, caminho)`` das operações com superfície HTTP, para o teste de contrato com o OpenAPI."""
    saida = []
    for *_, superficie in _TABELA:
        metodo, _, caminho = superficie.partition(" ")
        if caminho.startswith("/api/"):
            saida.append((metodo, caminho))
    return saida
