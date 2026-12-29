# Product Layout — `langchain-seif`

Este repositório contém o pacote Python `langchain-seif` (adaptadores LangChain/LangGraph para SEIF). Oficina dos nossos agentes, handbacks, notas de trabalho e ponteiros de workspace local pertencem ao workspace de oficina externo.

## Organização atual da raiz

- **Pacote do produto:** `src/langchain_seif/`, `static/`, `pyproject.toml`, `uv.lock`.
- **Testes:** `tests/` (fixtures sintéticas, sem dados de host ou workspace nosso).
- **Documentação e metadados:** `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `LICENSE`, `PRODUCT_LAYOUT.md`, `docs/`, `ROADMAP.md`, `scripts/`.
- **App/UI em consolidação (`c20-console-unify`):** `studio/`.
- **Legado/oficina pendente de migração para `langchain-seif-workshop`:** `AGENTS.md`, `.seif-pointer.json`, `HANDBACK_G32_ASSET_VERTICAL_SLICE.md`, `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md`, `notepad/`, `seif-cli-grafo.html`, `test_ollama_provider.py`, `.env.exemple`.

## O que NÃO pode entrar aqui

- Novos diretórios/arquivos de oficina na raiz: `skills/`, `objectives/`, `prompts/`, `context-policy/`, `knowledge/`, `simulations/`, `test-context-project/`, `acceptance_evidence/`, `runs/`, `handoffs/`, `plans/`, `chain.json`, `workspace.seif.json`, `seif.yaml`, `.seif/`.
- Referências de host ou workspace em código Python de runtime (`src/langchain_seif/**/*.py`): `/workspace`, `/home/user`, `/home/ubuntu`, `consumer-node`, `production-node`, `.codex-work`, `plans/ecossistema`, `plain-b` (nomes de máquina/host são dados observados, nunca constantes do produto).

## Exceções conhecidas

- `src/langchain_seif/defaults/collection.json` contém digests de integridade e metadados de origem fixados (`workspace_id` / `source_path` de ativos padrão gerados por `seif artifact export`) e não deve ser editado manualmente.

## Guarda automática

`tests/test_product_layout.py` roda com `pytest` e falha se surgir diretório de oficina na raiz ou referência de host/workspace em `src/langchain_seif/**/*.py`.
