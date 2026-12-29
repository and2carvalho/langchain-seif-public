# Conceitos

**Projeto.** Uma pasta com `projeto.yaml`, criada por `langchain-seif projeto novo`. Um projeto por cliente. Guarda `fontes/`, `context/`, `skills/`, `fluxos/`, `grafos/`, `liberacoes.yaml`, `aprovadores.yaml`, `releases/` e `.langchain-seif/` (banco SQLite local, auditoria, aceites). Os arquivos são a fonte da verdade; o banco é derivado (`projeto reconstruir`).

**Fonte.** De onde vêm as tools: `mcp-stdio`, `mcp-http`, `cli` (manifesto `fontes/<id>/fonte.yaml` com os comandos declarados) ou Python. O binário de uma fonte CLI ou MCP stdio só roda se estiver em `FONTES_COMANDOS_PERMITIDOS`. Cada importação grava um manifesto com o `contrato_digest` de cada tool; mudou o contrato, a tool volta à quarentena.

**Tool (comando).** Uma entrada do catálogo com `executor` (`cli`, `mcp`, `python`), `efeito`, `aprovacao`, `liberacao` (`quarentena`, `liberado`, `bloqueado`), limites (`max_chamadas`, `timeout_ms`, `retry_max`) e o esquema de entrada.

**Toolkit.** Agrupa fontes com uma policy padrão e adaptadores exigidos. A equipe escolhe toolkits; a composição só estreita.

**Equipe, agente, consumer, objetivo.** A equipe tem agentes. Cada agente responde por um **consumer** (o nome pelo qual é endereçado, `@consumer`) e tem **objetivos**; cada objetivo inclui ou exclui tools. O contexto é resolvido por consumer e objetivo.

**Policy.** Limites de execução do agente, estreitados pelo objetivo (`efetiva = agente ∩ objetivo`): `ferramentas` (pago, esqueleto, `max_chamadas_por_tool`, `retry_max`) e `execucao` (`max_passos`, `ao_bloquear`).

**Invariante.** Regra de governança com regras tipadas executáveis (por exemplo, efeito máximo ou só tools liberadas). Sem regras, é documentada e o preflight a relata como não executável.

**Preflight.** Verificação somente leitura de um agente ou de uma equipe: tools liberadas e classificadas, invariantes, adaptadores, contexto, testes de contexto, skills, extensões e aceites. Resultado `READY`, `READY_WITH_UNKNOWNS` ou `BLOCKED`.

**Chat.** Conversa com a equipe; só é criado se todos os agentes passarem no preflight. Mensagens `@consumer texto` endereçam um agente; consumers delegam por referência.

**Aprovador e aprovação.** O aprovador é quem decide uma escrita pedida pelo agente, com credencial própria (`X-Approver-Token`), distinta de consumidor e operador, cadastrada em `aprovadores.yaml`. Cada ação de escrita gera uma **aprovação** (`PENDENTE`, `APROVADA`, `RECUSADA`, `CONSUMIDA`, `EXPIRADA`) ligada a um digest dos argumentos; o despacho a consome uma única vez. Ver [aprovações de escrita](aprovacoes.md).

**Perfil de papel e fluxo.** Instruções, fluxo de ancoragem, toolkits, policy e invariantes de um papel. O fluxo (`fluxos/<id>.yaml`) chama capacidades em ordem, com condições fechadas; ver [perfis, fluxos e skills](papeis-fluxos-e-skills.md).

**Skill.** Pasta no formato Agent Skills (`SKILL.md`). Em release, sempre `fixo` (versão e `sha256`). Skill nunca concede nem estreita tools.

**Contexto.** Texto por consumer e objetivo, vindo de `context/<consumer>/<objetivo>/` (adaptador `pasta`) ou de um adaptador. Testes de contexto (`context/tests/*.yaml`) conferem a seleção.

**Release.** Diretório imutável com o manifesto e o conteúdo da equipe; ver [contrato do release](contrato-do-release.md).

**Pacote de equipe.** `.seif-equipe.json` (`export`/`import`): leva a composição, nunca a decisão do operador; tools novas entram no mais restritivo.
