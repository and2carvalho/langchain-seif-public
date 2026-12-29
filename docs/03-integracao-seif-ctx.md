# Integração com SEIF ctx, MCP, relay, daemon e store (v2)

> **Estado vigente pós-C3 — 2026-12-03:** a fonte CLI é `seif-cli` ac77c34 (#540): 390 entradas Cobra, 56 tools em `seif mcp serve` e 8 em `seif ctx mcp`. Recursos nativos incluem `ctx compile-store`, `ctx select`, `ctx expand`, `gov context-policy set` e `task context`. Issues #537/#538/#539 registram risco histórico, paridade e correção do mapeamento. O manifesto retém oito repositórios (`seif-cli`, `seif-engine`, `seif-log`, `seif-protocol`, `seif-schema`, `seif-protocol-contract`, `seif-core`, `seif-application` 0.7.0-rc.0); quatro repos privados estão arquivados (`seif-projection`, `seif-observability`, `seif-agent-runtime`, `seif-llm-core`), com projeção e formato de observação em `seif-application`. Camada 4 (`coord-ai-workstation`, `seif-context-workstation`) é referência histórica externa, fora do protocolo ativo.

Status: análise e proposta, com parte verificada em execução (seção 1). Complementa [01](01-modelo-de-dados.md) e [02](02-diagrama.md).

## 1. O que foi verificado e o que não foi

Ambiente: Node 24.22.3 via nvm (`SEIF_NODE=~/.nvm/versions/node/v24.22.3/bin/node`). O `seif` busca o Node em `$SEIF_NODE`, depois em `~/.seif/runtime/node`, depois no `PATH`. Não foi preciso alterar a versão global do Node.

| Item | Estado | Como |
|---|---|---|
| `seif ctx init`, `compass`, `resolve`, `build`, `test`, `export`, `pack` | **Executado** | Projeto de teste em `/tmp/seifctx/aurora`. |
| `seif ctx resolve ... --json` | **Executado** | Devolve `resolution.status`, `messages`, `materials`, `budget`, `expandable`, `unknowns`. Consumer inexistente: `UNKNOWN_CONSUMER`, saída 2. |
| `seif ctx mcp` lista 8 tools; `seif mcp serve` lista 54 | **Executado** | Sonda JSON-RPC por stdio. |
| `langchain.mcp.MCPAdapter` carrega as tools de `seif ctx mcp` | **Executado** (Spike 1) | Em venv descartável (`langchain 1.5.2`, `fastmcp 4.2.6`, `mcp 2.3.0`). O cliente stdio **não herdou o ambiente**: sem `env` explícito (`SEIF_NODE`, `PATH`, `HOME`), o servidor fechou a conexão. |
| `context_resolve` via MCP | **Executado** | Aceita só `query` e `profile` (sem consumer nem objective) e devolve um relatório em texto, não JSON estruturado. |
| Assinar e verificar uma Build | **Executado** (Spike 2) | `seif sign --kind file --content-type application/json` sobre `context-build.json` com a chave do host (`~/.seif/keys/signing.key`, descoberta automática). `seif verify` confirmou hash, assinatura e `evidence_id`. O frame embute o conteúdo. |
| `seif daemon status` | **Executado** | Ativo, com `relay-watch` e `relay-sentinel` ligados. |
| `seif room` | **Só ajuda** | File-first, daemon não exigido. Visibilidade por papel não verificada. |
| `create_agent`, middleware e `BaseStore` no `.venv` do projeto | **Inspecionado** | `langchain 1.5.2`, `langgraph 1.2.25`. |
| `tools/*.tool.yaml`, gateway e executor HTTP (Build v2) | **Só documentação** | Não executado. |
| Runtime HTTP de uma Build (`/v1/context/resolve`) | **Só documentação** | O bundle é exportado pelo Workstation. |
| Projeto SEIF ctx ler unidades `.seif/knowledge` | **Não verificado** | |
| `SeifStore(BaseStore)` sobre a memória do SEIF | **Não verificado** | |

Cuidado operacional, registrado como issue [#537](https://github.com/and2carvalho/seif-cli/issues/537): `seif ctx init --help` **executa** o init na pasta atual e sobrescreve um `.gitignore` existente. Reproduzido também com `-h` e com `init` sem `--help`. Até a correção: rodar `seif ctx` só em pasta dedicada (`context/` ou `/tmp`), nunca na raiz do repositório, e não usar `--help` em verbos `seif ctx` como teste de existência.

## 2. As quatro peças do SEIF que entram no runtime

### 2.1 Projeto SEIF ctx (contexto)

Pasta com arquivos. Os Markdown e YAML são a fonte da verdade.

```
seif.yaml                              manifesto, ambientes, lista de agentes
agents/<id>/AGENT.md                   identidade, consumers e objectives (frontmatter)
agents/<id>/context.yaml               layers, profiles, regras e orçamento
agents/<id>/objectives/<obj>.md        instruções do objetivo
knowledge/**/*.md                      material (seções ## viram itens com locator path#heading)
tools/*.tool.yaml                      contratos de tool (executor, aprovação)
tests/*.ctx.md                         testes de contexto (sem chamar modelo)
builds/build-N/context-build.json      Build imutável, com digest
```

Resultado observado de `seif ctx resolve --consumer assistant --objective answer`: `status RESOLVED`, `messages` prontas (system prompt com preâmbulo, objetivo e material), `materials` com digest e revisão, `budget` (`limit 3000`, `used 245`, estimador `ceil(chars/4)`), `unknowns`, `expandable`, `modelCalls: 0`. O orçamento do profile aparece como `budget.maxTokens` em `context.yaml`.

`seif ctx build` gerou `builds/build-0001/` com `context-build.json` e as matérias-primas, e imprimiu `aurora-context@1 · sha256:5d6ce14d8f2b`.

### 2.2 Servidores MCP

| Servidor | Comando | Tools | Para quê |
|---|---|---|---|
| **seif-context** | `seif ctx mcp --project <pasta>` | 8: `context_compass`, `context_resolve`, `context_find`, `context_test`, `context_doctor`, `context_learn`, `context_why`, `context_report_gap` | Contexto do agente. Observa a *working tree*, não uma Build. |
| **seif** | `seif mcp serve` (stdio) ou `--http :7332` | 54, entre elas `relay_*` (11), `memory_query`, `memory_surface`, `context_query`, `context_retrieve`, `provenance_sign`, `provenance_verify`, `log_append`, `log_get`, `artifact_read`, `artifact_validate`, `session_orient`, `how`, `seif_invoke`, `product_operation` | Governança, relay, memória, proveniência. Algumas exigem token do engine. |

Isso muda o desenho do catálogo: as 54 + 8 tools são **tools reais, configuráveis pelo próprio LangChain**. O super-grupo MCP do nosso catálogo deve espelhar esses nomes (`comando.nome_tool`, `comando.servidor`).

### 2.3 Relay e daemon

`seif relay` mantém briefs e handbacks como arquivos em `~/.seif/relay/<workspace_id>/`, com `claim`, `heartbeat` (TTL), `release` e `close`. O `seif daemon` está ativo com `relay-watch` (observa o diretório do relay e publica no tópico `relay`) e `relay-sentinel` (varre TTLs vencidos). `seif daemon subscribe relay` emite os eventos em JSONL. A maioria das capacidades do daemon vem pausada por padrão.

### 2.4 Store (`.seif/`)

| Verbo | Efeito |
|---|---|
| `seif extract`, `absorb` (`seif context absorb`), `ingest` | Escreve uma unidade `SEIF-KNOWLEDGE-v1` em `.seif/knowledge/<slug>.seif` e a registra no `mapper.json`. |
| `seif compress` | Escreve `.seif/projects/<slug>/code.seif` (topologia de código). |
| `seif context query` / `retrieve` | Recuperação lexical sobre as unidades. Expostas como tools MCP `context_query` e `context_retrieve`. |
| `seif gov journal append` | Histórico de auditoria (`orchestrator-journal.jsonl`). Não é memória. |
| `seif gov memory`, `memory_query`, `memory_surface` | Memória entre sessões e entre IAs. |
| `seif sign`, `seif publish`, `provenance_sign` | Proveniência: assina e publica no log. |

O `AGENTS.md` do `coord-ai-workstation` diz para não escrever diretamente em `.seif/`. As escritas passam pelos verbos.

## 3. Mapeamento conceitual

| SEIF | Nosso modelo | Observação |
|---|---|---|
| Consumer | `agente_classe` | `consumer_id` aponta para o `AGENT.md`. |
| Objective | `objetivo` | Instruções em `objectives/<nome>.md`. |
| Context Profile (`context.yaml`) | `objetivo.perfil_contexto` | Orçamento e regras de camada ficam no arquivo. |
| `toolRules` do profile | `objetivo_comando` | `include` / `exclude` e `required`. |
| Contrato de tool (`tools/*.tool.yaml`) | `comando` | `nome_tool`, `efeito`, `max_chamadas`, `timeout_ms`. |
| Build | `build_ref` | Só digest e ambiente. |
| Frontier (`expandable`) | tool `expandir` do agente | Chama `expand`; ver 5. |
| Status `RESOLVED` / `BLOCKED` | aresta condicional | Ver 02, diagrama 3. |

## 4. Policy e orçamento: onde cada coisa vive

O orçamento de prompt **não é policy**. Ele pertence ao Context Profile (do par consumer + objective) e ao teto do consumer, e o limite efetivo é o menor dos dois. A `policy` do nosso modelo cobre apenas o laço de execução e a política local de tools.

A policy vira middleware nativo do LangChain (nomes confirmados no `.venv` com `langchain 1.5.2`):

| Campo | Mecanismo no LangChain |
|---|---|
| `policy.execucao.max_passos` | `ModelCallLimitMiddleware` |
| `comando.max_chamadas` e `policy.ferramentas.max_chamadas_por_tool` | `ToolCallLimitMiddleware` |
| `comando.efeito = write` | `HumanInTheLoopMiddleware` (`interrupt_on` para as tools de escrita) |
| `objetivo_comando` include/exclude | Lista de tools passada a `create_agent`, filtrada antes de montar o agente |
| Contexto resolvido | `dynamic_prompt` ou um nó `resolver_contexto` antes do agente |
| Roteamento por `BLOCKED` | Aresta condicional no grafo |
| Tipos de estado e contexto do turno | `state_schema` e `context_schema` de `create_agent` |

`create_agent` aceita também `checkpointer` e `store`, que são os pontos de integração da seção 7.

## 5. Dois estágios de integração com o contexto

| | Estágio A: desenvolvimento | Estágio B: produção |
|---|---|---|
| Fonte | Working tree do projeto SEIF ctx em `context/` | Build imutável servida por um runtime HTTP |
| Canal para o nó `resolver_contexto` | **CLI:** `seif ctx resolve "<pergunta>" --project context --consumer <id> --objective <id> --json` | HTTP: `POST /v1/context/resolve`, `expand`, `consumption`, `outcome` |
| Canal para tools | Provedor por comando: `cli` (padrão), `mcp` ou `python` ([04](04-capacidades-preflight-e-room.md), seção 4) | Contratos em `tools/*.tool.yaml` com executor HTTP e aprovação ligada ao `callId` |
| O que traz | `status`, `messages`, `budget`, `expandable`, `unknowns` | `contextRef`, `traceRef`, `deploymentId`, gateway de tools |
| Garantias | Observação da working tree, "não é uma Build" (palavras do próprio `compass`) | Digest da Build, trace, deduplicação de chamadas, aprovação exata |

Correção em relação à versão anterior deste documento: o Estágio A **não depende de MCP**. Dizer que ele "usa só o MCP" foi impreciso. O MCP entra quando o agente consulta o contexto por iniciativa própria (`context_compass`, `context_find`) ou quando uma tool só existe nele.

O adaptador do LangGraph esconde a diferença atrás de uma interface (`resolver_contexto(consumer, objective, input)`), de modo que trocar CLI por HTTP não mude o grafo. O Estágio B fica para depois, como decidido.

## 6. O papel do store e do `absorb` no fluxo

Resposta à pergunta "a Build poderia ser absorvida pelo store como módulo?". Há três papéis distintos, e só um deles recomendo.

| Papel | Mecanismo | Recomendação |
|---|---|---|
| **Corpus de conhecimento recuperável** | `seif extract`/`absorb`/`ingest` → unidade `.seif/knowledge`, recuperada por `context_query` / `context_retrieve` | **Usar** para documentação sobre os verbos do SEIF (o `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md`, por exemplo). É um canal de recuperação do servidor `seif`, separado das camadas do SEIF ctx. |
| **Evidência assinada de uma Build** | `seif sign --kind file|module` (ou `provenance_sign`) | **Não usar no fluxo.** Decisão do dono: assinar é escolha do usuário, como ferramenta opcional do toolkit `seif`. A integridade do release é o digest sha256. |
| **A Build como unidade de conhecimento** | `seif extract builds/...` | **Evitar.** O conteúdo da Build já está nos arquivos de `knowledge/`. Absorvê-la duplicaria material no canal de recuperação e misturaria "o que o agente recebe" com "o que o agente pode consultar". |

Os dois canais de conhecimento são independentes até prova em contrário: o SEIF ctx lê pastas, repositórios git, arquivos, texto inline, HTTP/JSON e recursos MCP, mas a documentação não lista `.seif/knowledge` como fonte. Se quisermos que o mesmo conhecimento sirva aos dois, o caminho de menor risco é manter o Markdown em `context/knowledge/` (fonte do SEIF ctx) e, separadamente, absorver os mesmos arquivos para o store. Isso é uma hipótese a validar no Spike 4.

Onde o store entra no fluxo de execução:

| Momento | Mecanismo |
|---|---|
| Antes do turno | `memory_surface` / `memory_query` trazem memória relevante. |
| Durante | `context_query` / `context_retrieve` para corpus de verbos. |
| Depois do turno | `seif gov journal append` e `log_append` registram o passo, com `traceRef` e o digest da policy. |
| Release | Digest sha256 do release (sem assinatura no fluxo). |

## 7. Integração "de mercado" com LangGraph

O padrão de mercado em LangGraph é implementar as interfaces de persistência, não reinventar o grafo.

| Interface do LangGraph | Para quê | O que usar |
|---|---|---|
| **Checkpointer** (estado da thread) | Retomar, `interrupt`, time travel | **SQLite** (`langgraph-checkpoint-sqlite`). Não colocar no store do SEIF: é gravação de alta frequência, e o store é governado. |
| **`BaseStore`** (memória entre threads) | Memória de longo prazo, por namespace | **Adaptador `SeifStore`** sobre `memory_query` / `gov memory` e unidades `.seif/knowledge`. `BaseStore` tem só dois métodos abstratos (`batch` e `abatch`), então o adaptador é pequeno. |
| **Middleware** | Políticas, limites, aprovação | Seção 4. |
| **Tools** | Ações | Tools MCP carregadas pelo adaptador MCP. |

`SeifStore` é uma proposta a prototipar (Spike 3). Antes de investir, confirmar que `memory_query` e `gov memory` permitem escrita e leitura por namespace sem violar a regra de não escrever direto em `.seif/`.

## 8. Fluxo integrado ponta a ponta

```
0. Autoria (humano ou front): context/ (agents/, knowledge/, tools/) em arquivos; git versiona
0b. Criação do chat:   preflight das capacidades (04) → snapshot → builder_grafo
1. Indexação:          serviço lê os arquivos → artefato_ref (caminho + digest)
2. Montagem:           equipe + agente + objetivo → create_agent com tools filtradas e middleware
3. Turno:
   a. resolver_contexto  → seif ctx resolve --json (Estágio A) ou POST /v1/context/resolve (Estágio B)
   b. BLOCKED?           → nó de bloqueio; senão agente com messages do resolve
   c. tool de leitura    → executa; tool de escrita → interrupt (aprovação humana)
   d. frontier           → tool expandir(ref)
   e. handoff externo    → relay_brief / relay_claim; retomada por evento do daemon
4. Fechamento:         journal append, log_append, report_consumption/outcome (Estágio B)
5. Release:            seif ctx build → digest → build_ref
```

### Contexto entre agentes

| Canal | Persistência | Uso |
|---|---|---|
| Estado do LangGraph | Em processo, checkpointer | Agentes no mesmo grafo |
| Referência (`contextRef`, `traceRef`, chaves de entrada) | Trace do runtime | Agente seguinte resolve o próprio contexto |
| `seif relay` (brief e handback) | Arquivos, com claim e TTL | Outro processo, outro cliente ou humano |

Passe **referências**, nunca o texto resolvido. O texto resolvido por um agente pode incluir material que o profile do próximo agente excluiria (desatualizado, selado, fora de escopo), e entregá-lo contorna a policy do segundo agente.

O relay não é substituto do `interrupt`. O `interrupt` pausa dentro do grafo. O relay serve quando o próximo executor está fora do processo. Para retomar sem polling, o grafo (ou um serviço ao lado dele) assina o tópico `relay` do daemon (`seif daemon subscribe relay`) e dispara a retomada com o `thread_id` guardado no brief.

## 9. Sutilezas de Pydantic e JSON Schema

1. `extra="forbid"` na policy e nos esquemas de argumentos. Um campo desconhecido deve falhar.
2. Padrões que fecham (nega por omissão), como no SEIF ("omitir nega a tool").
3. `schema_version` na policy e função de migração na leitura.
4. Digest do JSON canônico da policy, gravado no registro do turno.
5. **Subconjunto de JSON Schema do SEIF.** O contrato de tool aceita tipos explícitos, `properties`, `required`, `additionalProperties` booleano, `items`, `enum`, `const` e limites de tamanho. Recusa `$ref`, uniões e `pattern`. O Pydantic gera `$defs/$ref` para modelos aninhados e `anyOf` para `X | None`. O `args_schema` da Fase 3 deve evitar essas construções ou passar por um passo de achatamento antes de virar `tools/*.tool.yaml`. É a maior fonte de retrabalho prevista.
6. As tools MCP trazem o próprio `inputSchema`. Para elas, **não gerar** o esquema a partir do banco: usar o do servidor e guardar no banco apenas metadados (`efeito`, limites).

## 10. Spikes

Um spike é um experimento curto, com prazo, para responder uma pergunta antes de se comprometer com o desenho.

| # | Spike | Resultado |
|---|---|---|
| 1 | `seif ctx mcp` em um `MCPAdapter` | **Feito.** Funciona. Exige `env` explícito. `context_resolve` por MCP não serve ao nó determinístico; a CLI serve. |
| 2 | Assinar uma Build | **Feito.** `sign` e `verify` funcionam com a chave do host. |
| 3 | `SeifStore(BaseStore)` mínimo | **Entra na Fase 4** (decisão do dono). Primeiro passo: validar se `memory_query` e `gov memory` suportam namespace. |
| 4 | Fonte `.seif/knowledge` no SEIF ctx | Pendente. |
| 5 | `tools/*.tool.yaml` + executor HTTP | Pendente (Estágio B). |
| 6 | Paridade CLI × MCP | **Feito.** Das 56 tools de `seif mcp serve`, 41 têm verbo confirmado por script; dos 13 restantes, 9 têm verbo existente (a doc mapeia mal), 3 não têm (`artifact_read`, `ollama_chat`, `submit_local_snapshot`) e 1 é incerta (`get_workspace_summary`). Das 8 de `seif ctx mcp`, `context_report_gap` não tem verbo. Issues [#538](https://github.com/and2carvalho/seif-cli/issues/538) e [#539](https://github.com/and2carvalho/seif-cli/issues/539). |

Cada spike roda em `spikes/`, e termina com uma entrada no journal.

## 11. Decisões

Resolvidas pelo dono:

- Projeto SEIF ctx em **`context/`** na raiz do repositório.
- Provedor de tools por comando; **CLI como padrão**, MCP quando necessário (via `langchain.mcp.MCPAdapter` atrás da interface de provedor), cadeias podem misturar os dois. Tool só disponível via MCP deve ser reportada e gerar issue no `seif-cli` (feito: [#538](https://github.com/and2carvalho/seif-cli/issues/538), [#539](https://github.com/and2carvalho/seif-cli/issues/539)).
- Estágio B (runtime HTTP de Build) fica para depois.
- `SeifStore` entra na Fase 4 (Sprint S8), com validação prévia e `SqliteStore` como alternativa.
- A chave do ambiente (`~/.seif/keys/signing.key`) pode ser usada para assinar.
- O front configura as capacidades; o preflight garante, por consumer, que o chat funciona ao ser criado ([04](04-capacidades-preflight-e-room.md)).
- Capacidades `ctx_projeto` e `binario node >= 24`: padrão do adaptador de contexto `seif-ctx`; exigidas só quando esse adaptador está ligado (ver [07](07-fontes-entrega-e-generalidade.md), seção 4).
- Visibilidade no `seif room`: não existe; o filtro é nosso (verificado no código, ver [04](04-capacidades-preflight-e-room.md)).
- MCP de terceiros nasce em quarentena (efeito presumido `write`); classificar e liberar explicitamente ([04](04-capacidades-preflight-e-room.md)).
- Observabilidade por agente com Langfuse (sem serviços pagos da LangSmith), com tags e metadados dos nossos conceitos.
- Invariantes de governança checadas no preflight como regras tipadas (básico).
- Núcleo sem servidor; CLI e MCP por stdio como padrão; o `seif room` é transporte local por baixo dos panos.
- Consumers interagem por referências; o usuário endereça e acompanha cada um.
- Pacote de equipe exportável e consumível por outras aplicações; vocabulário por vertical como mapa de rótulos.
- Proposta aguardando aceite: a fábrica é um motor declarativo que executa localmente e exporta pacotes (ver `notepad/Brainstorm.md`, Q11).

Em aberto (nenhuma bloqueia as sprints):

1. **Toggle de capacidades do daemon pelo front.** Proposta: só com confirmação explícita e `--reason`, registrado no journal.
2. **`expandir(ref)` por CLI.** O `expand` existe no runtime HTTP; na CLI `seif ctx` não há verbo equivalente. Verificar `find` e `why` como substituto.
3. **`SeifStore`.** Depende de a memória do SEIF suportar namespace.
4. **O `seif room say` chamado de fora aplica o limite de saltos?** Não verificado.
