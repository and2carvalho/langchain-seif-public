---
name: ancoragem-do-workspace
description: Ajuda a identificar, como heurística opcional, se um workspace usa store, lite ou nenhum modo SEIF. Use ao orientar a leitura do contexto de um projeto.
license: MIT
---

# Ancoragem do workspace

Esta orientação é um exemplo opcional. Ela não altera o workspace, não executa o CLI e não é uma condição obrigatória do agente.

- `workspace.seif.json` ou `.seif/` sugere o modo `store`.
- `.seif-lite/` sugere o modo `lite`.
- Sem esses sinais, considere `nenhum`.

Os sinais são uma heurística. Se houver dúvida, explique a incerteza e deixe a escolha para a pessoa responsável pelo projeto. Não crie nem remova esses arquivos ou diretórios.
