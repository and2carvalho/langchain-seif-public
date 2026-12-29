# Toolkits, fontes e a sessão de composição

Status: análise e proposta (rodadas 8 e 9 do brainstorm). Na rodada 9 o dono aceitou o nome **Toolkit**, a renomeação de `servidor_mcp` para **`fonte`**, um banco **por projeto** e a fonte `cli` mínima junto à S5.1. Marcações: **Aceito**, **Proposta** (aguarda o dono) e **Em aberto**. Complementa [01](01-modelo-de-dados.md), [05](05-sprints.md) e [07](07-fontes-entrega-e-generalidade.md).

Objetivo: deixar claro o que cada arquivo de `fontes/seif/` faz hoje, como isso vira configuração do usuário no front completo, e preparar a estrutura para o usuário criar verticais próprias (por exemplo o Carimbo) a partir de uma sessão de composição.

## 1. Respostas às perguntas do dono

| Pergunta | Resposta curta |
|---|---|
| O front deve poder cadastrar novas integrações e toolkits? | **Sim.** É o centro da proposta: o usuário cadastra fontes, agrupa em toolkits e compõe uma equipe. O SEIF é o toolkit padrão, já presente. |
| Uma vertical nova deve gerar um HTML com a estrutura do catálogo e reusar o script de extração? | **Não.** O HTML é uma visão (o canvas) e o ponto de partida histórico da fonte `seif`. Fonte nova gera **dados** (manifesto); o canvas se desenha a partir do banco. Gerar HTML para extrair de volta é um desvio circular. |
| Os campos dos YAML devem virar configuração do usuário? | **Sim.** Cada arquivo corresponde a uma tela de formulário (seção 3). |
| O processo de carga deve alimentar o banco do usuário? | **Sim**, num banco **por projeto** (aceito). |
| Dá para criar toolkits que chamam clientes locais (como `gh`) dentro de um fluxo com o MCP do Carimbo e o SEIF? | **Sim**, com um tipo de fonte `cli` declarativo e uma lista permitida de binários do operador (seção 5). |
| Cada toolkit tem suas próprias policy, invariantes e capacidades, e a composição as respeita? | **Sim.** A composição **só estreita** (seção 6). |
| O que é a quarentena? | O estado inicial e de retorno de toda tool e servidor, até uma pessoa classificar e liberar (seção 4). |
| Dá para subdividir `catalogo-html.json`? | **Sim**, por categoria (seção 3). |
| Há um padrão compatível com LangChain e LangGraph? | Para **tools**, sim (`BaseTool` com esquema JSON; `tools/list` do MCP). Para **toolkits e governança**, não há padrão; o manifesto é nosso (seção 7). |

## 2. Vocabulário (Aceito: segue o ecossistema LangChain e LangGraph)

O dono pediu o nome que melhor se encaixa no ecossistema. Escolha:

| Termo | Significado | Equivalente no LangChain e no LangGraph |
|---|---|---|
| **Projeto** | A pasta de trabalho de **um cliente ou aplicação**: manifestos, `context/`, banco SQLite do estúdio e releases | *Application* do LangGraph: a pasta com `langgraph.json` (dependências, grafos, variáveis de ambiente), segundo a documentação "Application structure" |
| **Fonte** | De onde vêm tools: servidor MCP (`stdio` ou `http`), CLI local, funções Python | Conexão MCP ou integração de tool |
| **Toolkit** | Conjunto de tools de uma ou mais fontes, mais padrões de policy, invariantes e capacidades; expõe `get_tools()` | `BaseToolkit` de `langchain_core.tools` (verificado: método abstrato `get_tools`) |
| **Equipe** | Composição: toolkits, consumers, objetivos, adaptadores, vocabulário | Grafo multiagente: consumers como nós ou subgrafos, handoff por `Command` |
| **Release** | Versão **imutável** do projeto, com digest: é o que a aplicação do cliente carrega | Artefato implantável da aplicação |
| **Vertical** | Uma equipe com vocabulário próprio (por exemplo "Carimbo, Jornalista") | sem equivalente |

Por que **Toolkit** e não "módulo", "pacote" ou "extensão": `Toolkit` é o termo que a LangChain já usa para "um grupo de tools reunidas, com um método `get_tools()`". Nosso toolkit só devolve tools **liberadas**. Não usamos *skill*: nos Deep Agents, *skill* é uma pasta com `SKILL.md` (instruções carregadas sob demanda, padrão aberto "Agent Skills"), isto é, instrução e não tool. Os objetivos e o conhecimento de `context/` poderiam ser exportados como skills no futuro (backlog).

## 3. Cada arquivo de `fontes/seif/` e o que ele vira no front

| Arquivo | Natureza | Gerado por | Papel hoje | Tela no front (Proposta) |
|---|---|---|---|---|
| `fonte.yaml` | Metadado, curado | Pessoa | Identidade (`seif`), tipo (`cli+mcp-stdio`), confiança, executável, `env_refs` | **Cadastro da fonte** |
| `taxonomia.yaml` + `catalogo/*.json` | Árvore de dados, gerada | `extract_html_catalog.mjs` a partir de `seif-cli-grafo.html` | Taxonomia e nós do catálogo, separados por categoria; substituem o monólito | **Taxonomia e comandos** (editor) |
| `mcp-tools.json` | Instantâneo, gerado | `probe_mcp.py` (handshake JSON-RPC) | O contrato real do servidor: nome, descrição, `inputSchema`; alimenta `contrato_digest` | **Capturar e atualizar** (botão "sondar") |
| `efeitos.yaml` | Julgamento, curado | Pessoa | Classificações MCP e CLI com tipo, efeito, aprovação, motivo, revisor e data | **Classificação** |
| `cli_verbos.yaml` | Julgamento, curado | Pessoa | Tool MCP → verbo de CLI equivalente (`null` = só MCP) | **Equivalências** |

Observações:
- `efeitos.yaml` unificado substitui as listas separadas de MCP e CLI. Os padrões explícitos são MCP `read` e CLI `write`; uma classificação individual registra `tipo`, `nome`, `efeito`, `aprovacao`, `motivo`, `revisor` e `data`. Dados históricos sem autoria/data individual ficam com `revisor: legado` e `data: null`, sem inventar proveniência.
- Os arquivos curados são o que a revisão em pull request protege. O banco é o índice de execução, reconstruído por `sync_catalog`.
- **Fonte da verdade:** os arquivos do projeto. O front escreve nos arquivos (com guarda de digest) e então sincroniza o banco. Isso mantém a classificação revisável e portátil.

### Árvore de catálogo (S5.2b entregue)

Tamanho verificado: 275 KB, 10.087 linhas, 518 nós (462 comandos CLI e 56 tools MCP). Os nós ocupam 74% do arquivo; as flags e subfuncionalidades (`sub`) pesam só 13 KB, então a extensão vem sobretudo da indentação e das descrições. Proposta:

```
fontes/seif/
  fonte.yaml
  taxonomia.yaml            super-grupos, categorias e sub-grupos
  catalogo/<super>-<categoria>.json    um arquivo por categoria (20 arquivos)
  mcp-tools.json            contrato capturado pela sonda MCP
  efeitos.yaml              classificações de efeito/aprovação MCP e CLI
  cli_verbos.yaml           equivalência MCP -> verbo CLI
```

O script de extração grava essa árvore; `sync_catalog` lê a cópia do projeto. O monólito `catalogo-html.json` saiu do git, pois é derivado do HTML versionado. Projetos novos importam a árvore no banco; `langchain-seif projeto reconstruir` reconcilia o catálogo com os arquivos, mantendo IDs existentes e preservando equipes/toolkits. **Para fontes novas não há HTML:** o importador gravará essa mesma estrutura a partir do `tools/list` (MCP) ou da declaração (CLI), e o usuário poderá editar taxonomia e descrições no front.

## 4. Quarentena

Quarentena é o estado de "ainda não revisado". **Nega por padrão.**

```mermaid
stateDiagram-v2
    [*] --> quarentena: importada ou criada
    quarentena --> liberado: pessoa classifica o efeito\ne libera (token de operador)
    quarentena --> bloqueado: pessoa recusa
    liberado --> quarentena: contrato mudou\n(contrato_digest diferente)
    liberado --> quarentena: servidor sai de liberado
    bloqueado --> quarentena: pessoa reabre
```

| Dimensão | Valores | Quem define |
|---|---|---|
| `liberacao` | `quarentena`, `liberado`, `bloqueado` | Pessoa, com token de operador |
| `efeito` | `read`, `write` (presumido `write` enquanto não classificado) | Pessoa (anotações do servidor são só sugestão) |
| `efeito_classificado` | verdadeiro depois da revisão | Pessoa |
| `aprovacao` | `humana`, `nenhuma` (só para `write`) | Pessoa, com motivo |

Regras: só `liberado`, classificado, de servidor `liberado`, chega a um agente (registry e projeção). A **deriva** (`contrato_digest` diferente na sondagem) devolve a tool à quarentena. Uma tool nova no servidor entra em quarentena. Isso vale igual para servidores (`servidor_mcp.estado`), e se aplica a qualquer fonte nova.

## 5. Fontes locais por CLI (como `gh`) e por stdio (Proposta)

Um CLI não tem `tools/list`. Opções:

| Opção | Como funciona | Quando |
|---|---|---|
| **A. Fonte `cli` declarativa** | O manifesto lista, para um binário permitido, os comandos expostos como tools: verbo, argumentos tipados, efeito e aprovação. Cada comando vira uma `BaseTool` | CLIs conhecidos (`gh`, `git`) |
| **B. Embrulhar em um servidor MCP stdio próprio** | Quem escreve o servidor decide as tools; a fonte vira `mcp-stdio` | Fluxos complexos |
| **C. Descobrir por `--help`** | Extrair verbos do texto de ajuda | **Não recomendada:** o formato varia, e o `--help` já causou um incidente (seif-cli#537) |

Exemplo da opção A (ilustrativo, a revisar por uma pessoa):

| Comando | Efeito sugerido | Aprovação |
|---|---|---|
| `gh pr list`, `gh issue view` | `read` | n/a |
| `gh pr create`, `gh issue comment` | `write` | `humana` |
| `gh auth token`, `gh auth status --show-token` | **`bloqueado`**: revela segredo | n/a |

Exemplo ilustrativo do manifesto `fontes/gh/fonte.yaml` (opção A; não incluído em produção sem allowlist explícita do operador em `FONTES_COMANDOS_PERMITIDOS`):

```yaml
id: gh
tipo: cli
confianca: terceiro
binario: gh
args: []
flags_proibidas: ["--token", "--with-token", "--hostname"]
comandos:
  - nome: pr list
    nome_tool: gh_pr_list
    cli_verbo: pr list
    descricao: Lista pull requests de um repositório
    flags: "--json --state --limit"
    aceita_fim_opcoes: true
    args_schema:
      type: object
      properties:
        repo: { type: string, description: "Repositório (owner/repo)" }
        limit: { type: integer, description: "Máximo de itens" }
      required: [repo]
      additionalProperties: false
    efeito: read
    aprovacao: humana
    saida_nao_confiavel: true
```

Segurança (o mesmo risco do P0 e do P1 de [05](05-sprints.md), agora geral):
- **Binário e comando só de uma lista permitida do operador**, nunca de um campo livre da API. O front adiciona uma entrada **somente** com o token de operador e depois de mostrar o caminho exato e pedir confirmação.
- **Sem injeção de opções:** argumentos do modelo são posicionais; `-` inicial é recusado; flags só as declaradas; um conjunto proibido por fonte (por exemplo `--token`, `--engine-url`, `--hostname`).
- **Ambiente mínimo por fonte** (`env_refs` com nomes explícitos); credenciais que o binário lê de chaveiro (`gh` usa o do usuário) são herdadas pelo `HOME`, então a fonte nasce com `efeito` e `aprovacao` conservadores.
- `confianca='terceiro'` para qualquer fonte que não seja do SEIF, o que impede o token do engine de chegar a ela.

## 6. Composição e herança (Proposta)

Cada toolkit traz padrões; a equipe compõe. Regras de combinação:

| Item | Regra | Conflito |
|---|---|---|
| **Policy** | Só estreita: menor limite, `AND` das permissões | Nunca amplia; o preflight acusa se a equipe tentar |
| **Invariantes** | **União**: todas as dos toolkits e da equipe valem | Violação por qualquer tool efetiva bloqueia (`INVARIANTE_VIOLADA`) |
| **Capacidades** | União, avaliadas pelo adaptador escolhido | Capacidade ausente bloqueia |
| **Tools** | União das tools **liberadas** dos toolkits, menos exclusões, menos `substitui` | Duas tools ligadas por `substitui` não coexistem |
| **Adaptadores** | A equipe decide; o toolkit declara os que **exige** | Exigência não atendida bloqueia |
| **Vocabulário** | Equipe sobrepõe toolkit, que sobrepõe o padrão | Rótulo só muda a interface |

Exemplo: equipe "Carimbo, Jornalista" = toolkit `seif` (padrão) + toolkit `carimbo` (MCP http, 45 tools da `master`) + toolkit `gh` (CLI). A invariante "escrita exige aprovação humana", vinda do `carimbo`, vale também para as tools do `gh` e do `seif` nessa equipe, e bloqueia `ponderar` até que o dono o aceite explicitamente.

## 7. Padrões compatíveis com LangChain e LangGraph

| Camada | Padrão que usamos | Verificado |
|---|---|---|
| Contrato de tool | `StructuredTool` com `args_schema` (esquema JSON) | Sim, em `app/tools/*` |
| Troca com servidores | `tools/list` do MCP (`name`, `description`, `inputSchema`, `annotations`) | Sim, 56 + 8 do SEIF e 33 do Carimbo |
| Consumo pelo agente | `create_agent`, `ToolNode`, middleware (`HumanInTheLoopMiddleware`, `ToolCallLimitMiddleware`) | Sim, nomes no ambiente (`langchain 1.5.2`) |
| Composição entre consumers | `Command(goto=..., graph=Command.PARENT)` | Sim |
| **Manifesto de toolkit e governança (quarentena, efeito, invariantes)** | **Nosso**: superconjunto do `tools/list` com campos de governança | Não há padrão conhecido; o registro de servidores MCP e os "cartões de agente" do protocolo A2A **não foram verificados** |

O fluxo "execução e visão" é: o registry (`app/langchain_tools.py`) constrói `BaseTool` **somente** de tools liberadas (CLI, MCP ou Python), e a projeção (`app/services/projecao.py`) mostra `catalogo`, `ferramentas_do_consumer` (nunca quarentena) e `lacunas` (as `mcp_only`, a quarentena e as não classificadas). A fonte nova só precisa produzir o instantâneo; o resto do pipeline é o mesmo.

## 8. A jornada no front completo (Proposta)

```mermaid
flowchart TD
    A[Abrir ou criar projeto<br/>pasta + banco SQLite] --> B[Toolkit seif já presente]
    B --> C[Adicionar fonte<br/>MCP stdio/http, CLI local, Python]
    C --> D[Sondar ou declarar<br/>tools em quarentena]
    D --> E[Classificar efeito e aprovação<br/>liberar ou bloquear]
    E --> F[Agrupar em toolkit<br/>policy, invariantes, capacidades padrão]
    F --> G[Importar ou criar consumers e objetivos<br/>personas, regras, limites]
    G --> H[Compor a equipe<br/>toolkits, adaptadores, vocabulário]
    H --> I[Preflight]
    I -->|READY| J[Chat com os consumers]
    I -->|BLOCKED| E
    J --> K[Exportar pacote]
```

| Passo | API ou serviço hoje | Falta |
|---|---|---|
| Projeto | só um banco único (`seif_grafo.db`) | **Projeto** (pasta + banco), abrir e criar |
| Toolkit `seif` padrão | seed de `fontes/seif/` | Entidade **toolkit** |
| Adicionar fonte | `POST /api/servidores-mcp` (só MCP) | Fonte `cli` e `python`; lista permitida do operador; token |
| Sondar | `POST .../importar` | Corrigir o P0; erro padronizado |
| Classificar e liberar | `PATCH /api/comandos/{id}` com token | Gravar no `efeitos.yaml` com motivo e revisor; tela |
| Toolkit com padrões | — | Policy, invariantes e capacidades por toolkit |
| Consumers e objetivos | modelos e API da S5 | Importador de personas (S6) |
| Composição | `composicao.py` | Herança entre toolkits e equipe |
| Preflight, chat, pacote | S6 a S9 | Já planejados |

## 9. Mudanças de modelo propostas

| Mudança | Estado |
|---|---|
| Generalizar `servidor_mcp` para **`fonte`** (`tipo`: `mcp-stdio`, `mcp-http`, `cli`, `python`; `binario`; `config` JSON; `confianca`; `estado`) | **Aceito** (S5.1) |
| **Fonte `cli` declarativa mínima** | **Aceito** (S5.1) |
| **`toolkit`** (`nome`, `descricao`, `origem`, `policy_padrao`, `adaptadores_exigidos`), `toolkit_fonte`, `toolkit_invariante`, `toolkit_capacidade`, `equipe_toolkit` | Proposta (S5.2) |
| **`projeto`** como pasta de trabalho, **com um banco SQLite por projeto** | **Aceito** o banco por projeto; modelo na S5.2 |
| `efeitos.yaml` unificado, com `motivo`, `revisor`, `data` | Proposta (S5.2) |
| Taxonomia e catálogo em árvore de arquivos pequenos | Proposta (S5.2) |
| **Release** imutável e `carregar(release)` | Proposta (formato na S5.2; construção na S9) |

Como o `create_all` não altera tabelas, a mudança pede recriar o banco (já aceito para esta fase).

## 10. O projeto como unidade e a relação com o nexus

O dono pediu para rever como o `coord-ai-workstation` e o `seif-context-workstation` tratavam a store como nexus, sem importar a nomenclatura do SEIF, só entendendo a correlação e o encaixe com LangChain e LangGraph.

Verificado (leitura, ADR 008 e 010 do `seif-context-workstation`, e a estrutura de `coord-ai-workstation-nexus`): o nexus é uma **pasta de projeto declarativa** (`seif.yaml` com `projectKind: server`, mais `agents/`, `connections/*.yaml`, `knowledge/`, `plans/`, `tasks/`, `handoffs/`, `teams/`, `ports/`). As ideias que importam:
- Cada projeto tem **identidade, armazenamento, release e fronteira de autorização próprios** (ADR 008).
- **Compor é referenciar:** adicionar um projeto a outro "não concede autoridade, não publica e não fixa um build executável"; para publicar, o dono valida e **fixa um build verificado** (ADR 010).
- As conexões externas são **declarações** em arquivos (`connections/`), não código.
- Há **ambientes** (`development`, `production`).
- `plans/`, `tasks/` e `handoffs/` são governança do desenvolvimento humano e de agentes, **não** runtime.

| Ideia do nexus | O que levamos | Encaixe no LangChain e no LangGraph |
|---|---|---|
| Projeto com identidade, store, build e autorização próprios | **Projeto** (pasta + SQLite + releases); um por cliente | *Application* do LangGraph |
| `connections/*.yaml` | `fontes/<id>/fonte.yaml` | Conexões MCP e CLI |
| `agents/<id>/AGENT.md` | Consumers | Agentes (`create_agent`) ou subgrafos |
| Compor por referência, sem conceder autoridade | A equipe **referencia** toolkits; a liberação é separada e só `liberado` chega ao agente | `toolkit.get_tools()` filtrado |
| Build verificado e fixado | **Release** com digest | Versão fixada que a aplicação implanta |
| Ambientes | `desenvolvimento` e `producao` no release | `RunnableConfig` e variáveis de ambiente |
| `plans/`, `tasks/`, `handoffs/` | **Não levamos** | fora do runtime |

Nomes do SEIF (nexus, build, store) não entram: no nosso vocabulário são projeto, release e banco do projeto.

## 11. Release e a integração com a aplicação do cliente

O dono não quer um projeto único com vários toolkits de clientes diferentes. Quer **criar um projeto novo para cada cliente**, configurar os toolkits que ele precisa e deixar a aplicação do cliente integrar de forma simples, "de acordo com a estrutura do LangGraph, do LangChain e do Langfuse". Proposta:

- **O estúdio** (este produto) é onde se monta o projeto. **A aplicação do cliente** não precisa do estúdio, do banco nem da API: ela carrega um **release**.
- **Fonte da verdade:** os arquivos do projeto (manifestos, `context/`). O front escreve neles com guarda de digest e depois sincroniza o banco. O banco SQLite do projeto é o **índice do estúdio**, reconstruível. O **release** é o produto congelado dos arquivos, com digest.

Esboço do release (formato a definir na S5.2):

```
releases/<digest>/
  release.json       versão do formato, digest, projeto, equipe, fontes, toolkits, policy_digest,
                     adaptadores, observabilidade (provedor e NOMES de variáveis), ambientes
  fontes/<id>/       instantâneo e efeitos revisados; só tools liberadas
  context/           contexto dos consumers (adaptador de contexto escolhido)
  langgraph.json     (opcional) exportação no formato padrão do LangGraph
  graph.py           (opcional) expõe o grafo para o langgraph.json
```

Esboço da API de carga (**proposta, não implementada**), na biblioteca do motor:

```python
from langchain_seif.runtime import carregar

app = carregar("releases/sha256-ab12...", ambiente="producao")
grafo = app.grafo()                                   # LangGraph compilado
tools = app.toolkit("carimbo").get_tools()            # só tools liberadas (BaseToolkit)
cfg = app.config_de_execucao(thread_id="t1", user_id="u-pseudonimo")  # callbacks do Langfuse, tags, metadata
grafo.invoke({"messages": [("user", "...")]}, config=cfg)
```

Regras:
- O `carregar` **verifica o digest**, recusa o release se alguma tool não estiver `liberado`, e pode conferir a deriva dos contratos das fontes (`verificar_deriva()`).
- **Langfuse:** o release traz só os **nomes** das variáveis de ambiente; as chaves ficam com a aplicação do cliente. `config_de_execucao` devolve os callbacks, tags e metadados de [07](07-fontes-entrega-e-generalidade.md), seção 6.
- **`langgraph.json` + `graph.py` (arquivos de primeira classe):** o projeto gera e mantém esses arquivos (campos `graphs`, `dependencies`, `env`, conforme "Application structure"), regenerados a partir da equipe e dos toolkits. Guarda de digest: se alguém editou à mão, a regeneração recusa sobrescrever sem `--forcar`. O caminho principal continua sendo `langchain_seif.runtime.carregar(release)`. **Custo:** pela documentação oficial, `langgraph dev` pede `LANGSMITH_API_KEY` no `.env` e abre o Studio hospedado; a produção é o "LangSmith Agent Server". Nós **não usamos** esse caminho: o arquivo existe para compatibilidade e leitura, e a observabilidade é o Langfuse.
- **Aplicação do cliente que não é Python** (o front será React e TypeScript): o release é servido pela API ou pelo MCP do motor (S10), e não por importação.

## 12. Decisões e perguntas

Aceitas na rodada 9: nome **Toolkit**; `servidor_mcp` vira **`fonte`**; banco **por projeto**; fonte `cli` mínima na S5.1; arquivos do projeto como fonte da verdade, com o release como unidade de entrega à aplicação do cliente.

Respondidas depois: caminho principal é a **biblioteca** com `langgraph.json` de primeira classe (decisão 47); o release **não** é assinado (decisão 48); clientes não Python: forma A primeiro, serviço em análise com adaptador externo, sem runtime TypeScript (decisão 49).

Perguntas em aberto: nenhuma; ver as decisões em [06](06-handoff-avaliacao.md) (brainstorm selado em [`notepad/arquivo/Brainstorm-v2-selado.md`](../notepad/arquivo/Brainstorm-v2-selado.md)).

## 13. Entrega a clientes e adaptadores externos

**Princípio (dono):** Carimbo, leitor-processual e qualquer outro cliente são **exemplos de projeto**; nenhuma vertical entra neste repositório. O cliente fornece suas ferramentas como **fonte**, e devolvemos agentes, fluxos, policies e invariantes configuráveis em LangChain e LangGraph, com Langfuse.

| Forma | Estado |
|---|---|
| **A. Biblioteca Python** (`carregar(release)`) | Adotada primeiro |
| **B. Serviço (HTTP e MCP)** | Em análise; entra, se entrar, como adaptador externo |
| **C. Carregador TypeScript** | Fora do escopo por ora (LangChain.js e LangGraph.js existem, verificado) |

Outras ferramentas (um desktop, um serviço) integram por **adaptador externo**, fora deste repositório, pela porta `integracao` e pelas `extensoes` namespaced; o projeto continua sendo a fonte da verdade. Ver [09](09-adaptadores-de-integracao.md). As notas do mapa de campos para um consumidor desktop concreto estão em `notepad/adaptadores/`.

Cuidados que valem para qualquer forma de serviço: token por requisição repassado e nunca guardado; URL do upstream fixa; `saida_nao_confiavel` contra injeção de prompt; chaves do LLM e do Langfuse pertencem ao cliente; aprovações via `interrupt` do LangGraph.

## 14. Decisões da S5.2a (aceitas, decisão 56)

| Tema | Decisão | Motivo |
|---|---|---|
| Processos | Um processo serve um projeto; `/api/projeto` singular | "Um projeto por cliente"; sem banco global |
| Descoberta | Pelo diretório (`projeto.yaml`), como o git; `--projeto` e `LANGCHAIN_SEIF_PROJETO` sobrescrevem | Sem registro global para manter |
| Bancos | `.langchain-seif/projeto.sqlite` e `.langchain-seif/checkpoints.sqlite` | Ciclos de vida diferentes; checkpoints descartáveis |
| Toolkit `seif` | Instantâneo copiado em `fontes/seif/` | Projeto autocontido e determinístico; atualização explícita |
| Toolkit | Uma ou mais fontes mais filtro de categoria | A liberação já é por tool |
| Reconstruir o banco a partir dos arquivos | **Entregue na S5.2b** | `projeto reconstruir` reconcilia comandos SEIF da árvore e do instantâneo |
| Pacote e nome | O projeto passa a se chamar `langchain-seif` e `app/` vira `langchain_seif/` (decisão 57, S5.2a item 0) | É o repositório existente do dono; ver [11](11-renomeacao-e-repositorio.md) |
