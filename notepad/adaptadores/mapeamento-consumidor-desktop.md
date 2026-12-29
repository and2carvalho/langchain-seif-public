> **Notas de trabalho, não contrato.** Mapa de campos entre o release e um consumidor externo (um desktop com projetos próprios), feito na rodada de brainstorm. O framework **não** referencia esse consumidor em seus docs (decisão 72); quem escrever o adaptador dele usa a porta `integracao` ([docs/09](../../docs/09-adaptadores-de-integracao.md)) e pode partir deste mapa.


# 09. Mapeamento no papel: release × seif-context-workstation (exemplo de adaptador)

> **Agnosticismo (decisão do dono, 55):** o `seif-context-workstation` é **um** adaptador de integração, o do dono, e não o único. Nada neste arquivo cria regra no núcleo do langchain-seif. O núcleo e o contrato são agnósticos de adaptadores, consumidores e integrações; cada adaptador reaplica as regras próprias na sua implementação, usando a porta e as extensões descritas na seção 4c. As tabelas abaixo são **o mapa daquele adaptador**.

**Estado:** spike de leitura, sem código. Fonte dos fatos: `../../seif-context-workstation` (`docs/context-tools.md`, ADR-006, ADR-007, `docs/context-runtime.md`, `reference/agent-tools/context-project.json`, `sdk/python/context_client.py`). Onde algo não foi lido ou executado, está marcado como **não verificado**.

O objetivo é saber se um release do langchain-seif pode virar um projeto do Workstation, e se o Workstation pode servir de adaptador de contexto da nossa biblioteca. Nenhuma vertical entra no nosso repositório; o exemplo real usado é a referência do próprio Workstation (`reference/agent-tools`, um agente educacional com duas tools).

## 1. Cuidado de vocabulário

| No Workstation | Quer dizer | No langchain-seif |
|---|---|---|
| `source` (`inline`, `folder`, `git`, `file`) | Material de **conhecimento** do agente | **contexto** (adaptador `seif-ctx`, `pasta`) |
| `layer` | Camada de conhecimento sobre sources | contexto do consumer |
| `tool` | Contrato de função chamável | tool **liberada** de uma `fonte` |
| (não existe) | Origem de tools (MCP, CLI) | **`fonte`** |

A palavra "source" do Workstation **não** corresponde à nossa `fonte`. No código e nos docs, nunca traduzir um pelo outro.

## 2. Mapa de campos

Formato do Workstation: `seif-context-workstation.project.v1` (`context-project.json`). Campos de topo: `projectId`, `name`, `buildName`, `defaultEnvironment`, `environments`, `sources`, `layers`, `objectives`, `profiles`, `consumers`, `tools`, `tests`.

| Workstation | langchain-seif | Correspondência |
|---|---|---|
| `projectId`, `name`, `buildName` | projeto, equipe, release | Direta. |
| `environments[]` (`id`, `traceRetention`, `maxTraces`) | ambientes do release | Direta. Retenção de traces é do Workstation, não nossa. |
| `consumers[]` (`id`, `name`, `defaultObjective`, `profiles{objetivo→perfil}`) | `agente_classe` / consumer da equipe | Direta. |
| `objectives[]` (`id`, `name`, `instructions`) | objetivo (tarefa) com instruções | Direta. |
| `profiles[]` (`budget.maxTokens`, `rules` por layer, `toolRules`) | Context Profile e policy do consumer | Parcial. `toolRules` inclui ou exclui tools; omissão nega (igual ao nosso default-deny). |
| `layers[]`, `sources[]` | contexto (adaptador) | Sem equivalente próprio nosso; vem do adaptador de contexto. |
| `tools[].id`, `name`, `version`, `description` | `comando.id`/nome da tool, descrição | `version` (semver) **não temos**. |
| `tools[].parameters` (subconjunto de JSON Schema) | `schema_args` | Direta; nosso subconjunto vem de `assert_seif_schema_subset`. Conferir se os dois subconjuntos são compatíveis (**não verificado**). |
| `tools[].result` | (opcional) | Não temos; podemos omitir. |
| `tools[].effect` (`read`/`write`) | `efeito` | Direta. |
| `tools[].approval` (`none`/`required`) | `aprovacao` (`nenhuma`/`humana`) | Direta. |
| `tools[].maxCalls`, `timeoutMs` | `comando.max_chamadas` (1 a 20, padrão 3) e `comando.timeout_ms` (100 a 30000, padrão 5000); `policy.ferramentas.max_chamadas_por_tool` | **Direta. Já existem no nosso modelo** (correção: a versão anterior deste doc dizia que não tínhamos). |
| `tools[].contractDigest` | `contrato_digest` | Semelhantes no propósito. O algoritmo de cálculo pode diferir; **não verificado**. Não assumir igualdade. |
| `tests[]` | preflight e testes de regressão | Conceito semelhante, formato diferente. |
| (não existe) | **estado** `quarentena/liberado/bloqueado`, `efeito_classificado`, `saida_nao_confiavel` | Só nosso. Vira a regra de exportação (seção 3). |
| (não existe) | invariantes, capacidades, adaptadores, equipe multiagente com handoff | Só nosso. Fora do `context-project.json`. |

O que o Workstation tem e nós não: `version` por tool, Build imutável com verificação de bytes, identidades e RBAC, aprovação ligada à chamada exata (`contextRef`, tool, `callId`, argumentos, 5 minutos), idempotência com estado `UNKNOWN`, traces com retenção, bundle de Runtime exportável.

## 2b. Princípio: o contrato do framework é a fonte da verdade (decisão do dono)

Só entra no nosso contrato o que corresponde a uma primitiva do LangChain/LangGraph ou a uma regra de governança que a nossa biblioteca aplica. O Workstation e o front web seguem a nossa especificação, não o contrário. Primitivas verificadas nas versões instaladas (`langchain 1.5.2`, `langgraph 1.2.25`, `langchain-core 1.8.5`):

| Campo do contrato | Primitiva que o aplica | Observação |
|---|---|---|
| `nome`, `descricao`, `schema_args` | `BaseTool` (`name`, `description`, `args_schema`) | Direta. |
| `aprovacao: humana` | `HumanInTheLoopMiddleware(interrupt_on={tool: True})`, sobre `interrupt` do LangGraph | Direta. |
| `max_chamadas` | `ToolCallLimitMiddleware(tool_name=..., run_limit=..., thread_limit=...)` | Direta. **Definir a semântica:** por execução (`run_limit`) ou por thread (`thread_limit`). O Workstation conta por contexto retido (15 min). |
| `timeout_ms` | Nenhuma primitiva **por tool** encontrada no `BaseTool`. O LangGraph tem `TimeoutPolicy(run_timeout, idle_timeout)` **por nó**, cooperativo (asyncio). | Hoje aplicamos no provedor (timeout do subprocesso/HTTP). Manter assim e testar. |
| retry | `ToolRetryMiddleware`, `RetryPolicy` | Ainda não modelado. **Regra proposta:** retry só em tool `read`; nunca em `write` (o Workstation trata falha de write como `UNKNOWN`, não repetível). |
| `efeito` | Não é primitiva; é a regra que decide aprovação, retry e quarentena | Nossa. |
| `estado`, `efeito_classificado`, `saida_nao_confiavel` | Nenhuma | Governança nossa; middleware da biblioteca. |
| traces | `CallbackHandler` do Langfuse | Direta. |
| `version` por tool | Nenhuma | Fica do lado do Workstation (arquivo de extensão ou valor derivado pelo exportador). Nosso equivalente é `contrato_digest`. |

**Versões que precisam bater:** o `ReleaseManifest` registra `runtime` com as versões de `langchain_seif`, `langchain`, `langgraph` e do `seif` CLI usados para construí-lo. O `carregar` compara com o ambiente e recusa (ou avisa, a definir) quando divergem. O mesmo bloco serve ao Workstation para saber se entende o release. Publicamos o JSON Schema do `ReleaseManifest` mais **arquivos de referência** (release de exemplo e o `context-project.json` esperado), para o Workstation e o front testarem a conformidade com a nossa especificação.

**Limite do argumento do CLI compartilhado:** o `seif` CLI comum garante que o Workstation reconhece os mesmos **verbos e contratos**. Não garante execução: a tool só roda pelo gateway se houver um executor (decisão pendente, seção 4).

## 3. Direção 1: release para projeto do Workstation (exportador)

Função pura e unidirecional: `exportar_workstation(release) -> context-project.json`. Perda de informação aceita; não há importação de volta.

Regras propostas:
1. Só tools `liberado` (e `efeito_classificado=true`) viram `tools[]`. Quarentena e bloqueado nunca são exportados.
2. `efeito` e `aprovacao` mapeiam direto. Uma tool `write` sempre sai com `approval: required`.
3. `saida_nao_confiavel` não existe no formato. Registrar em `description` ou numa extensão (se o schema aceitar campos extras: **não verificado**); caso contrário, declarar a perda no relatório de exportação.
4. Cada par consumer + objetivo recebe um perfil com `toolRules` explícitas, nunca implícitas.
5. Os nossos digests (`contrato_digest`, digest do release) ficam em metadados do nosso lado. O digest de Build é do Workstation; não os confundir.
6. Validação: `runtime/node runtime/engine/context.mjs validate --project <arquivo>` (comando citado em `docs/context-tools.md`; **ainda não executado por nós**).

## 4. Direção 2: Workstation como adaptador de contexto

Seria um adaptador de contexto **externo** (valor da porta `contexto` registrado pela lista permitida do operador, por exemplo `workstation-runtime`), ao lado de `seif-ctx`, `pasta` e `desligado`. O núcleo não o traz embutido.

Fluxo, conforme `docs/context-tools.md` (seção "Integrate the application"): o SDK Python (`run_agent_turn`) entrega ao aplicativo mensagens, esquemas de função e um callback `execute`; **o laço do modelo é do aplicativo**. Isso casa com o LangGraph: o nó do agente chama o modelo, e a execução de tool passa pelo callback do gateway.

Pontos de atrito:
- **Executor (decidido):** **o núcleo executa as tools em Python, em processo.** Um gateway externo (como o do Workstation, `context-tool-executor.v1`) é decisão do **adaptador**, não do núcleo; o núcleo só garante um `call_id` estável (seção 4b) para que um adaptador possa deduplicar. Quem escrever esse adaptador expõe nossas tools como executor ou chama o gateway por conta própria.
- **Aprovação (decidido):** a aprovação do núcleo é a do LangGraph (`interrupt` / `HumanInTheLoopMiddleware`). **Não há campo `aprovacao_por` no núcleo.** Um adaptador que queira outra autoridade de aprovação declara isso na sua extensão (seção 4c) e a aplica no seu lado. O exportador do Workstation, por exemplo, força `approval: required` em tool `write` porque o Workstation exige; isso é regra dele.
- **Traces:** Workstation e Langfuse. Propor `trace_id` comum como metadado (não verificado se o Workstation aceita um id externo).
- **Dois runtimes:** Node 24 (Runtime) e Python. A dependência de Node já existe para `seif-ctx`.

## 4b. Contrato de execução da tool (decidido)

**Limites e retry**
- `max_chamadas` = **por execução** (`run_limit` do `ToolCallLimitMiddleware`), padrão 3 para `read` e **1 para `write`**, faixa 1 a 20. Novo `max_chamadas_thread` opcional (padrão nulo, vira `thread_limit`; exige `max_chamadas ≤ max_chamadas_thread`). Exportação: `maxCalls` recebe `max_chamadas`.
- Retry **desligado por padrão**. Opt-in só em tool `read`, no máximo 2 tentativas (`ToolRetryMiddleware`). Escrita nunca repete.
- Resultado de uma execução de tool tem três estados: `ok`, `falhou` (falha comprovadamente antes de agir: validação, negação, quarentena) e **`desconhecido`** (timeout, processo morto, resposta perdida). Em `desconhecido` a mensagem ao modelo diz: "resultado desconhecido, não repita, peça verificação". O provedor CLI mata o subprocesso no timeout, mas o comando pode ter agido; portanto devolve `desconhecido`, não `falhou`.

**Registro de intenção (opcional): o que o LangChain/LangGraph oferece**
O Workstation grava a intenção antes de despachar e deduplica por `callId`. Verificado nas versões instaladas:
- `tool_call_id` (`ToolMessage`, origem na `AIMessage`) é único por chamada pedida pelo modelo: **é o nosso `call_id` natural**.
- `durability` (`"sync"`, `"async"`, `"exit"`; padrão `"async"` em `pregel/main.py`) controla quando o estado é gravado, **por superpasso** (nó), não por chamada de tool, e grava depois do nó. **Não equivale** a "intenção antes do I/O".
- `interrupt` **reexecuta o nó desde o início** ao retomar. Um efeito colateral antes do `interrupt` rodaria duas vezes. Regra: aprovação sempre **antes** de qualquer despacho; teste de que uma tool `write` executa exatamente uma vez entre `interrupt` e retomada.
- **`@task` (API funcional), verificado por experimento** (`langgraph 1.2.25`, checkpointer em memória, contador de efeitos): (A) efeito dentro de `@task` antes de um `interrupt` roda **1 vez** e não repete na retomada; (B) o mesmo efeito **fora** de `@task` roda **2 vezes** (reexecução do nó); (C) `@task` concluída e falha posterior: a retomada **reaproveita** o resultado, efeito 1 vez; (D) falha **dentro** da `@task` depois do efeito: o resultado não foi gravado e a retomada **repete o efeito** (2 vezes). Conclusão: `@task` memoriza resultados **concluídos** (janela `ok`); não cobre a janela em que o processo morre no meio da chamada (janela `desconhecido`). Não testado: `@task` dentro de um nó de `StateGraph`.

Conclusão: o framework dá o **identificador** (`tool_call_id`), a **persistência por nó** e a **memorização de resultados concluídos** (`@task`), mas não o registro de intenção por chamada. Esse registro é nosso, opcional, e **não depende de `@task`** (funciona também fora de um grafo, na biblioteca e no MCP). É ele que cobre o caso D:
- Campo por tool `idempotencia: registro | nenhuma` (padrão `registro` em `write`, `nenhuma` em `read`).
- Com `registro`: antes de despachar, grava `chamada_tool(call_id, tool, digest_args, estado=pendente)`; depois `ok`, `falhou` ou `desconhecido`. Se o mesmo `call_id` reaparece com estado `pendente`, `ok` ou `desconhecido`, **não despacha de novo** e devolve o estado.
- Só o digest sha256 dos argumentos é guardado, nunca os argumentos brutos (o Workstation também não os retém).
- Armazenamento: tabela no banco do projeto (precisa de consulta por `call_id`) mais evento na porta `auditoria`.
- Regra de validação do release: se houver tool `write` com `registro`, a execução usa `durability="sync"`.
- `call_id` e o estado vão para os metadados do Langfuse.

## 4c. Adaptadores de integração e extensões (decisão do dono)

O núcleo não conhece Workstation, n8n, desktop nem nenhum consumidor. Para qualquer pessoa escrever o seu adaptador e acrescentar os campos que quiser:

1. **Porta `integracao`:** um `Protocol` `Integracao` com `nome`, `namespace` (por exemplo `x-workstation`), `schema_extensao` (modelo Pydantic do que o adaptador aceita nas suas extensões), `validar(release) -> relatorio` e `exportar(release) -> artefatos`. Registro por **lista permitida do operador** (como os adaptadores de contexto), com ponto de entrada `langchain_seif.integracoes`. Adaptadores vivem **fora** deste repositório.
2. **`extensoes`:** campo `dict[str, dict]` no release, na tool, no consumer e na equipe, com chaves `x-<adaptador>`. O núcleo **guarda e devolve sem interpretar**. Fica fora do `contrato_digest` (o contrato da tool não muda por causa de um consumidor) e dentro do digest do release (integridade). Namespace sem adaptador registrado vira **aviso** no preflight, não erro.
3. **Regras do consumidor ficam no adaptador:** por exemplo, "write exige aprovação" e `version` por tool são do adaptador do Workstation. O núcleo mantém só as **suas** regras (quarentena, `write` com `aprovacao` humana por padrão, limites, estados).
4. **Conformidade:** o núcleo publica o JSON Schema do `ReleaseManifest` e releases de exemplo (arquivos de referência). Cada adaptador testa contra eles no próprio repositório.

## 5. Recomendação

1. **Primeiro a direção 1** (exportador), por ser barata, unidirecional e testável contra o validador do Workstation. Entra na S9, junto com o release.
2. **Depois a direção 2** (adaptador), só depois de decidir executor e aprovação. Não entra no roadmap atual.
3. **O desktop novo desmembrado** (sem a camada web JS) é um projeto separado. Não verificado: o grau de acoplamento entre o desktop C#, o hub e a camada web (`web/*.mjs`). Isso precisa de leitura própria antes de qualquer decisão.

## 6. Verificações (feitas em 2026-12-04, somente leitura do código local do desktop; nada foi executado)

| Item | Resultado | Fonte |
|---|---|---|
| Campos extras em `tools[]` | **Recusados.** Chaves aceitas: `id`, `name`, `version`, `description`, `parameters`, `result`, `effect`, `approval`, `maxCalls`, `timeoutMs`, `contractDigest`. Qualquer outra dá "unsupported tool field; endpoints and secrets belong in Deployment Bindings". Máximo de 32 tools e 64 KiB; segredos são recusados. Portanto as `extensoes` do release **não cabem** dentro de `tools[]`: o adaptador as mantém em arquivo à parte | `runtime/engine/tools.mjs`, `normalizeTools` |
| Algoritmo de `contractDigest` | `sha256` do **JSON canônico** (chaves ordenadas, sem espaços) de `{id, name, version, parameters, result ?? null}`. **Não** cobre `description`, `effect`, `approval`, `maxCalls` nem `timeoutMs` | `tools.mjs` (`toolContractDigest`), `canonical.mjs` (`digestOf`, `canonicalJson`) |
| Nosso `contrato_digest` | `sha256` de `{nome, descricao, inputSchema}`. **Não é intercambiável** (campos diferentes; sem `id` nem `version`). O adaptador calcula o digest do desktop com os campos dele | `services/fontes.py`, `calcular_contrato_digest` |
| Subconjunto de JSON Schema | O desktop usa **lista permitida** de 15 palavras: `type`, `description`, `title`, `properties`, `required`, `additionalProperties` (só booleano, padrão `false`), `items`, `enum`, `const`, `minLength`, `maxLength`, `minimum`, `maximum`, `minItems`, `maxItems`; tipos `object`, `array`, `string`, `integer`, `number`, `boolean`, `null`; os argumentos de uma tool precisam ser `object`. O nosso é uma **lista de proibidas** (`$ref`, `$defs`, `anyOf`, `oneOf`, `allOf`, `pattern`). Um schema nosso pode trazer `format`, `default`, `examples`, `uniqueItems` etc., que o desktop recusa: o adaptador **projeta ou recusa** | `tools.mjs` (`normalizeToolSchema`), `schemas_tools.py` |
| Regra de aprovação | Tool `write` com `approval` diferente de `required` é inválida (o padrão de `write` é `required`; o de `read`, `none`) | `tools.mjs` |
| Executor mínimo | `GET /<id>/describe` devolve `{contract: "context-tool-executor.v1", tool: {id, version, contractDigest}}`; `POST /<id>/execute` recebe `contract`, `tool`, `version`, `contractDigest`, `arguments`, `callId`, `idempotencyKey` e `context`, e responde `{contract, ok: true, output}` ou `{ok: false}`. Exige `Authorization: Bearer` (comparação em tempo constante), recusa requisições com `Origin`, limite de 64 KiB e deduplica por `idempotencyKey`. São cerca de 50 linhas em Node; um executor em Python equivalente é direto, **não construído** | `examples/reference-tools/executor.mjs`, `docs/context-tools.md` |
| `trace_id` externo | O `traceRef` é **gerado pelo engine** e devolvido em `context.traceRef` (SDK Python incluso). Não achei entrada que aceite um id externo. O adaptador deve **registrar** o `traceRef` devolvido nos metadados do nosso trace (ligando-o ao `thread_id`), e não tentar impô-lo | `trace.mjs`, `sdk/python/context_client.py` |
| **Não feito** | Rodar `context.mjs validate` e o executor de referência (nada foi executado) | |
