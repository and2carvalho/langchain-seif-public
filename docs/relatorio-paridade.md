# Relatório de paridade do catálogo MCP

Gerado por `scripts/check_parity.py` (S10); não editar à mão.

- Gerado em: 2026-12-04 06:04 UTC
- Lista real: servidores reais (`seif mcp serve`, `seif ctx mcp`) em /tmp isolado
- Tools no catálogo (HTML): 56
- Tools nos servidores: 64 (seif: 56, seif-context: 8)

## Novas (no servidor, fora do catálogo) (8)

- `context_compass` (seif-context)
- `context_doctor` (seif-context)
- `context_find` (seif-context)
- `context_learn` (seif-context)
- `context_report_gap` (seif-context)
- `context_resolve` (seif-context)
- `context_test` (seif-context)
- `context_why` (seif-context)

## Removidas (no catálogo, fora do servidor) (0)

Nenhuma.

## mcp_only (sem verbo CLI; seif-cli#538) (9)

- `context_report_gap`
- `get_hygiene_status`
- `get_members_status`
- `get_workspace_summary`
- `log_append`
- `node_perspective`
- `ollama_chat`
- `session_orient`
- `submit_local_snapshot`

## Sem verbo mapeado em `cli_verbos.yaml` (seif-cli#539) (0)

Nenhuma.

## Deriva de descrição contra a última sonda (0)

Nenhuma.
