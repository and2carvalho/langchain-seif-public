# Brainstorm v3: seif-cli (pods, ativos, links) e laboratório de treino

Estado: **selado em 2026-12-05**. Todas as perguntas (P1 a P7) foram respondidas; as decisões estão na decisão 92 de [docs/06](../../docs/06-handoff-avaliacao.md). Não editar.
Data de referência: seif-cli `603f209` (binário instalado = HEAD); lab `legal-llm-training` lido por ssh, somente leitura (`reports/private` não foi lido).

## 1. O que mudou desde nossa auditoria (`6a7d304`)

Sete commits novos no seif-cli, mais trabalhos anteriores ainda não absorvidos:

| Tema | Commits | O que é |
|---|---|---|
| Ativos governados | #552, #553 | rótulos decididos por decisão, promoção, rollback, revogação; usados em governança de papéis, contexto de tarefa e ABSORB no close-ritual |
| Adaptadores de prompt | #551 | Langfuse e LangSmith Hub como fontes de prompt |
| Projeção de skills | #555 (`internal/skillproj`) | `seif start` projeta skills ratificadas no cliente |
| Motor próprio | `603f209` | seif-cli carrega o engine por sha256 (ENGINE_VERSION 0.8.4) e publica snapshot de 8 tools `context_*` "consumidas por langchain-seif" |
| `workspace kind` | `d601617` | `none\|lite\|full\|member`, com `--json` (nossa issue #543, fechada) |
| Links tipados | #520 | escritor governado de links dirigidos (alvos: pending, memo governado, decisão, invariante PIR, ciclo; recusa ciclo em `depends_on`; `gov amend`) |
| Pods e guarda-chuva | `pod*.go`, `87d0260` | verbos `pod create/bind/list/show/reconcile/add-workspace/remove-workspace`; `workspace member add/list/remove/sync-pointers` (irmãos fixados por commit) |
| Pendings | #512, #513, #523, #525 | correções e validação de pendings recebidos |

## 2. Fatos medidos

1. **Tools MCP: sem deriva.** Sonda real contra o binário atual: 64 tools, nenhuma nova, removida ou alterada em relação a `seed/seif/mcp-tools.json`. O contrato que consumimos hoje está intacto.
2. **Verbos CLI: há deriva.** O catálogo de capacidades do CLI tem 394 verbos. Comparação heurística com `seed/seif/catalogo/cli-*.json` deixa 35 sem correspondência. Parte é falso positivo do parser (por exemplo `classify`, `artifact read`, que existem no mapa `cli_verbos.yaml`). Genuinamente novos ou ausentes do catálogo: `workspace kind`, `workspace member *`, `workspace set-*`, `artifact export/format`, `gov absorb`, `gov memo classify|publish|ratify`, `gov cycle decision-add`, `gov session seal`, `gov pending migrate-legacy`, `pod *` (parte). A lista exata precisa de revisão manual.
3. **`sync_catalog --report` não vê isso.** Ele só compara o arquivo MCP do seed. Não detecta verbo CLI novo.
4. **Campo `danger` do catálogo do CLI não serve de classificação de efeito**: aparece `False` até em `pod create` e `installation revoke`. Efeito continua sendo auditoria por leitura de código (como S8a.1).
5. **Pods dependem do engine remoto** (conta, namespace `user/pod`). Isso é rede e conta, fora do nosso núcleo local.

## 3. Respostas às perguntas do dono

**As ferramentas novas ajudam?** Sim, em quatro pontos, nenhum urgente para o caminho crítico:
- `workspace kind --json` substitui nossa sonda de arquivos em `detectar_workspace` (opcional, com a sonda como padrão).
- O snapshot das 8 `context_*` dá um teste de contrato do lado deles que podemos espelhar.
- Links tipados e recusa de ciclo são o modelo certo para as arestas do S12.
- Ativos com rótulo, promoção e rollback cobrem o que chamamos de `fixo` e aceite, no lado seif.

**Precisamos atualizar o seed?** Sim, em duas camadas:
- Camada de dados: `cli_verbos.yaml`, árvore `catalogo/`, `efeitos.yaml` (verbos novos), `fonte.yaml` (pin de commit). `mcp-tools.json` fica como está.
- Camada de processo: um teste de deriva para verbos CLI, hoje inexistente.
Projetos existentes precisam rebuild e novo aceite local, pois `efeitos.yaml` muda de digest.

## 4. Pontos de análise

### 4.1 Ativos do seif-cli vs. nosso port de skills e `liberacoes.yaml`
Risco de duas fontes de verdade. Posição inclinada: nossa arquitetura prevalece (decisão 79). Os ativos do seif-cli são **uma fonte de skills/prompts** entre outras, entrando pelo adaptador `integracao`, sempre como `candidata` até o aceite local (decisão 71). Rótulo do seif (promovido) é evidência de proveniência, nunca substitui nosso aceite nem nosso pin `fixo`.
- P1. Importar rótulo e decisão de promoção como metadado em `extensoes.x-seif` na skill? Ou ignorar até haver necessidade?
- P2. O adaptador Langfuse/LangSmith Hub do seif-cli e nosso S8c (Langfuse) disputam o mesmo papel? Inclinação: o nosso é de saída (traços, prompts versionados do projeto); o deles é de entrada para ativos. Verificar lendo o código antes de concluir.

### 4.2 Links tipados vs. grafo de evidência (S12)
O writer do seif-cli já define alvos tipados, validação por schema e recusa de ciclo. Antes de projetar S12, ler `gov_links.go` e o armazenamento (pendência E2) e **adotar o vocabulário de alvo e a regra de ciclo**, mapeando-os para `relacao` de `grafos/tipos.yaml`. Escrita de links continua passando por propose→approve, como em memória.
- P3. S12 consome links só por leitura (`artifact read`) ou também propõe? Inclinação: leitura primeiro.

### 4.3 Pods e membros guarda-chuva vs. backlog C7
`workspace member` (irmãos fixados por commit, `sync-pointers`) é parente do nosso pin de release. `pod *` é conta e rede. Inclinação: **pod fica no backlog como adaptador opcional**, sem entrar no núcleo. Um pod seria um conjunto de projetos; no nosso modelo, um projeto por cliente e release imutável cobrem o uso local.
- P4. Existe caso de uso real de pod antes do S11? Se não, C7 permanece em backlog.

### 4.4 Engine próprio do seif-cli
O CLI agora fixa o engine por sha256 e avisa que scripts de sync de workstation/coord não devem ser rodados (apagariam #541/#550). Consequências para nós:
- Nosso sinal de verdade é o binário instalado + sonda MCP, não repositórios irmãos.
- Adicionar teste de contrato local contra `mcp-tools.snapshot.json` do CLI (quando disponível) além do nosso seed.
- P5. Registrar no `fonte.yaml` o commit do seif-cli e o `ENGINE_VERSION` usados na sonda? Inclinação: sim.

### 4.5 `legal-llm-training` como adaptador externo e, depois, como projeto
O lab é um vertical separado (namespace `x-legal-training-lab`) e continua fora do framework. Já respondemos a issue #2. O que o lab pede e o que devemos:
- **Conteúdo de release estável para ele consumir:** S9a entregue (fluxos, perfis), `docs/10` com tabela de estabilidade. Falta um **release sintético de exemplo** versionado para o contrato JSONL dele.
- **Caminhos desatualizados no documento dele:** lê o commit antigo `0479c3d` e cita `seed/fluxos/ancoragem.yaml`, `seed/grafos/tipos.yaml`; os reais ficam em `src/langchain_seif/seed/...`. Afirma que fluxos, perfis e builder estavam "planejados"; hoje estão entregues (S9a, S7b). Vale um comentário na issue #2.
- **Tarefas sobre arestas** (ex.: explicar fluxo, detectar handoff) esperam S12.
- **Privacidade:** só dados sintéticos ou release explicitamente liberado, sem traços do Langfuse. LGPD: a filtragem deve ocorrer no nosso build (já descartamos conteúdo não liberado), não no lab.
- **Etapa futura:** quando estabilizar, o lab pode ser um projeto gerado pela integração e renderizado pelo desktop. Pré-requisitos: S11 (primeiro projeto real do dono, repositório próprio), S6b.1 (contexto congelado no release), S6c (testes de contexto). Hoje ele **ainda não** tem esse lugar; antes disso seria atalho.
- P6. Quem escreve o release sintético de exemplo: nós (dentro de `tests/` ou `docs/`) ou o próprio lab a partir do contrato? Inclinação: nós, com digest estável de teste.

## 5. Plano para manter as rédeas

Ordem proposta (sem mudar a atual): S6b.1, S6c, S11, S10, depois um sprint curto novo **S6d: atualização do seed e deriva de verbos CLI**.

S6d (proposta de escopo):
1. Pin do seif-cli (`603f209`) e `ENGINE_VERSION` em `fonte.yaml`.
2. Extrair a lista de verbos do catálogo do CLI (`internal/capability/catalog.json`, ou `seif` em `/tmp` descartável) e comparar com o catálogo do seed; `sync_catalog --report` passa a listar verbos novos/removidos.
3. Auditar por leitura de código os verbos novos e classificar em `efeitos.yaml` (leitura, escrita local, rede, conta). Campo `revisor` registra commit.
4. `detectar_workspace` com ligação opcional a `workspace kind --json`.
5. Teste de contrato contra o snapshot `context_*`.
6. Rotina: auditoria de deriva a cada avanço relevante do seif-cli, com pin explícito. Sem pin atualizado, o framework não promete compatibilidade.

Mantemos agnósticos: núcleo sem pods, sem ativos do seif, sem referência ao consumidor. Nada vertical no repositório do framework. Sem LangSmith pago.

## 6. Perguntas abertas

| # | Pergunta | Inclinação |
|---|---|---|
| P1 | Importar rótulo/promoção do seif como metadado de skill? | Sim, só como proveniência em `x-seif` |
| P2 | Adaptador Langfuse do seif-cli sobrepõe S8c? | Provavelmente não; ler código |
| P3 | S12 só lê links ou também propõe? | Ler primeiro |
| P4 | Pod tem uso real antes de S11? | Não; C7 segue em backlog |
| P5 | Registrar commit e `ENGINE_VERSION` do seif-cli no seed? | Sim |
| P6 | Quem escreve o release sintético do lab? | Nós |
| P7 | Criar S6d antes ou depois de S11? | Depois de S6c, antes de S11 se os verbos novos forem usados por ele |

## 7. Rodada 1 de respostas (2026-12-05)

| # | Resposta do dono | Verificação / consequência |
|---|---|---|
| P1 | Sim | Rótulo e promoção do seif entram como proveniência em `extensoes.x-seif`; não substituem nosso aceite nem o pin `fixo` |
| P2 | Verificar o código | Feito, abaixo |
| P3 | S12 também propõe | Propor continua por propose→approve; sem escrita direta de link |
| P4 | Sem uso de pod antes de S11 | C7 segue em backlog |
| P5 | Ok | Commit e `ENGINE_VERSION` entram no `fonte.yaml` no S6d |
| P6 | Pediu esclarecimento | Abaixo |
| P7 | Livre | S6d depois de S6c e antes de S11 (abaixo) |

**P2, verdade medida em `internal/asset/prompt*.go` (seif-cli `603f209`).** Os adaptadores Langfuse e LangSmith Hub do seif-cli são **importadores offline**: leem um export (limite de 32 MiB), validam sob o perfil (`langfuse-prompt/1`, `langsmith-hub-prompt/1`), rejeitam segredos, resolvem referências (`@@@langfusePrompt:…@@@`, `$seif_hub_prompt_ref`) contra o store por pin e recusam ciclo. Não fazem chamada HTTP nesse caminho. O resultado é um ativo de prompt endereçado por conteúdo. O nosso S8c é de saída (traços e observabilidade no Langfuse). Não há sobreposição. Posição: o seif-cli é uma fonte de prompts por export; nosso adaptador `integracao` pode consumir esses ativos como skills/prompts `candidata`.

**P6, esclarecimento.** O lab definiu um contrato JSONL de exemplos de treino (`input.release_digest`, `target`, `provenance`...) e precisa de um release de exemplo para testar. Pergunta: quem produz esse release de exemplo, com dados fictícios? Proposta: nós, como fixture sintética em `tests/` com digest estável, porque o formato de release é nosso contrato (`docs/10`). O lab só escreve o exportador JSONL em cima dele. Assim o lab nunca depende de dados reais para evoluir.

**P7, escolha.** S6d entra após S6c e antes de S11. Razão: S11 é o primeiro projeto real e vai rodar com o binário atual; sem pin e sem a lista de verbos auditada, o primeiro projeto nasce sobre um seed desatualizado, e o aceite local do operador seria dado duas vezes (antes e depois do refresh de `efeitos.yaml`).

**Contrato de efeito.** O campo `danger` do catálogo do seif-cli é `false` nos 394 verbos porque é o valor padrão em `build.go` e nenhum overlay o preenche. Abri a issue seif-cli#559 propondo uma classe de efeito explícita (`effect`, com `unknown` como padrão). Nossa auditoria continua como autoridade.
