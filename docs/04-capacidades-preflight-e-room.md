# Capacidades, preflight e room

Status: proposta. Responde a pergunta "o front consegue configurar o que impacta o runtime, e alguém garante, por consumer, que o chat vai funcionar quando for criado?". Complementa [01](01-modelo-de-dados.md) e [03](03-integracao-seif-ctx.md).

## 1. Fontes e limites

Lido: `README.md` e `TODO-AGENT-ROOM.DEMO.md` do `agent-room-demo`, `seif room --help` (e `say`, `join`, `listen`), `seif daemon status`, `seif init --help`, e o código do `seif room` em `seif-cli/internal/room/` (`room.go`, `agent.go`). O código-fonte do `agent-room-demo` (`src/room.ts`, `src/types.ts`) **não foi lido**; as relações com o demo vêm do README.

## 2. A resposta curta

Sim, o front pode configurar o que impacta o runtime, desde que o runtime seja **montado a partir da configuração no momento da criação do chat**:

1. O front edita equipes, agentes, objetivos, policy e capacidades. A API grava no banco e, para o texto, nos arquivos de `context/`.
2. Ao criar um chat, um **preflight** verifica se tudo o que aquele consumer exige existe e funciona. O resultado usa o mesmo vocabulário do SEIF: `READY`, `READY_WITH_UNKNOWNS`, `BLOCKED`.
3. Se for `READY`, o serviço compila o grafo (`builder_grafo`) a partir de um **snapshot** da configuração e inicia o chat.
4. Mudanças feitas depois valem para o **próximo** chat. Um chat em andamento mantém o snapshot com que nasceu. O digest do snapshot vai para o journal.

Não há hot reload de grafo. Ele não é necessário para o objetivo do front (montar um projeto e ver o efeito) e complica auditoria.

## 3. Capacidade: o contrato do que o consumer exige

Uma **capacidade** é algo que precisa existir no ambiente para o agente funcionar. É extensível por tipo, sem migration, porque a verificação é JSON validado por Pydantic.

**`capacidade`** (Fase 1b): `id` PK, `nome` UQ, `tipo` str(20) NN, `verificacao` JSON NN, `descricao` str.
**`agente_capacidade`** (N:N): `agente_id`, `capacidade_id`, `obrigatorio` bool NN. Obrigatória e ausente bloqueia o chat. Opcional e ausente degrada com aviso.

| `tipo` | Verificação | Como checar |
|---|---|---|
| `cli_verbo` | `{verbo: "relay claim"}` | Existe o verbo e ele responde. Para verbos `seif ctx`, **não usar `--help`** (ver issue #537); usar um comando de leitura. |
| `mcp_tool` | `{servidor: "seif", nome_tool: "relay_claim"}` | A tool aparece em `tools/list` do servidor. |
| `daemon_capability` | `{nome: "relay-watch", estado: "enabled"}` | `seif daemon status`. |
| `ctx_projeto` | `{caminho: "context", consumer: "assistant", objective: "answer"}` | `seif ctx resolve ... --json` devolve `status` diferente de erro. |
| `binario` | `{nome: "node", versao_min: "24"}` | Versão do binário resolvido (`$SEIF_NODE`). |
| `env` | `{nome: "SEIF_ENGINE_TOKEN"}` | Só presença. Nunca ler nem registrar o valor. |
| `engine` | `{}` (usa as referências da equipe) | Resolve `engine_url`, `workspace_id` e a credencial da equipe e executa uma leitura (`seif quota`); o resultado é só código de saída e camada do plano, nunca o token. `BLOCKED` se o agente tem tools engine-gated e a leitura falha com 401. |

```python
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field

class _V(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

class CliVerbo(_V):
    tipo: Literal["cli_verbo"] = "cli_verbo"
    verbo: str

class McpTool(_V):
    tipo: Literal["mcp_tool"] = "mcp_tool"
    servidor: Literal["seif", "seif-context"]
    nome_tool: str

class DaemonCapability(_V):
    tipo: Literal["daemon_capability"] = "daemon_capability"
    nome: str
    estado: Literal["enabled"] = "enabled"

Verificacao = Annotated[CliVerbo | McpTool | DaemonCapability, Field(discriminator="tipo")]
```

Estender é adicionar uma classe e um verificador. A tabela não muda.

### Resultado do preflight

| Status | Quando |
|---|---|
| `READY` | Todas as capacidades verificadas e presentes. |
| `READY_WITH_UNKNOWNS` | Nenhuma obrigatória ausente, mas alguma não pôde ser verificada (por exemplo, rede ou token indisponível). A lista de incógnitas é devolvida. |
| `BLOCKED` | Falta uma capacidade obrigatória. A resposta traz o motivo por capacidade, no estilo `REQUIRED_TOOL_UNAVAILABLE` do SEIF. |

O preflight não executa ações com efeito. Ele só observa.

### Capacidades dependem do adaptador escolhido

`ctx_projeto` e `binario node >= 24` só são exigidos quando o adaptador de contexto é `seif-ctx` (opcional; o padrão passou a ser `pasta`, decisão 78). Com `pasta` ou `desligado`, o preflight não os verifica. O mesmo vale para `seif-room` e `seif-journal`: a capacidade correspondente (`cli_verbo`, `daemon_capability`, `binario seif`) só entra se o adaptador estiver ligado.

### Verificações embutidas (além das capacidades)

Além das capacidades declaradas, todo preflight executa:

| Verificação | O que checa | Resultado se falhar |
|---|---|---|
| **Tools liberadas** | Toda tool efetiva do agente tem `liberacao='liberado'` e vem de servidor `liberado`. | `BLOCKED` (`TOOL_NAO_LIBERADA`) |
| **Invariantes** | Para cada invariante ativa da equipe que tenha `regras`, as tools efetivas satisfazem as regras (efeito máximo, ferramentas proibidas, aprovação exigida, somente liberadas). | `BLOCKED` (`INVARIANTE_VIOLADA`, com o código da invariante) |
| **Efeito classificado** | Nenhuma tool efetiva tem `efeito_classificado=false`. | `BLOCKED` |
| **Observabilidade** | Se o agente liga o Langfuse, as variáveis de ambiente das chaves existem (só presença). Se `LANGSMITH_TRACING` estiver ativo no ambiente, avisa: a LangChain enviaria traces a um serviço pago. | `READY_WITH_UNKNOWNS` (rastreamento desligado, aviso) |

Invariante sem `regras` fica "documentada, mas não executável": o preflight a lista como incógnita e não bloqueia. Requer aprimoramento: o catálogo de regras é pequeno e o mapeamento das invariantes importadas é manual.

### O que o front pode alterar sozinho e o que não pode

| Alvo | O front pode? | Observação |
|---|---|---|
| Banco (equipes, agentes, objetivos, policy, capacidades) | Sim | Via API. |
| Arquivos de `context/` | Sim, com guarda | A escrita usa o digest de `artefato_ref` como token de concorrência. Se o arquivo mudou fora do front, a escrita falha (o mesmo critério `FILE_CONFLICT` do engine do SEIF). |
| `.seif/` | **Não** | Só por verbos do `seif`. |
| Capacidades do daemon (`~/.seif/daemon.json`) | **Só pedir**, com confirmação explícita | É configuração do host inteiro, não do projeto, e "nunca viaja com `seif push`". O front mostra o estado e, se o usuário confirmar, executa `seif daemon enable <cap>`; o `disable` exige motivo (`--reason`). Cada mudança vai para o journal. |

## 4. Provedores de tool: CLI primeiro, MCP quando necessário

A integração não deve exigir MCP. O desenho é uma interface de provedor, com três implementações que produzem o mesmo objeto (`BaseTool` do LangChain):

| Provedor | Como executa | Quando |
|---|---|---|
| `cli` | `subprocess` de `seif <verbo> ... --json` | **Padrão.** Estruturado, sem servidor, sem adaptador. |
| `mcp` | `MCPAdapter` sobre `seif mcp serve` ou `seif ctx mcp` | Quando o agente deve descobrir tools por conta própria, ou quando só existe tool MCP. |
| `python` | Função local | Tools próprias do projeto. |

Cada `comando` declara `executor` (`cli`, `mcp` ou `python`) e, quando houver, `cli_verbo`. O grafo mistura provedores livremente: uma sequência `fluxo` pode começar numa tool de CLI, passar por uma tool MCP e terminar noutra de CLI, porque todas chegam ao LangGraph como `BaseTool`.

**Regra de paridade.** Se uma capacidade só existe como tool MCP (`executor = mcp` e `cli_verbo` nulo), o catálogo marca `mcp_only`. O front mostra essa marca, e cada caso vira um issue no repositório do `seif-cli` pedindo o verbo equivalente. Um levantamento automático por descrição das tools não foi conclusivo (43 de 54 descrições não citam um verbo de CLI), então a lista real exige conferência manual, tool a tool.

### Por que o provedor `cli` é o padrão para contexto

Medido nos testes de 03/12:

| | `seif ctx resolve ... --json` (CLI) | `context_resolve` (MCP) |
|---|---|---|
| Seleciona consumer e objective | Sim (`--consumer`, `--objective`) | **Não.** Só `query` e `profile` |
| Formato | JSON estruturado: `resolution.status`, `messages`, `materials`, `budget`, `expandable`, `unknowns` | Texto de relatório legível |
| Erro | `{"error":{"code":"UNKNOWN_CONSUMER"}}` com código de saída 2 | n/d |

Para o nó `resolver_contexto`, que precisa de `status` e de `messages` estruturadas, a CLI é a escolha. O MCP serve ao agente que consulta o contexto por iniciativa própria (`context_compass`, `context_find`).

### MCP de terceiros e o provedor

Servidores MCP cadastrados com `confianca='terceiro'` entram em quarentena. O provedor MCP **só constrói** tools com `liberacao='liberado'`. Importar um servidor cria as tools em quarentena, com efeito presumido `write`; liberar exige classificar o efeito antes (regra de serviço 9 de [01](01-modelo-de-dados.md)). Esse fluxo é o que torna seguro adicionar servidores de terceiros pela interface.

### Local-first: sem servidor

O motor (modelos, serviços, tools, policy, preflight, grafo) não importa o FastAPI. Ele roda como biblioteca, como CLI (`langchain-seif`) e como servidor MCP por stdio, sem processo HTTP. A API HTTP é uma entrada opcional, para o front e para outras aplicações. Quem usa a CLI trabalha sobre arquivos e banco locais, sem passar por servidor. MCP por HTTP só existe se o usuário o configurar.

## 5. Room: o chat como unidade

O `agent-room-demo` e o `seif room` resolvem o mesmo problema: uma sala compartilhada entre vários agentes e um humano, com endereçamento.

| Propriedade do demo | `seif room` | Nosso equivalente |
|---|---|---|
| Sala com broadcast | `seif room` (todos que fizeram `seif start`) | Um chat de equipe |
| Mensagem dirigida | `@id texto` | Endereçamento por consumer |
| Persistência | `~/.seif/relay/<workspace_id>/room/room.jsonl`, **file-first, daemon não exigido** | Log do chat |
| Receber | `seif room listen --timeout` (bloqueia até haver mensagem para você) | Nó de entrada do agente |
| Responder | `seif room say "@human ..."` | Nó de saída |
| Assinatura Ed25519 | `seif sign` / `provenance_sign` | Opcional: o usuário pode incluir como ferramenta do toolkit `seif`; não é adaptador |
| Detecção de loop | não encontrei verbo equivalente | `ModelCallLimitMiddleware` e um guarda de alternância no grafo |

Duas consequências para o desenho:

1. **O daemon deixa de ser requisito para chat.** `room listen` com `--timeout` funciona sobre arquivo. O `relay-watch` só economizaria polling no relay de handoffs e é opcional (capacidade `daemon_capability`, não obrigatória).
2. **Endereçamento não é privacidade.** No demo, mensagem privada não pode ser vista por outros agentes. No `seif room`, o log é um arquivo legível por quem tem acesso ao diretório; `@id` encaminha a mensagem, e eu não verifiquei se oculta. Isso importa: o contexto de cada agente deve vir do `resolve` do próprio consumer, e **não** do histórico bruto da sala. O histórico da sala é entrada do turno, filtrado por endereçamento, nunca fonte de contexto resolvido.

### Opções de transporte entre consumers

| Opção | Onde roda | Como funciona | Vantagens | Limites |
|---|---|---|---|---|
| **A. Nativo do LangGraph (padrão, adaptador `memoria`)** | Um processo | Cada consumer é um nó ou subgrafo de um `StateGraph`. A passagem de controle usa **handoff** (`Command(goto=..., update=..., graph=Command.PARENT)`) ou um supervisor; o estado compartilhado é persistido pelo checkpointer, e `interrupt` pausa para aprovação. Verificado no ambiente: `Command`, `Send`, `interrupt` e `RemoteGraph` existem em `langgraph 1.2.25`. | Sem infraestrutura; atômico com o checkpoint; tipado; testável com modelo falso. | Um processo só. O estado compartilhado pode carregar texto: nossa regra de passar **referências** é imposta por um esquema de estado reduzido na fronteira entre consumers (subgrafos com esquema próprio). |
| **B. `seif room` (adaptador `seif-room`)** | Processos diferentes, inclusive agentes de fora (Claude Code, Codex) | Log JSONL compartilhado, endereçamento por `@id`, presença, limite de saltos, `listen` com tempo limite. | Já existe; local, sem servidor; permite consumers externos. | Sem privacidade (o log é legível por todos); depende do `seif`; sem tipos. |
| **C. Caixa de correio em SQLite (adaptador próprio, futuro)** | Processos diferentes na mesma máquina | Tabela de mensagens com transação e `WAL`. | Tipada, transacional, sem SEIF. | Teria de ser construída; polling. |
| **D. `RemoteGraph` / LangGraph Server** | Processos em máquinas diferentes | Um grafo chama outro implantado em um servidor LangGraph. | Nativo do LangGraph. | Exige um servidor implantado; custo e licença não verificados; contraria o uso local sem servidor. |
| **E. Corretor de mensagens ou protocolo A2A** | Distribuído | Redis, NATS ou o protocolo agente-a-agente. | Escala. | Infraestrutura e escopo grandes; fora do plano. |

**Recomendação:** **A como padrão**, porque é o que o LangGraph foi feito para fazer (estado compartilhado, handoff, checkpoint e `interrupt` na mesma transação) e não exige infraestrutura. **B só quando os consumers rodam em processos diferentes** ou quando um agente externo precisa entrar na conversa; isso consta do ROADMAP e da S8 como um item próprio, com teste `@pytest.mark.seif`. C e D ficam como alternativas registradas; E fica fora.

### Papel do room e o chat do usuário

O chat que o usuário vê é do projeto (interface, endereçamento por consumer, histórico por consumer). O `seif room` é usado **por baixo dos panos** como transporte e log locais entre os consumers. Dois consumers interagem passando **referências** (não o texto resolvido) e cada um resolve o próprio contexto; o usuário pode falar com qualquer consumer (`@consumer`) e acompanhar a conversa entre eles.

### Resposta verificada no código do `seif room`

- **Endereçamento é roteamento, não privacidade.** O log `room.jsonl` é um arquivo único, lido por todos os participantes. `AddressedTo` decide apenas quais mensagens um membro vê em `unread`/`listen`. `Tail` e `ReadFrom` devolvem o log inteiro, sem filtro. Não há visibilidade por papel.
- **Proteção contra laço existe, no lado do `seif start`.** `hopTracker` conta saltos por cadeia de resposta (`chain_id`); o limite padrão é 6 (`SEIF_ROOM_MAX_AGENT_HOPS`); uma mensagem humana zera o contador; há um tempo limite para mensagens sem resposta (3 minutos). Isso vale para agentes iniciados com `seif start --client`. **Não verifiquei** se `seif room say` chamado de um processo Python aplica o mesmo limite, então o projeto deve ter a própria guarda (`ChainGuard`, Sprint S8).
- **Instantâneo com redação.** `seif room snapshot` grava um retrato imutável com varredura de segredos (linhas com segredo viram stubs).
- **Flags úteis para integração:** `say --as <id> --chain <id> --reply-to <id> --delegate --to <id>`, `join --as <id> --pid <pid> --client <nome>`, `listen --as <id> --timeout <s> --json`.

Consequência: a regra "o agente não vê mensagens privadas de outro" é **nossa**. O filtro de destinatário é aplicado antes de montar o prompt, e o contexto resolvido vem do consumer de cada agente.

## 6. Onde isso entra no roadmap

| Fase | Item |
|---|---|
| 1b | Tabelas `capacidade` e `agente_capacidade`; colunas `comando.executor` e `comando.cli_verbo`. |
| 3 | Interface de provedor (`cli`, `mcp`, `python`) e fábrica de `BaseTool`. |
| 3b | Verificadores de capacidade e a função `preflight(agente)`. |
| 4 | Criação de chat (`POST /api/chats`) com preflight, snapshot e `builder_grafo`; room como transporte; `SeifStore`. |
| 6 | Tela de equipe: tools, agentes, objetivos, policy, capacidades e estado do preflight. |
