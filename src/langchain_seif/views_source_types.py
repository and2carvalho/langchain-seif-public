"""Source types ``seif.view-source-type.v1`` que o langchain-seif publica (fatia G, decisões D6 e D7).

Um source type diz a um player o que o produtor dos dados oferece: parâmetros, o schema da resposta, as formas
dos dados (``outputs``), a validade e as ``operations`` declaradas. Não leva endereço nem credencial: o endereço é do
*binding* local do operador. Um player só usa o source type que o operador instalou no registro confiável; este
módulo **não instala nada**, só define o que o projeto exige e propõe.

Os quatro tipos refletem as superfícies HTTP de leitura:

=====================================  ==========================================
``langchain-seif.project-graph.v2``    ``GET /api/projeto/grafo``
``langchain-seif.project-descriptor.v2``  ``GET /api/projeto/descritor``
``langchain-seif.executions.v1``       ``GET /api/execucoes``
``langchain-seif.approvals.v1``        ``GET /api/aprovacoes``
=====================================  ==========================================

As ``operations`` saem de ``operacoes.operacoes_declaradas()``, a mesma tabela do descritor v2 (efeito, portão e id), sem
reescrever nada: ``effect: approve`` do descritor vira ``write_local`` com ``gate: approver`` (a classe do
``seif.inspect.v2`` não tem ``approve``), e uma leitura não tem ``gate`` (o schema do source type proíbe). Pelas regras
R17 e R24 o player só executa ``read``; as demais ficam visíveis como indisponíveis.

O adaptador é ``http-json``: o daemon do seif-cli faz um ``GET`` no endereço de loopback do binding e envia os ``params``
na query string (booleano como ``true``/``false``). Os nomes e os limites de ``params`` são os da query de cada rota, e um
teste confere. O operador cria o binding, que guarda o endereço e o cabeçalho de credencial (nunca o manifesto nem este tipo)::

    seif view binding add <alias> --type langchain-seif.project-graph.v2 \\
        --loopback-url http://127.0.0.1:8000/api/projeto/grafo \\
        --header-from-file X-Observer-Token=<arquivo 0600 com o token do observador>

Os arquivos publicados em ``docs/view/source-types/`` são gerados daqui (``scripts/export_source_types.py``) e um teste
confere a igualdade. O digest de cada definição é ``H(J(definição))`` (R19).
"""

from __future__ import annotations

from typing import Any

from langchain_seif.operacoes import operacoes_declaradas
from langchain_seif.views import digest_do_valor

ID_GRAFO = "langchain-seif.project-graph.v2"
ID_DESCRITOR = "langchain-seif.project-descriptor.v2"
ID_EXECUCOES = "langchain-seif.executions.v1"
ID_APROVACOES = "langchain-seif.approvals.v1"
IDS = (ID_GRAFO, ID_DESCRITOR, ID_EXECUCOES, ID_APROVACOES)
# O adaptador que o daemon do seif-cli resolve: ``GET`` em um endereço de loopback, com os ``params`` na query string.
ADAPTADOR = "http-json"

_TEXTO = {"type": "string"}
_INTEIRO = {"type": "integer"}
_BOOLEANO = {"type": "boolean"}


def _objeto(propriedades: dict[str, Any], obrigatorias: list[str] | None = None) -> dict[str, Any]:
    saida: dict[str, Any] = {"type": "object", "properties": propriedades}
    if obrigatorias:
        saida["required"] = obrigatorias
    return saida


def _lista(item: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": item}


_UNKNOWN = _objeto({"code": _TEXTO, "detail": _TEXTO}, ["code", "detail"])


def _operacoes_de(ids: tuple[str, ...]) -> list[dict[str, Any]]:
    """As operações do descritor v2 com esses ids, na ordem da tabela, no formato do source type."""
    pedidas = set(ids)
    saida = []
    for operacao in operacoes_declaradas():
        if operacao["id"] not in pedidas:
            continue
        efeito = operacao["effect"]
        item: dict[str, Any] = {
            "id": operacao["id"],
            "label": " ".join(operacao["id"].split(".")).capitalize(),
            "effect": "write_local" if efeito == "approve" else efeito,
        }
        if efeito == "approve":
            item["description"] = "Decide uma escrita pendente (effect approve no descritor)"
        if efeito != "read":
            item["gate"] = operacao["gate"]
        saida.append(item)
    if len(saida) != len(pedidas):
        raise LookupError(f"operações fora da tabela do descritor: {sorted(pedidas - {o['id'] for o in saida})}")
    return saida


def _base(identificador: str, versao: str, titulo: str, descricao: str, parametros: dict[str, Any], resposta: dict[str, Any],
          saidas: dict[str, Any], validade: int, operacoes: tuple[str, ...]) -> dict[str, Any]:
    return {
        "schema": "seif.view-source-type.v1",
        "id": identificador,
        "version": versao,
        "title": titulo,
        "description": descricao,
        "producer": {"name": "langchain-seif", "adapter": ADAPTADOR},
        "params": {"type": "object", "additionalProperties": False, "properties": parametros},
        "response": {"format": identificador, "schema": resposta},
        "outputs": saidas,
        "freshness": {"observed_at": {"from": "resolver"}, "max_age_seconds": validade},
        "operations": _operacoes_de(operacoes),
    }


def _grafo() -> dict[str, Any]:
    no = _objeto({
        "id": _TEXTO, "kind": _TEXTO, "tipo": _TEXTO, "rotulo": _TEXTO, "db_id": _INTEIRO, "consumer": _TEXTO,
        "modo": _TEXTO, "status": _TEXTO, "executor": _TEXTO, "efeito": _TEXTO, "liberacao": _TEXTO,
        "contrato_digest": _TEXTO, "tipo_fonte": _TEXTO, "estado": _TEXTO,
    }, ["id", "kind", "tipo", "rotulo"])
    aresta = _objeto({"de": _TEXTO, "para": _TEXTO, "relacao": _TEXTO, "origin": _TEXTO, "obrigatorio": _BOOLEANO},
                     ["de", "para", "relacao", "origin"])
    resposta = _objeto({
        "formato": {"const": ID_GRAFO}, "nodes": _lista(no), "edges": _lista(aresta), "unknowns": _lista(_UNKNOWN),
        "maxNodes": _INTEIRO, "truncated": _BOOLEANO,
    }, ["formato", "nodes", "edges", "unknowns", "maxNodes", "truncated"])
    saidas = {
        "graph": {
            "shape": "graph", "title": "Grafo de recursos",
            "fields": {"nodes": "nodes", "edges": "edges", "id": "id", "kind": "kind", "label": "rotulo",
                       "edge_from": "de", "edge_to": "para", "edge_relation": "relacao"},
            "epistemic": {"default": "KNOWN"},
        },
        "nodes": {"shape": "table", "title": "Recursos", "path": "nodes",
                  "fields": {"id": "id", "kind": "kind", "label": "rotulo"}, "epistemic": {"default": "KNOWN"}},
        "unknowns": {"shape": "table", "title": "Desconhecidos", "path": "unknowns",
                     "fields": {"id": "code", "label": "detail"}, "epistemic": {"default": "UNKNOWN"}},
    }
    return _base(
        ID_GRAFO, "2.1.0", "Grafo de recursos de um projeto langchain-seif",
        "Grafo neutro dos recursos do projeto, com ids estáveis lcs e a origem de cada aresta. Só leitura.",
        {"equipe_id": {"type": "integer", "minimum": 1}, "max_nos": {"type": "integer", "minimum": 1, "maximum": 100000}},
        resposta, saidas, 600, ("projeto.grafo.ler",))


def _descritor() -> dict[str, Any]:
    objetivo = _objeto({"id": _TEXTO, "db_id": _INTEIRO, "nome": _TEXTO}, ["id", "nome"])
    consumer = _objeto({"id": _TEXTO, "db_id": _INTEIRO, "agente": _TEXTO, "consumer_id": {"type": ["string", "null"]},
                        "objetivos": _lista(objetivo)}, ["id", "agente"])
    estado = _objeto({"status": _TEXTO, "agentes": _lista(_objeto({"agente": _TEXTO, "status": _TEXTO}))}, ["status"])
    equipe = _objeto({"id": _TEXTO, "db_id": _INTEIRO, "nome": _TEXTO, "consumers": _lista(consumer),
                      "preflight": estado}, ["id", "nome"])
    operacao = _objeto({"id": _TEXTO, "effect": _TEXTO, "gate": _TEXTO, "roles": _lista(_TEXTO),
                        "availability": _TEXTO, "reason_code": _TEXTO, "surface": _TEXTO},
                       ["id", "effect", "gate", "availability", "surface"])
    release = _objeto({"id": _TEXTO, "pasta": _TEXTO, "integridade_interna": _BOOLEANO, "digest_declarado": _TEXTO,
                       "policy_digest": _TEXTO, "motivo": _TEXTO}, ["pasta", "integridade_interna"])
    pendente = _objeto({"tipo": _TEXTO, "ref": _TEXTO, "motivo": _TEXTO}, ["tipo", "ref", "motivo"])
    view = _objeto({"arquivo": _TEXTO, "id": {"type": ["string", "null"]}, "versao": _INTEIRO, "titulo": _TEXTO,
                    "valida": _BOOLEANO, "codigos": _lista(_TEXTO), "digest": _TEXTO, "aceite_local": _BOOLEANO,
                    "manifesto": {"type": "object"}}, ["arquivo", "id", "valida", "codigos", "aceite_local"])
    resposta = _objeto({
        "formato": {"const": ID_DESCRITOR},
        "projeto": _objeto({"id": _TEXTO, "ref": _TEXTO, "nome": {"type": ["string", "null"]},
                            "formato_versao": {"type": ["integer", "null"]}, "seif_habilitado": _BOOLEANO}, ["id"]),
        "tipo": _TEXTO,
        "membros": _lista(_objeto({"id": _TEXTO, "caminho": _TEXTO, "digest_esperado": _TEXTO, "papel": _TEXTO})),
        "destinos": _lista(_objeto({"id": _TEXTO, "tipo": _TEXTO, "modo": _TEXTO, "consumers": _lista(_TEXTO)})),
        "equipes": _lista(equipe),
        "aceites": _objeto({"pendentes": _lista(_TEXTO)}, ["pendentes"]),
        "tools": _objeto({"total": _INTEIRO, "liberado": _INTEIRO, "quarentena": _INTEIRO, "bloqueado": _INTEIRO,
                          "obsoletas": _INTEIRO, "nao_classificadas": _INTEIRO}),
        "releases": _lista(release), "pendente": _lista(pendente), "unknowns": _lista(_UNKNOWN),
        "operations": _lista(operacao), "views": _lista(view),
    }, ["formato", "projeto", "tipo", "equipes", "aceites", "tools", "releases", "pendente", "unknowns", "operations"])
    saidas = {
        "project": {"shape": "record", "title": "Projeto", "path": "projeto", "epistemic": {"default": "KNOWN"}},
        "teams": {"shape": "table", "title": "Equipes", "path": "equipes", "fields": {"id": "id", "label": "nome"},
                  "epistemic": {"default": "KNOWN"}},
        "tools": {"shape": "record", "title": "Tools por liberação", "path": "tools",
                  "epistemic": {"default": "KNOWN"}},
        "releases": {"shape": "table", "title": "Releases locais", "path": "releases",
                     "fields": {"id": "id", "label": "pasta"}, "epistemic": {"default": "KNOWN"}},
        "pending": {"shape": "table", "title": "Pendências", "path": "pendente",
                    "fields": {"id": "ref", "label": "motivo", "kind": "tipo"}, "epistemic": {"default": "KNOWN"}},
        "views": {"shape": "table", "title": "Views do projeto", "path": "views",
                  "fields": {"id": "id", "label": "titulo"}, "epistemic": {"default": "KNOWN"}},
        "operations": {"shape": "operations", "title": "Operações declaradas", "path": "operations",
                       "fields": {"id": "id", "label": "id", "kind": "effect", "status": "availability"},
                       "epistemic": {"default": "KNOWN"}},
        "unknowns": {"shape": "table", "title": "Desconhecidos", "path": "unknowns",
                     "fields": {"id": "code", "label": "detail"}, "epistemic": {"default": "UNKNOWN"}},
    }
    todas = tuple(o["id"] for o in operacoes_declaradas())
    return _base(
        ID_DESCRITOR, "2.1.0", "Descritor de um projeto langchain-seif",
        "Descritor neutro: equipes, agentes, objetivos, pendências, releases, views e as operações que o projeto declara. "
        "Só leitura.",
        {"preflight": _BOOLEANO}, resposta, saidas, 600, todas)


def _execucoes() -> dict[str, Any]:
    item = _objeto({"execucao_id": _TEXTO, "registrado_em": _TEXTO, "release_digest": {"type": ["string", "null"]},
                    "snapshot_digest": {"type": ["string", "null"]}, "policy_digest": {"type": ["string", "null"]},
                    "observado_por": _TEXTO, "chamadas": _INTEIRO, "digest": _TEXTO, "integro": _BOOLEANO},
                   ["execucao_id", "registrado_em"])
    resposta = _objeto({"itens": _lista(item), "total": _INTEIRO, "limit": _INTEIRO, "offset": _INTEIRO,
                        "unknowns": _lista(_UNKNOWN)}, ["itens", "total", "limit", "offset", "unknowns"])
    saidas = {
        "list": {"shape": "table", "title": "Execuções", "path": "itens",
                 "fields": {"id": "execucao_id", "label": "observado_por", "time": "registrado_em"},
                 "epistemic": {"default": "OBSERVED"}},
        "timeline": {"shape": "events", "title": "Linha do tempo", "path": "itens",
                     "fields": {"id": "execucao_id", "label": "observado_por", "time": "registrado_em"},
                     "epistemic": {"default": "OBSERVED"}},
        "unknowns": {"shape": "table", "title": "Desconhecidos", "path": "unknowns",
                     "fields": {"id": "code", "label": "detail"}, "epistemic": {"default": "UNKNOWN"}},
    }
    return _base(
        ID_EXECUCOES, "1.1.0", "Registros de execução de um projeto langchain-seif",
        "Resumo dos registros de execução (só referências, nunca conteúdo). Só leitura.",
        {"limit": {"type": "integer", "minimum": 1, "maximum": 200}, "offset": {"type": "integer", "minimum": 0}},
        resposta, saidas, 300, ("execucao.listar", "execucao.ler", "execucao.verificar"))


def _aprovacoes() -> dict[str, Any]:
    item = _objeto({
        "id": _INTEIRO, "chat_id": _INTEIRO, "thread_id": _TEXTO, "call_id": _TEXTO, "tool": _TEXTO,
        "payload_digest": _TEXTO, "truncado": _BOOLEANO, "estado": _TEXTO, "criada_em": _TEXTO, "expira_em": _TEXTO,
        "decidida_em": {"type": ["string", "null"]}, "aprovador_id": {"type": ["string", "null"]},
        "motivo": {"type": ["string", "null"]}, "consumida_em": {"type": ["string", "null"]},
    }, ["id", "tool", "estado"])
    saidas = {
        "queue": {"shape": "queue", "title": "Fila de aprovações",
                  "fields": {"id": "id", "label": "tool", "status": "estado", "time": "criada_em"},
                  "epistemic": {"default": "OBSERVED"}},
    }
    return _base(
        ID_APROVACOES, "1.1.0", "Aprovações de escrita de um projeto langchain-seif",
        "Fila de aprovações humanas de escritas pendentes. A leitura vale para consumidor, observador e aprovador. "
        "Decidir é do aprovador.",
        {"chat_id": {"type": "integer", "minimum": 1}, "estado": {"type": "string", "maxLength": 32}},
        _lista(item), saidas, 60, ("aprovacao.listar", "aprovacao.ler", "aprovacao.decidir"))


def definicoes() -> dict[str, dict[str, Any]]:
    """``id -> definição`` dos source types do langchain-seif, na ordem de ``IDS``."""
    construtores = {ID_GRAFO: _grafo, ID_DESCRITOR: _descritor, ID_EXECUCOES: _execucoes, ID_APROVACOES: _aprovacoes}
    return {identificador: construtores[identificador]() for identificador in IDS}


def requisito(definicao: dict[str, Any]) -> dict[str, str]:
    """``{id, version, digest}`` de uma definição: como um pacote a exige."""
    return {"id": definicao["id"], "version": definicao["version"], "digest": digest_do_valor(definicao)}
