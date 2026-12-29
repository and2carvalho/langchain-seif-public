# Roadmap — SEIF Grafo Hierárquico

> **Estado vigente pós-C3 — 2026-12-03:** a fonte CLI é `seif-cli` ac77c34 (#540): 390 entradas Cobra, 56 tools em `seif mcp serve` e 8 em `seif ctx mcp`. Recursos nativos incluem `ctx compile-store`, `ctx select`, `ctx expand`, `gov context-policy set` e `task context`. Issues #537/#538/#539 registram risco histórico, paridade e correção do mapeamento. O manifesto retém oito repositórios (`seif-cli`, `seif-engine`, `seif-log`, `seif-protocol`, `seif-schema`, `seif-protocol-contract`, `seif-core`, `seif-application` 0.7.0-rc.0); quatro repos privados estão arquivados (`seif-projection`, `seif-observability`, `seif-agent-runtime`, `seif-llm-core`), com projeção e formato de observação em `seif-application`. Camada 4 (`coord-ai-workstation`, `seif-context-workstation`) é referência histórica externa, fora do protocolo ativo.

Este documento define o plano de implementação para transformar o canvas HTML (`seif-cli-grafo.html`) em um projeto Python consumível por LangChain, LangGraph e servidores MCP (FastMCP), com foco em **factory de contexto**, **store SEIF** e **fluxos de tool call** para agentes.

---

## Visão Geral das Fases

| Fase | Objetivo | Entrega Principal |
|------|----------|-------------------|
| **Fase 1** | Fundação do projeto Python + banco de dados | Estrutura de pastas, modelos SQLAlchemy, migrations, seed inicial |
| **Fase 2** | API REST (FastAPI) | CRUD de equipes, categorias, sub-grupos, comandos e relações (arestas) |
| **Fase 3** | Integração LangChain | Schemas Pydantic tipados para comandos → `args_schema` de tools LangChain; tools MCP do SEIF carregadas por adaptador |
| **Fase 3b** | Contexto via SEIF ctx | Adaptador `resolver_contexto` (MCP `context_resolve` → `system_prompt`) e projeto SEIF ctx em `context/` |
| **Fase 4** | LangGraph | Grafo da equipe: agentes (consumers), policy como middleware, aprovação humana, relay para handoffs externos |
| **Fase 5** | Servidor MCP (FastMCP) | Expõe a orientação do grafo (categorias, relações, equipes) como tools MCP. A execução fica com os servidores `seif mcp serve` e `seif ctx mcp` |
| **Fase 6** | Frontend + Sidebar | Sidebar esquerda para navegar categorias, botão "Criar Equipe", integração com API |
| **Fase 7** | Exportação + Store SEIF | Export JSON do grafo, Build e release, referências ao store SEIF (`SeifStore`, journal) |

---

## Plano de sprints

O plano de execução detalhado (requisitos e critérios de aceitação por sprint) está em [`docs/05-sprints.md`](docs/05-sprints.md). Contexto para avaliação independente: [`docs/06-handoff-avaliacao.md`](docs/06-handoff-avaliacao.md). As fases abaixo continuam válidas como visão; as sprints são a ordem de trabalho.

| Sprint | Estado | Fases | Tema | Commits |
|---|---|---|---|---|
| S0 | feita | 1 (parcial) | Ambiente e higiene | dd9d5ce |
| S1 | feita | 1a | Banco: catálogo e equipe | dd9d5ce |
| S1.1 | feita | 1a (ajuste) | Correções da revisão e ajustes do brainstorm | dd9d5ce |
| S2 | feita | 1 (seed) | Seed e sincronização do catálogo | 365b587 |
| S2.1 | feita | 1 (ajuste) | Correções da revisão da S2 | fe5b089, 009aa25, 181f883 |
| S3 | feita | 2 | API REST do catálogo e das equipes | e6e3086, 1319a74, c21887a |
| S4 | feita | 3 | Provedores de tools e esquemas | b5a6d6b, b39edf3 |
| S5 | feita | 1b | Agentes, objetivos e capacidades | 4735d6a, a4b515a |
| S5.1 | feita | 1b (ajuste) | Segurança, fonte e fonte CLI mínima | e831271, 3b13b00 |
| S5.1.1 | feita | ajuste | Remover o adaptador de assinatura | 53c2600 |
| S5.3 | feita | ajuste | Contrato de execução da tool (três estados, `call_id`, retry, intenção) | fd56ba2, fd90a5b |
| S5.2a | feita | 1b | Projeto, banco por projeto e Toolkit (inclui S5.2a.1) | b14df4c, 3003ad5 |
| S5.2b | feita | 1b | Árvore de fontes, `efeitos.yaml` unificado, importação e reconstrução do catálogo | 235fc43, 57a2d80 |
| S5.2b.1 | feita | ajuste | Preservação das liberações na reconstrução | 57a2d80 |
| S5.2b.2 | feita | ajuste | Liberações em arquivo (`liberacoes.yaml`) e comandos obsoletos | 57a2d80 |
| S5.4 | feita | 3b | Porta `skills` (validador, adaptador `pasta`, tool e middleware) | 57a2d80 |
| S5.2c | feita | 1b | Composição com herança, `ReleaseManifest`, tipos de grafo, `langgraph.json`, JSON Schema | 57a2d80 |
| S5.2c.1 | feita | ajuste | Aceite local do operador para arquivos de segurança e correções da revisão | 57a2d80 |
| S6a | feita | 3b | Contexto por porta (`pasta`), preflight e escrita confinada | d880eb3 |
| S6b | feita | 3b | `seif-files` e adaptador `seif ctx` com importadores (opcionais) | 4774093, 2714b84 |
| S6b.1 | feita | ajuste | Congelar o contexto do adaptador no release | b05d647 |
| S6c | feita | 3b | Testes de contexto | 7dd5bbf |
| S6d | feita | ajuste | Atualização do seed (seif-cli `603f209`) e deriva de verbos CLI | f3229e4 |
| S6e | feita | 3b | Contrato do protocolo como dado e identidade `x-seif` (opcional) | df80e56 |
| S7a | feita | 4a | Agente executável, policy como middleware e observabilidade | 4125333 |
| S7a.1 | feita | ajuste | Correções da revisão da S7a | cb4f6d4, 32e738b |
| S7b | feita | 4a | Rotina, perfil de papel e fluxo de ancoragem | 6fad688 |
| S7b.1 | feita | ajuste | Ajustes da revisão da S7b | 02c0ad3 |
| S8a | feita | 4b | Chats, checkpointer do projeto, consumers em interação (sem SEIF) | 12019c7 |
| S8a.1 | feita | ajuste | Revisão dos efeitos da semente, preflight de contexto, saneamento da auditoria | e1d9ba3, e7829a6 |
| S8b | feita | 4b | Adaptadores SEIF: room, journal e store (opcional) | 2163591 |
| S8c | feita | 4b | Skills do Langfuse e decisão `fixo` ou `rotulo` | 1708a9a, 4335669 |
| S8d | feita | ajuste | Ajustes da revisão da S8 | f64d6dc |
| S9a | feita | 6 e 7 | Release e `carregar` (biblioteca) | 50014db |
| S9b | feita | 6 | API de consumo, autenticação por papel e telas por API | dfac861 |
| S9c | feita | 6 | Porta `integracao` e extensões | 8a0a8ee |
| S9d | feita | ajuste | Âncora de confiança do release e ajustes da revisão | f20e170 |
| S10 | feita | 5 e fechamento | FastMCP de orientação e governança, CLI sem HTTP e paridade | 2714b84 |
| S10.1 | feita | ajuste | MCP por HTTP com autenticação e política em `executar_comando` | f9ef6e1, 926140f |
| S11 | em andamento | prova | O primeiro projeto do dono, sem alterar o framework | 536342d (roteiro do framework) |
| S13a | feita | publicação | Preparação do código e das docs para o repositório público | 8b534a4, d5dbe75 |
| S13b | planejada | publicação | Estrutura nexus, docs (lite) e membros | — |
| S13c | planejada | publicação | Reescrita do histórico, varredura e visibilidade (só com confirmação) | — |
| S6d.1 | feita | ajuste | Pin do seif-cli em `b19f63f`, leitura de `effect` e auditoria dos verbos `compose` e `context` | 2f4f6c0 |
| S14a | feita | 7 | Registro de execução (`execucao.json`) | b9ca42f, 423bd73 |
| S14b | feita | 7 | Grafo de recursos neutro (`projeto grafo --json`) | a3741da |
| S15a | feita | 3b | Espacial euclidiano: posição do recurso (E1) e seletor nativo opcional (E2) | 5392953 |
| S16 | feita | 3b | Composição (`compose plan`): exportar, verificar e referenciar o pod | 66823e1 |
| S14c | feita | 7 | Descritor de projeto neutro (`projeto descrever`) | 8d43023 |
| S15a.1 | feita | ajuste | Espaço e nexus no seletor, limites do engine | 22ff2b5 |
| S6d.2 | em andamento | ajuste | Deriva contra o commit do pin (`git show`) e classe `engine` como informação entregues (`5e7140a`); falta bump de `docs/seed-seif/fonte.yaml` (`b19f63f` → `c5ff9ca`) e auditoria de `inspect`/`pod` em `docs/seed-seif/` | 5e7140a |
| S15a.2 | feita | 3b | Paridade do seletor espacial com o engine (peso padrão 1, falha neutra com evidência) | 478d0aa |
| S17 | em andamento | 7 | Contrato de leitura do release e prefixos `langchain-seif.*` (`a0e2b2e`), token do operador `0600` S17.1 (`06f4cde`), `integridade_interna` (`08424dd`) e F1 ids/unknowns (`ba85fc5`) entregues; falta alinhamento completo de estados epistêmicos e `basis` do `seif.inspect.v2` em `grafo_recursos` e `execucao` | a0e2b2e, 06f4cde, 08424dd, ba85fc5 |
| S18 | feita | 7 | Projeto composto: `membros.yaml`, release composto, token por projeto | a0e2b2e |
| S19 | feita | 7 | `projeto novo --de <modelo>` (presets só no front) | 2d14b42 |
| S20 | feita | 7 | Destinos de execução e adaptadores de runtime (Trinity, OpenBot, n8n) | d09b74c |
| S21 | feita | 7 | Importadores de formato estrangeiro (`context-project.v1`, pacote OpenBot) | 4f50973 |
| S22 | feita | 7 | Aprovações de escrita (identidade de aprovador, fluxo e API) | 5097618, b470fa8, e13ab9a, 9e4c891 |
| S15b | em espera | 3b | Porta `seletor` para métodos externos (E3) | — |
| S12 | em espera | futuro | Grafo de evidência e recuperação (roadmap futuro; decisão 69) | — |

**Estados:** `feita` (revisada **e commitada**), `em andamento`, `planejada` (próxima na fila) e `em espera` (aguarda decisão); S15b e S12 estão em espera.

---

## Decisões da rodada 2 do brainstorm (`notepad/arquivo/Brainstorm-v1-selado.md`; brainstorms v2 e v3 selados em `notepad/arquivo/`; sem perguntas abertas)

| Item | Estado | Sprints |
|---|---|---|
| MCP de terceiros em quarentena; classificar o efeito e liberar | Proposto para implementação | S1.1, S2, S4, S5, S9 |
| Observabilidade por agente com Langfuse (sem LangSmith) e metadados | Proposto para implementação | S5, S7 |
| Invariantes executáveis no preflight (básico) | Proposto para implementação | S5, S6 |
| Núcleo sem servidor; CLI e MCP por stdio como padrão; HTTP opcional | Proposto para implementação | regra transversal, S10 |
| Consumers interagindo; usuário endereça e acompanha | Proposto para implementação | S8, S9 |
| Pacote de equipe exportável e API de consumo | Proposto para implementação | S9 |
| Vocabulário por vertical (mapa de rótulos) | Proposto para implementação (básico) | S1.1, S9 |
| Fábrica híbrida: motor executa e exporta, sem scaffold por padrão | Proposta do assistente, aguardando aceite | S9, S10 |
| Manifesto de fonte (`fontes/<id>/`) e `contrato_digest` com deriva que devolve a tool à quarentena | Proposta, aguardando aceite | S4, S9 |
| Tools de governança para terceiros, sem poder de liberar ou aprovar | Proposta, aguardando aceite | S10 |
| Langfuse com `session_id` = `thread_id`, `user_id` pseudônimo e eventos | Proposta, aguardando aceite | S7 |
| Prova de generalidade com uma segunda instância (S11) | **Aceita**; tema proposto: Carimbo (aguarda aceite) | S11 |
| Transporte entre consumers: `memoria` (nativo do LangGraph) por padrão; `seif-room` só entre processos diferentes | **Aceito** | S8 |
| Efeito com `aprovacao` (`humana`/`nenhuma`) e `saida_nao_confiavel`; anotações MCP só como proposta | **Aceito** (a S4 recria o banco) | S4, S5 |
| Fluxo guiado de importação de projeto existente (reaproveita `seif ctx migration scan/plan`) | Proposta | S6, S9 |
| Toolkit, fonte e projeto: um projeto por cliente; o front cadastra fontes, agrupa em toolkits e compõe a equipe; composição só estreita | **Aceito** (nome Toolkit, `fonte`, banco por projeto); modelo de toolkit na S5.2 | S5.1, S5.2, S9 |
| Release imutável e `carregar(release)` como integração da aplicação do cliente com LangGraph, LangChain e Langfuse | Proposta | S5.2, S9, S11 |
| Catálogo dividido por categoria; `efeitos.yaml` unificado | Proposta | S5.2 |
| Projeção do catálogo como perspectiva de contexto (`catalogo`, `ferramentas_do_consumer`, `lacunas`) | Proposta | S5, S10 |
| S11 com a fonte do Carimbo da `master` (45 tools, com economia) e testes numa instância local | Proposta | S11 |
| Adaptadores substituíveis para tudo que depende do SEIF (contexto, auditoria, transporte), com o SEIF como padrão | Decisão do dono | S5, S6, S8, S9, S11 |
| Ativos do `seif-cli` entram só como proveniência (`x-seif`); S12 lê e propõe links; pods no backlog; seed com pin do seif-cli e deriva de verbos (S6d antes da S11) | Decisão do dono (92) | S6d, S11, S12 |
| Laboratório de treino é consumidor externo; depois da S11 pode virar projeto gerado; release sintético de exemplo é nosso | Decisão do dono (92) | S11 |
| Protocolo SEIF opcional: comportamentos integrados quando o SEIF está presente; nossos digests não mudam; contrato do protocolo como dado (`protocolo.yaml`) | Decisão do dono (93) | S6e |
| Publicar o framework: desenho B (nexus, docs lite privado, repositório público), histórico limpo no mesmo repositório, docs públicas em português, seed mínimo (o real é gerado), nexus sem remoto git | Decisão do dono (95) | S13a, S13b, S13c |
| Laboratório de treino, composição e espaço: `execucao.json`, grafo de recursos neutro, espacial como dica de ordenação (nunca autoridade), pod só como referência | Decisão do dono (97) | S6d.1, S14a, S14b, S15a, S16 |
| Portfólio e projetos compostos por referência (digest), presets só no front, destinos de execução como adaptadores, inspeção alinhada ao `seif.inspect.v2` | Decisão do dono (98) | S17, S18, S19, S20, S21 |
| Eject para código LangChain puro; scaffold; serviço hospedado; multi-inquilino; modelo de negócio | Backlog ou adiado | — |

---

## Fase 1 — Fundação (Semanas 1–2)

### Objetivo
Estabelecer a base do projeto Python com persistência e modelos de domínio que reflitam a hierarquia do grafo: Super-grupo → Categoria → Sub-grupo → Comando/Tool → Flag/Subfuncionalidade.

### Tarefas
- [ X ] Criar estrutura de pastas do projeto (`app/`, `static/`, `tests/`, `scripts/`)
- [ X ] Criar `pyproject.toml` com dependências (FastAPI, SQLAlchemy, Pydantic v2, LangChain Core, LangGraph, FastMCP, Uvicorn)
- [ X ] **Fase 1a.** Implementar modelos SQLAlchemy (ver `docs/01-modelo-de-dados.md`): `Categoria`, `SubGrupo`, `Comando`, `Relacao` (tipos `fluxo`, `contem`, `depende`, `complementa`, `substitui`), `Equipe`, `GrupoPersonalizado` e as tabelas de associação `equipe_comando` e `grupo_comando`
- [ X ] **Fase 1b** (após a Fase 3): `AgenteClasse`, `Objetivo`, `ObjetivoComando`, `ArtefatoRef`, `BuildRef`, `Capacidade`, `AgenteCapacidade`, `Invariante`, `equipe_invariante` (S5)
- [ X ] Criar tabelas com `Base.metadata.create_all(engine)` até o modelo estabilizar (sem Alembic por enquanto)
- [ ] **S1.1.** Corrigir `back_populates` de `GrupoPersonalizado.comandos`; `CONTEM` sem acento; `CHECK`s de `efeito`, `executor`, `liberacao`, `super_grupo` e faixas; tabela `servidor_mcp` e colunas `servidor_mcp_id`, `liberacao`, `efeito_classificado` em `comando`; `equipe.vocabulario`; `criar_engine(url)` compartilhada pelos testes; testes de cascata e de `CHECK`
- [ X ] Configurar SQLite como banco padrão (arquivo `seif_grafo.db`)
- [ X ] Criar script de seed com os dados do `seif-cli-grafo.html` e do `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md` (categorias CLI e MCP, comandos, flags, subfuncionalidades) e as tools reais de `seif mcp serve` (54) e `seif ctx mcp` (8), com `nome_tool` e `servidor`- [ X ] Criar `app/database.py` com sessão e engine
- [ ] **S2.1.** Sonda MCP com handshake (54 + 8 tools, sem token); `servidor_mcp` semeada e ligada por `servidor_mcp_id`; liberação explícita das tools do `seif`; revisão de `seed/efeitos.yaml` (tools de autoridade são `write`); `cli_verbo` pelo caminho mais longo e `seed/cli_verbos.yaml`; `nome_tool` dos comandos CLI
- [ X ] Escrever testes unitários básicos de modelo (CRUD de equipe e categoria, e `equipe_comando`), em banco `sqlite://` (memória)

### Critérios de Aceitação
- `python -m langchain_seif.main` inicia o servidor sem erros
- Banco SQLite é criado automaticamente ao iniciar
- Seed popula pelo menos as 13 categorias CLI e 7 categorias MCP
- Consultas SQL retornam comandos e relações corretamente

---

## Fase 2 — API REST com FastAPI (Semanas 2–3)

### Objetivo
Expor endpoints REST para gerenciar perfis, categorias, sub-grupos, comandos e relações, permitindo que o frontend e o LangGraph consultem o grafo.

### Tarefas
- [ X ] Implementar `app/api.py` com routers:
  - [ X ] `POST /api/equipes` — criar equipe (Passo 1)
  - [ X ] `GET /api/equipes` — listar equipes
  - [ X ] `POST /api/categorias` — criar categoria
  - [ X ] `GET /api/categorias` — listar categorias (filtrar por `super_grupo`)
  - [ X ] `POST /api/subgrupos` — criar sub-grupo dentro de uma categoria
  - [ X ] `GET /api/subgrupos` — listar sub-grupos
  - [ X ] `POST /api/comandos` — criar comando/tool (nome, descrição, flags, tipo, pago, esqueleto, etc.)
  - [ X ] `GET /api/comandos` — listar comandos (filtrar por categoria/sub-grupo)
  - [ X ] `GET /api/comandos/{id}/langchain-tool` — retornar schema tipado LangChain (S4)
  - [ X ] `POST /api/relacoes` — criar aresta entre dois comandos
  - [ X ] `GET /api/relacoes` — listar todas as arestas
  - [ X ] `POST /api/grupos` — criar grupo personalizado (ex: "Seif Guru")
  - [ X ] `GET /api/grupos` — listar grupos personalizados
- [ X ] Adicionar validação com Pydantic schemas (`app/schemas.py`)
- [ X ] Adicionar tratamento de erros (404, 409, 422)
- [ X ] Documentação automática via Swagger UI (`/docs`) e ReDoc (`/redoc`)

### Critérios de Aceitação
- É possível criar uma equipe via `POST /api/equipes`
- É possível associar comandos do catálogo a essa equipe
- O endpoint `/api/comandos/{id}/langchain-tool` retorna um JSON com `name`, `description`, `args_schema`
- Swagger UI acessível em `http://localhost:8000/docs`

---

**S5.1 entregue (P0, P1, `fonte` e CLI declarativa fechados):** `servidor_mcp` renomeada para `fonte` (`tipo`, `binario`, `config`, `/api/fontes`, banco recriado e ressemeado); `POST /api/fontes` e `/importar` exigem `X-Operator-Token`; comandos `mcp-stdio` e `cli` passam por `FONTES_COMANDOS_PERMITIDOS`; `POST /api/fontes` força `confianca='terceiro'`, `estado='quarentena'` e `env_refs=[]` (`env_refs` só alterado via `PATCH` com token e bloqueando variáveis do sistema/`Settings`); falhas de importação retornam `502` padronizado; `CliToolProvider` suporta binário por fonte, ambiente isolado para terceiros, esquemas JSON planos, bloqueio de `-` inicial em `input`, flags estritamente declaradas com `FLAGS_PROIBIDAS_POR_FONTE`, derivação de verbos de escrita do catálogo (`verbos_escrita_do_catalogo`) e fonte `cli` declarativa mínima via `fontes/<id>/fonte.yaml`.

**Revisão da S4 e da S5 (histórico; P0 e P1 corrigidos na S5.1):** sem token, cadastrar e importar um servidor MCP `stdio` executa comando arbitrário no host e repassa segredos; o provedor CLI aceita opções vindas do modelo (`--engine-url`), o que permitiria enviar o token do engine a outro servidor. Ver `docs/05-sprints.md`.

**Revisão da S3.2 (validada; ajustes pequenos antes da S4):** forçar `confianca='terceiro'` no `POST` de servidor (hoje um servidor cadastrado como `proprio` receberia o token do engine); corrigir o teste de `nome_tool` que falha após a atualização do catálogo; usar `contar_*` para `total`.

**Revisão da S3.1 (histórico):** a liberação ainda é contornável por `PUT` e `POST` sem token; `engine_url`, `workspace_id` e `token_ref` não são gravados; ajustes em `resolver_credencial` e `security.py`. Ver `docs/05-sprints.md`.

**Revisão da S3 (histórico; os P0 foram corrigidos):** a API não persiste com o `get_db` real (falta `commit`; os testes escondem isso com uma sessão compartilhada); `static/` fora do git quebra `import app.main` numa cópia limpa; faltam as referências de engine por equipe e os endpoints de servidores MCP e de liberação com a regra 9. Ver `docs/05-sprints.md`.

---

## Fase 3 — Integração LangChain (Semanas 3–4)

### Objetivo
Transformar cada comando do banco em uma **tool tipada** que o LangChain possa usar, seguindo o contrato esperado (`name`, `description`, `args_schema`, função executável).

### Tarefas
- [ X ] Implementar `make_langchain_tool_schema()` em `app/schemas.py` — gera Pydantic model dinamicamente baseado nos flags/subfuncionalidades do comando (implementado como `make_args_schema()` em `app/schemas_tools.py`)
- [ X ] Implementar `langchain_tool_from_comando()` — retorna dicionário com `name`, `description`, `args_schema`
- [ X ] Criar `app/langchain_tools.py` — registry de tools carregadas do banco
- [ X ] Mapear campos do comando para parâmetros da tool:
  - `input` (string obrigatório): argumentos para o comando
  - `flags` (string, padrão `""`): flags específicas. Evitar `str | None`: o Pydantic gera `anyOf`, que o contrato de tool do SEIF recusa
- [ ] Suporte a tipos de retorno: texto puro, JSON, ou structurado
- [ X ] Testar instanciação de uma `LangChain Tool` (ou `@tool` decorator) a partir de um comando do banco
- [ X ] Respeitar o subconjunto de JSON Schema do SEIF (sem `$ref`, uniões nem `pattern`) nos `args_schema` gerados; ver `docs/03-integracao-seif-ctx.md`, seção 9
- [ X ] Para tools MCP (`servidor` preenchido), usar o `inputSchema` do próprio servidor e não gerar esquema a partir do banco
- [ X ] Interface de provedor de tools (`cli`, `mcp`, `python`) e fábrica de `BaseTool` por `comando.executor`; **CLI é o padrão** (`seif <verbo> --json`). Cadeias podem misturar provedores (`docs/04`, seção 4)
- [ X ] Provedor MCP com `langchain.mcp.MCPAdapter` (extra `langchain[mcp]`); passar `env` explícito ao servidor stdio (`SEIF_NODE`, `PATH`, `HOME`), senão a conexão fecha (Spike 1, feito)
- [ X ] Marcar `mcp_only` no catálogo (`executor = mcp` e `cli_verbo` nulo) e abrir issue no `seif-cli` para cada caso (Spike 6)
- [ X ] Importar servidor MCP de terceiros: tools em `quarentena`, efeito presumido `write`, `efeito_classificado=false`; só tools `liberado` chegam ao registry (S4)

### Critérios de Aceitação
- Dado um comando `seif sign <file>`, o sistema gera um schema LangChain com campos `input` e `flags`
- É possível instanciar uma `BaseTool` do LangChain a partir de qualquer comando do banco
- As descrições das tools refletem o campo `descricao` do banco (máximo 300 caracteres para subfuncionalidades)

---

## Fase 3b — Contexto via SEIF ctx (Semana 4)

### Objetivo
Obter o contexto de cada turno do SEIF ctx, sem reimplementar seleção, orçamento ou validade. Detalhes em `docs/03-integracao-seif-ctx.md`.

### Tarefas
- [ ] Criar o projeto SEIF ctx em `context/` (`seif ctx init` **fora** do repositório primeiro, em `/tmp`; o comando executa o init mesmo com `--help` e sobrescreve `.gitignore`)
- [ ] Exportar `SEIF_NODE` apontando para o Node 24 do nvm (o `seif` o busca em `$SEIF_NODE`, `~/.seif/runtime/node`, `PATH`)
- [ ] Implementar a interface `resolver_contexto(consumer, objective, input)` com a implementação do Estágio A: `seif ctx resolve ... --json` (a CLI seleciona consumer e objective e devolve JSON; o `context_resolve` do MCP não)
- [ ] Mapear `status` (`RESOLVED`, `RESOLVED_WITH_UNKNOWNS`, `BLOCKED`) para o roteamento do grafo
- [ ] Implementar a tool `expandir(ref)` para o frontier (`expandable`)
- [ ] Verificadores de capacidade (`cli_verbo`, `mcp_tool`, `daemon_capability`, `ctx_projeto`, `binario`, `env`) e `preflight(agente)` com resultado `READY`, `READY_WITH_UNKNOWNS` ou `BLOCKED` (`docs/04`)
- [ ] Nunca usar `--help` em verbos `seif ctx` como teste (issue seif-cli#537)
- [ ] Invariantes: importar de um registro (somente leitura), regras tipadas e checagem no preflight (S5 e S6; básico, requer aprimoramento)

### Critérios de Aceitação
- `resolver_contexto` devolve `messages` utilizáveis como `system_prompt` de `create_agent`
- Um contexto `BLOCKED` não chega ao agente
- Trocar a implementação (MCP por HTTP) não exige mudar o grafo

---

## Fase 4 — LangGraph (Semanas 4–5)

### Objetivo
Criar o **grafo de uma equipe**: cada classe de agente é um nó (ou subgrafo), a policy vira middleware do LangChain, e as relações `fluxo` e `depende` do catálogo viram arestas e pré-condições. Relações `complementa` e `substitui` são metadados de composição.

### Tarefas
- [ ] Definir `GrafoState` (TypedDict): `messages`, `equipe_id`, `objective`, `inputs`, `context_ref`, `trace_ref`, `unknowns`, `proximo_comando`. Passar **referências** entre agentes, nunca o texto resolvido
- [ ] Implementar `builder_grafo(equipe_id)` em `app/graph.py`:
  - Carrega as tools da equipe via LangChain, filtradas por `objetivo_comando` (include/exclude)
  - Traduz a policy em `ModelCallLimitMiddleware`, `ToolCallLimitMiddleware` e `HumanInTheLoopMiddleware` (tools com `efeito = write`)
  - Cria `ToolNode` com as tools
  - Define nós: `agente` (decide próxima tool), `tools` (executa)
  - Define arestas com base nas `Relacao` do banco (`fluxo` e `depende`); `substitui` impede oferecer os dois comandos no mesmo objetivo
- [ ] Implementar nó `agente` que usa um LLM (ex: `ChatOpenAI` apontando para Ollama local) para decidir qual comando chamar
- [ ] Implementar nó `tools` que executa a tool selecionada e retorna resultado para o state
- [ ] Suporte a compilação e execução do grafo (`app.invoke()` / `app.stream()`)
- [ ] Checkpointer SQLite (`langgraph-checkpoint-sqlite`) para o estado da thread
- [ ] `SeifStore(BaseStore)` sobre a memória do SEIF (decisão do dono: entra nesta fase). Primeiro validar se `memory_query` e `gov memory` suportam namespace; se não, registrar issue e usar o SQLite como `BaseStore` temporário
- [ ] Criação de chat: `POST /api/chats` executa o preflight, congela um snapshot (banco + digests de `context/`), compila o grafo e abre o room; o digest do snapshot vai ao journal
- [ ] Room como transporte: `seif room listen --as <id> --timeout` para entrada e `seif room say --as <id> --chain <id>` para saída; filtrar mensagens por endereçamento antes de montar o prompt. O endereçamento do room é só roteamento; o log é legível por todos (verificado no código)
- [ ] `ChainGuard` em Python: limite de saltos por cadeia (padrão 6, igual ao `seif start`), zerado por mensagem humana. Não está verificado que `seif room say` externo aplica o limite
- [ ] Modo `rotina` (cadeia determinística por `fluxo`) e `Objetivo.modo`; mapeamento saída→entrada entre passos requer aprimoramento
- [ ] Handoff externo com `seif relay` (CLI); retomada por `seif relay poll`, ou por evento do daemon (`relay-watch`) quando a capacidade estiver habilitada. O daemon é opcional
- [ ] Auditoria do turno com `seif gov journal append` e `log_append`
- [ ] Observabilidade por agente: `config_de_execucao` com callbacks (Langfuse, opcional), `tags` e `metadata` com equipe, consumer, objetivo, `policy_digest` e `snapshot_digest`; sem segredos (S7)
- [ ] Consumers em interação: delegação por referências, endereçamento `@consumer`, histórico por consumer (S8)
- [ ] Transporte `seif-room` **apenas entre processos diferentes** (item próprio, teste `@pytest.mark.seif`); padrão `memoria` com handoff do LangGraph (`Command`) (S8)
- [ ] Importador de projeto existente: inventário (`seif ctx migration scan`) e propostas de consumers, políticas e fontes (S6); fluxo guiado no front (S9)
- [ ] Testes de fluxo: dada uma equipe, o agente consegue navegar de `seif init` → `seif key generate` → `seif sign`

### Critérios de Aceitação
- O grafo compila sem erros para uma equipe existente
- Duplo clique no canvas (via API) dispara transição de nó no LangGraph
- Resultado de uma tool é injetado no state para a próxima decisão
- Exemplo de fluxo funcional: `init` → `key generate` → `sign`

---

## Fase 5 — Servidor MCP (FastMCP) (Semanas 5–6)

### Objetivo
Expor a **orientação do grafo** como tools MCP (categorias, relações, equipes, esquemas) para clientes MCP. A execução de comandos não se duplica: `seif mcp serve` e `seif ctx mcp` já são os servidores MCP do SEIF, e o `executar_comando` daqui apenas delega a eles.

### Tarefas
- [ ] Implementar `app/mcp_server.py` com FastMCP
- [ ] Tool `listar_categorias()` — retorna categorias (filtro opcional por equipe)
- [ ] Tool `listar_comandos_da_categoria(categoria_id)` — retorna comandos como tools disponíveis
- [ ] Tool `executar_comando(comando_id, input, flags)` — delega à tool MCP correspondente (`nome_tool` e `servidor`) ou ao binário `seif` por `subprocess`
- [ ] Tool `listar_relacoes()` — retorna arestas do grafo para fluxos de tool call
- [ ] Tool `obter_schema_langchain(comando_id)` — retorna o schema tipado para um comando
- [ ] Configurar transporte: stdio (padrão) e Streamable HTTP (`--http`, só se o usuário configurar)
- [ ] CLI `langchain-seif` (`preflight`, `chat`, `export`, `import`, `mcp serve`) que funciona sem servidor HTTP (S10)
- [ ] Testar conexão de um cliente MCP (ex: Claude Desktop configurado para apontar para o servidor local)

### Critérios de Aceitação
- `python -m langchain_seif.mcp_server` inicia o servidor MCP
- Um cliente MCP consegue listar tools expostas
- Chamar `executar_comando` retorna um resultado estruturado (mesmo que placeholder)
- As tools MCP refletem a hierarquia do grafo (categoria → sub-grupo → comando)

---

## Fase 6 — Frontend + Sidebar (Semanas 6–7)

### Objetivo
Transformar o HTML existente em uma aplicação com sidebar esquerda, equipes, e navegação visual integrada com a API.

### Tarefas
- [ ] Mover `seif-cli-grafo.html` para `static/`
- [ ] Criar sidebar esquerda (`static/sidebar.html` ou integrado no HTML principal):
  - Lista de equipes (criadas pelo usuário)
  - Árvore de categorias e sub-grupos, com os comandos da equipe selecionada destacados
  - Botão "Criar Equipe" (abre modal/form)
  - Painel da equipe: tools por agente e objetivo (CLI, MCP ou Python), policy, capacidades obrigatórias e estado do preflight
  - Editor dos arquivos de `context/` (escrita com guarda de digest) e botão "Criar chat"
  - Botão "+ Grupo" para grupos personalizados
- [ ] Conectar o canvas vis-network à API FastAPI (carregar nós/arestas via `fetch`)
- [ ] Implementar ações do canvas:
  - Clique em nó → `GET /api/comandos/{id}` → abre painel de detalhes (27% da tela)
  - Duplo clique → navega níveis (raiz → super-grupo → categoria → sub-grupo → comando)
  - Clique no header "CLI Cobra" / "MCP Server" → filtra por super-grupo
- [ ] Persistir seleção de equipe no `localStorage`
- [ ] Ajustar CSS para layout com sidebar + canvas central + painel inferior

### Critérios de Aceitação
- O frontend carrega e exibe a sidebar com equipes
- Criar uma equipe via interface aparece na lista
- Selecionar uma equipe destaca seus comandos no canvas
- Clique em um comando abre o painel de detalhes com flags e subfuncionalidades

---

## Fase 7 — Exportação + Store SEIF (Semanas 7–8)

### Objetivo
Preparar a exportação do grafo (nós, relações, metadados) para consumo futuro pela **store SEIF** e pela **factory de contexto** do MCP server.

### Tarefas
- [ ] Endpoint `GET /api/export/grafo` — exporta todo o grafo (equipes, categorias, comandos, relações) como JSON
- [ ] Endpoint `GET /api/export/grafo/{equipe_id}` — exporta o grafo de uma equipe específica
- [ ] Formato de exportação compatível com:
  - Nós: `id`, `label`, `nivel`, `tipo`, `descricao`, `flags`, `subfuncionalidades`, `pago`, `esqueleto`, `categoria_id`, `subgrupo_id`
  - Arestas: `origem_id`, `destino_id`, `label`, `tipo`
- [ ] Registrar Builds em `build_ref` (digest, ambiente) a partir de `seif ctx build`
- [ ] Prototipar `SeifStore(BaseStore)` sobre `memory_query` / `gov memory` (Spike 3), se aprovado
- [ ] Texto de prompt e contexto fica em arquivos (`context/`); o banco guarda apenas `artefato_ref` (caminho e digest). O `.seif/` só recebe escritas por verbos do `seif`
- [ ] Preparar interface para importar/exportar grafos (arquivo `.seif-grafo.json`)
- [ ] Documentar contrato de exportação para consumo futuro pela factory de contexto
- [ ] Pacote de equipe (`.seif-equipe.json`): declarativo, sem segredos, importável em outro banco (S9)
- [ ] API de consumo por outras aplicações: mensagens e eventos (SSE) (S9)
- [ ] Vocabulário por vertical na interface (mapa de rótulos por equipe) (S9)

### Critérios de Aceitação
- É possível baixar um JSON contendo todo o grafo de uma equipe
- O JSON respeita o schema definido (nós + arestas com metadados)
- A exportação pode ser reimportada em outra instância do projeto

---

## Prioridades do Passo 1 (Imediato)

O usuário solicitou foco no **Passo 1**: botão de criar equipe, sidebar esquerda, comandos como tools para agente, e servidor MCP (FastMCP).

**Ordem sugerida de entrega:**
1. Fase 1 (modelos + banco) — necessário para tudo
2. Fase 2 (API REST) — permite criar equipes e associar comandos via API
3. Fase 6 parcial (sidebar + criar equipe) — interface para o Passo 1
4. Fase 3 e 3b (tools LangChain, tools MCP e contexto SEIF ctx)
5. Fase 4 (LangGraph) e Fase 5 (FastMCP de orientação)

---

## Estado dos itens adiados e do que requer aprimoramento

Descritos em `docs/05-sprints.md`, seção "Backlog futuro": Estágio B (runtime HTTP de Build), contratos `tools/*.tool.yaml`, Runtime Context Providers, Alembic, React + TypeScript, Context Hub, tracing, autenticação, ferramentas pagas do engine, sincronização contínua do catálogo. Todos são esboços básicos.

---

## Spikes

Experimentos curtos para validar premissas antes de fixar o desenho. Cada um roda em `/tmp` ou em `spikes/` e termina com uma entrada no journal (`seif gov journal append`). Detalhes em `docs/03-integracao-seif-ctx.md`, seção 10.

| # | Spike | Pergunta |
|---|---|---|
| 1 | `seif ctx mcp` em um `MCPAdapter` | **Feito.** Funciona com `env` explícito. `context_resolve` por MCP não seleciona consumer e devolve texto; usar a CLI. |
| 2 | Assinar uma Build | **Feito.** `seif sign` e `seif verify` funcionam com a chave do host. |
| 3 | `SeifStore(BaseStore)` mínimo | **Entra na Fase 4.** Validar namespace em `memory_query` / `gov memory`. |
| 4 | Fonte `.seif/knowledge` no SEIF ctx | Pendente. |
| 5 | `tools/*.tool.yaml` + executor HTTP | Pendente (Estágio B, depois). |
| 6 | Paridade CLI × MCP | **Feito.** Issues #538 (tools sem verbo) e #539 (coluna "Maps to" imprecisa). Também #537 (`seif ctx init`). |

---

## Métricas de Sucesso

- [ ] 100% dos comandos do `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md` mapeados no banco
- [ ] Cada comando tem schema LangChain gerado automaticamente
- [ ] O grafo pode ser navegado via canvas HTML e via API REST
- [ ] Um agente LangGraph consegue executar pelo menos um fluxo de 3 comandos (ex: `init` → `key` → `sign`)
- [ ] O servidor MCP expõe pelo menos 5 tools funcionais

---

## Riscos e Mitigações

| Risco | Mitigação |
|-------|-----------|
| O binário `seif-cli` está em Go; integração com Python pode ser complexa | Iniciar com placeholders no MCP; integrar via `subprocess` ou bindings posteriores |
| Vis-network não reage bem a mudanças dinâmicas de nós | Carregar grafo completo por nível; evitar re-render completo a cada clique |
| LangGraph state pode ficar grande com muitos comandos | Paginar carregamento de tools por equipe/objetivo/categoria |
| Duplicidade de IDs entre CLI e MCP | Usar prefixos (`cli:`, `mcp:`, `custom:`) nos IDs de nós |
| `args_schema` do Pydantic usa `$ref` e `anyOf`, que o contrato de tool do SEIF recusa | Esquemas planos, sem `X \| None`; teste que rejeita `$ref` e `anyOf` |
| `seif ctx init --help` executa o init e sobrescreve arquivos | Rodar comandos `seif ctx` em `/tmp` ou numa pasta dedicada; nunca na raiz do repositório |
| Adaptador MCP do LangChain em beta (`langchain.mcp`) | Isolar atrás da interface de provedor; CLI como padrão; fixar a versão |
| Tool de MCP de terceiros executa algo não classificado | Quarentena por padrão, efeito presumido `write` e liberação explícita; o provedor só constrói tools `liberado` |
| Ligar o daemon (`~/.seif/daemon.json`) pelo front altera o host inteiro | Só com confirmação explícita e `--reason`; registrar no journal; o daemon é opcional |
| `seif room` encaminha por `@id`, mas o log é um arquivo legível | Filtrar mensagens no nosso grafo; o contexto de cada agente vem do `resolve` do próprio consumer, nunca do histórico bruto |
| Duas fontes de conhecimento (`context/knowledge` e `.seif/knowledge`) divergem | Fonte única em `context/knowledge`; absorção para o store como cópia derivada (Spike 4) |

---

## Próxima Ação Imediata

Criar a estrutura de pastas e o `pyproject.toml`, depois subir o banco com os modelos da Fase 1.

```
mkdir -p app static tests scripts
touch app/__init__.py app/models.py app/schemas.py app/api.py app/database.py app/graph.py app/langchain_tools.py app/mcp_server.py app/main.py
```

---
