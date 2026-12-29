# Autonomia entre agentes via MCP do SEIF

O módulo `langchain_seif.seif_autonomia` conecta agentes LangChain ao servidor MCP oficial do `seif` (`seif mcp serve`) para descoberta de peers e coordenação pelo relay, além de operações de equipe (`squad`) sob um charter delegado previamente por um humano.

## Escopo obrigatório

Cada agente recebe um `EscopoAutonomiaSeif` explícito com:

- `workspace`: diretório do tenant/projeto;
- `tenant_id`: identificador do tenant;
- `executor_id`: identidade do executor no relay;
- `charter_id`: charter delegado previamente autorizado;
- `role`: papel do chamador (`SEIF_ROLE`);
- `peers_permitidos` (obrigatório): allowlist explícita de peers visíveis e endereçáveis (fail-closed; `frozenset()` não permite nenhum peer).

Peers fora da política retornam `UNKNOWN` e não podem receber mensagens. Tentativas de usar `executor_id` ou `charter_id` divergentes, `objective_file` fora do workspace ou `note_path` em `.seif/` são recusadas antes de acionar o binário.

## Tools expostas

- **Relay (sempre via `seif mcp serve`):** `relay_peers`, `relay_assignments`, `relay_claim`, `relay_close` (sem `force`), `relay_inbox_send`, `relay_inbox_mine`.
- **Squad (MCP quando o binário expõe `squad_propose`/`squad_create`; caso contrário, verbos oficiais `seif squad ... --json`):** `squad_list`, `squad_charter_show`, `squad_propose`, `squad_create`.
- **Avaliação:** `avaliar_handback`, checagem heurística não autoritativa que retorna `PASS_HEURISTIC`, `FAIL_HEURISTIC` ou `UNKNOWN` (`authoritative: false`).

Nenhuma tool concede, delega, revoga ou amplia autoridade (`gov squad charter grant`, `delegate`, `revoke` ou alteração de policy ficam fora do conjunto).

## Exemplo rápido

```python
from pathlib import Path
from langchain_seif.seif_autonomia import (
    EscopoAutonomiaSeif,
    construir_tools_autonomia_seif,
)

escopo = EscopoAutonomiaSeif(
    workspace=Path("meu-workspace"),
    tenant_id="alpha",
    executor_id="alpha-lead",
    charter_id="alpha-charter",
    role="lead",
    peers_permitidos=frozenset({"alpha-worker"}),
)
tools = construir_tools_autonomia_seif(escopo)
```

O ambiente do subprocesso `seif` é mínimo e nunca repassa `LLM_API_KEY`, `OPERATOR_TOKEN`, `CONSUMER_TOKEN`, `OBSERVER_TOKEN`, `DATABASE_URL` ou `SEIF_ENGINE_TOKEN`.
