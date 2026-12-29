# Nota: modelagem do banco do grafo SEIF (atualizada)

## Contexto
Modelagem do banco para um catálogo de comandos SEIF, equipes e classes de agente usadas em LangChain e LangGraph. Segunda rodada: o dono trouxe decisões e pediu verificação em execução (Node 24 via nvm).

## Descobertas verificadas em execução
- `seif ctx` roda com `SEIF_NODE=~/.nvm/versions/node/v24.22.3/bin/node`. Projeto SEIF ctx = pasta com `seif.yaml`, `agents/`, `knowledge/`, `tools/`, `tests/`, `builds/`. Arquivos são a fonte da verdade.
- `seif ctx resolve` devolve `messages` prontas, `materials`, `budget` (orçamento do Context Profile), `unknowns`, `expandable`, sem chamar modelo.
- `seif ctx build` gera `builds/build-N/context-build.json` com digest.
- `seif ctx mcp` expõe 8 tools de contexto. `seif mcp serve` expõe 54 (relay, memory, provenance, log, artifact, context_query/retrieve, seif_invoke).
- `seif daemon` ativo, com `relay-watch` e `relay-sentinel`; `seif daemon subscribe relay` emite eventos JSONL.
- `langchain 1.5.2`: `create_agent` aceita `middleware`, `checkpointer`, `store`, `context_schema`. Existem `HumanInTheLoopMiddleware`, `ToolCallLimitMiddleware`, `ModelCallLimitMiddleware`, `dynamic_prompt`. `BaseStore` tem só `batch` e `abatch` abstratos.
- Incidente: `seif ctx init --help` executou o init na raiz do repositório e sobrescreveu `.gitignore`. Arquivos removidos, `.gitignore` restaurado do índice.

## Decisões do dono
- `Perfil` renomeado para `Equipe`.
- Contexto e tools seguem o SEIF ctx (contratos no SEIF, runtime do SEIF).
- Texto em arquivos, banco guarda referência e digest.
- `create_all` até estabilizar o modelo.
- Relação ganha os tipos `complementa` e `substitui`.

## Conclusões da análise
- Orçamento de prompt pertence ao Context Profile/consumer, não à policy local.
- Policy local vira middleware do LangChain.
- Grupo personalizado pertence à Equipe (expande em regras de tool na compilação).
- Override de instruções por consumer vai no Markdown do objetivo (mecanismo nativo do SEIF), não numa coluna.
- Checkpointer em SQLite; `SeifStore(BaseStore)` e assinatura de Build são spikes, não compromisso.
- Absorver a Build como unidade de conhecimento: evitar. Assinar e registrar o digest: usar, após teste.

## Em aberto
Local do projeto SEIF ctx (`context/`), adaptador MCP (`langchain.mcp` beta ou `langchain-mcp-adapters`), Estágio B (runtime HTTP), `SeifStore`, chave de assinatura, dependência do daemon.

## Artefatos
- docs/01-modelo-de-dados.md (v2)
- docs/02-diagrama.md (v2)
- docs/03-integracao-seif-ctx.md (v2)
- ROADMAP.md (Fases 1a/1b, 3b, spikes)

## Rodada 3 (03/12)
- Issue aberto no repositório do seif-cli: #537 (`seif ctx init --help` executa o init; init sobrescreve `.gitignore`). Causa provável no engine: `writeProjectText` sem `create: true` e `o.help` nunca lido.
- Workspace de governança criado: `../langchain-seif-nexus` (`seif init`, ws_84e8c1d4f848dc68). Efeito colateral: registro em `~/.seif` (contexts e workspaces).
- Projeto SEIF ctx fica em `context/` (decisão do dono).
- Spike 1: `MCPAdapter` funciona com `env` explícito. `context_resolve` via MCP não seleciona consumer/objective e devolve texto; `seif ctx resolve --json` devolve JSON estruturado. Logo, CLI é o padrão para o nó `resolver_contexto`.
- Spike 2: `seif sign` + `seif verify` funcionam sobre `context-build.json` com a chave do host.
- Decisão: provedor de tool por comando (`cli` padrão, `mcp`, `python`). Tool só MCP gera issue no seif-cli (paridade: spike 6).
- Decisão: `SeifStore` entra na Fase 4. Preflight de capacidades por consumer na criação do chat. Daemon opcional (`seif room` e relay funcionam sobre arquivo).
- Novo doc: docs/04-capacidades-preflight-e-room.md.

## Rodada 4 (03/12): verificações finais e plano de sprints
- `seif room` (código em seif-cli/internal/room): endereçamento é roteamento, o log é legível por todos, sem privacidade; limite de 6 saltos por cadeia só para agentes do `seif start`. A privacidade entre agentes é nossa (filtro antes do prompt) e o `ChainGuard` é nosso.
- Spike 6 (paridade CLI × MCP): 41 de 54 verificadas por script; 9 têm verbo mas a doc mapeia mal; 3 sem verbo (`artifact_read`, `ollama_chat`, `submit_local_snapshot`); 1 incerta; `context_report_gap` (seif ctx mcp) sem verbo. Issues seif-cli#538 e #539.
- `seif ctx init --project ./context` em repositório existente só cria `context/` (verificado em /tmp).
- `SqliteStore` e `SqliteSaver` existem no ambiente: alternativa ao `SeifStore`.
- README: o front será migrado para React + TS; investimento mínimo agora.
- Novos documentos: docs/05-sprints.md (11 sprints), docs/06-handoff-avaliacao.md (cold-session), docs/README.md (índice).
- Decisões novas: MCPAdapter atrás de provedor (sim); paridade e issues (sim); capacidades obrigatórias `ctx_projeto` e `binario node >= 24` (sim).

## Rodada 5 (03/12): revisão da S2.1 e generalidade
- S2.1 validada: 62 tools MCP (54 `seif` + 8 `seif-context`), CLI em quarentena, coluna `servidor` removida, 21 testes e `ruff` ok. Ajustes finais registrados em docs/05: `seif_invoke` e `context_report_gap` são `write`; CLI não revisada deve ter efeito presumido `write`; `efeitos_cli.yaml` não casa com os nomes do catálogo; `tools.json` solto na raiz; `seif_stamp_2`.
- Novo doc 07: papel de `seed/`, manifesto de fonte, entrega e vantagem, generalidade (honesta: agnóstico de domínio, não de SEIF), tools de governança para terceiros sem poder de liberar, Langfuse (`session_id` = `thread_id`), Context Hub (`pull_agent`, `push_agent` verificados; plano não verificado), S11 proposta.
- Doc de contrato de exportação passou a `08-contrato-de-exportacao.md` (a criar na S9).
- Brainstorm: rodada 3 registrada com propostas aguardando aceite.

## Rodada 6 (03/12): adaptadores, Langfuse e revisão da S3
- Decisões do dono: manifesto de fonte e `contrato_digest` aceitos; SEIF vira adaptador padrão substituível (contexto, auditoria, transporte, assinatura); S11 aceita e sem o SEIF; sem LangSmith (Langfuse apenas; Context Hub fora).
- S2.1 final validada (commit 181f883): CLI 111 write e 7 read em quarentena, MCP 21 write e 41 read, 62 tools em 2 servidores, `mcp_only` em 6.
- S3 revisada (commit e6e3086): 34 testes e `ruff` ok, mas dois P0 (sem `commit`; `static/` fora do git) e demandas 6 e 7 não entregues. Pendências em docs/05 (S3.1).
- Docs atualizados: 01 (adaptadores, observabilidade só Langfuse), 02, 03, 04 (capacidades por adaptador), 05 (regras 12 e 13, S5, S6, S8, S9, S11, S3.1), 06 (decisões 29 a 31), 07 (seção 4 e 7 reescritas), ROADMAP e Brainstorm.

## Rodada 7 (03/12): transporte, Carimbo e importação
- Transporte: nativo do LangGraph (`memoria`) como padrão; `seif-room` só entre processos. Opções C, D, E registradas.
- Carimbo: 6 personas e MCP com 33 tools (`tools/list` público; 18 com `readOnlyHint`). Proposto como tema da S11, montado pelo fluxo de importação; testes só offline.
- Modelo de efeito: `aprovacao` (`humana`/`nenhuma`) e `saida_nao_confiavel`; anotações MCP só como proposta; invariante `escrita_exige_aprovacao`.
- `seif ctx migration scan` e `plan` verificados sobre `../carimbo` (somente leitura).

## Rodada 8 (03/12): revisão da S3.1 e política de credenciais
- Transporte A confirmado; modelo de efeito com `aprovacao` e `saida_nao_confiavel` aceito (a S4 recria o banco).
- S3.1 revisada: 35 testes e `ruff` ok; P0 corrigidos (persistência verificada com sessão nova por requisição; import em cópia limpa). Achados novos (S3.2): a liberação é contornável por `PUT`/`POST` sem token; `engine_url`/`workspace_id`/`token_ref` não são gravados; ajustes em `resolver_credencial` e `security.py`.
- Carimbo: token de agente guardado só como hash; não se extrai de produção. Agente de teste dedicado. Testes online só de leitura. Online verificado: `tools/list` do Carimbo (33) e, no `seif mcp serve`, `list_pods` e `runtime_identity`.

## Rodada 9 (03/12): economia do Carimbo, projeção e S3.2
- Economia do Carimbo: em `master`/`origin/master` (d4b8d4d) e `development` local; não em produção (33 tools contra 45). Fonte da S11 vem da `master`; testes online numa instância local.
- Projeção do catálogo como perspectiva de contexto proposta (docs/07, seção 11).
- S3.2 validada; ajustes: `confianca='proprio'` aceito sem token no POST de servidor (vazaria o token do engine); teste de `nome_tool` falhando após atualização do catálogo; `contar_*` sem uso.

## Rodada 10 (03/12): revisão da S4 e da S5
- 58 testes e `ruff` ok; provedores, quarentena, envelope não confiável, projeção, policy estreitando: conferidos.
- P0: `POST /api/servidores-mcp` + `POST .../importar` sem token executam comando arbitrário no host e repassam segredos por `env_refs` (sonda inofensiva). P1: injeção de opções no provedor CLI (`--engine-url` levaria o token do engine). Correções como S5.1 em docs/05.

## Rodada 11 (03/12): fontes, módulos e composição
- Novo doc 08: papel de cada arquivo de `fontes/seif/`, quarentena (máquina de estados), fonte `cli` declarativa, módulo e herança, jornada do front, mudanças de modelo.
- Sprints novas: S5.1 (P0 e P1 genéricos, obrigatória) e S5.2 (fonte e módulo, proposta). Contrato de exportação passou a `09-`.
- Perguntas Q23 a Q27 abertas.

## Rodada 12 (03/12): toolkit, projeto por cliente e release
- Decisões do dono: nome Toolkit; `servidor_mcp` vira `fonte`; banco por projeto; fonte `cli` mínima na S5.1.
- Nexus revisado (ADR 008 e 010; estrutura do coord-ai-workstation-nexus): projeto declarativo com identidade, store, build e autorização próprios; compor é referenciar; build fixado para publicar.
- Release (imutável, com digest, sem segredos) como unidade de entrega à aplicação do cliente; `carregar(release)` principal; `langgraph.json` opcional (custo da LangSmith não verificado).
- docs/08 renomeado para `08-toolkits-fontes-e-composicao.md`; S5.1 ampliada (fonte e CLI mínima); S5.2 virou "Projeto, toolkit e árvore de fontes"; S9 e S11 ganham release e aplicação cliente de exemplo.

## Rodada 13 (03/12): implementação inicial da S6a
- Criada a porta `resolver_contexto` com `PastaResolver`: contexto comum + pasta exata do consumer/objetivo, hashes SHA-256, conteúdo marcado como não confiável, erros tipados e bloqueio via frontmatter.
- Criados `indexar_projeto` e `escrever_arquivo` confinados a `context/`, com guarda de digest (409 `FILE_CONFLICT`), recusa de segredos e validação de symlinks/caminhos.
- Preflight read-only com gates para liberação, efeito classificado, invariantes, observabilidade, skills e aceites pendentes; timeout por verificador; endpoint `POST /api/agentes/{id}/preflight`.
- `projeto aceitar --arquivo efeitos.yaml` resolve quando único; erro ambíguo/inválido lista opções válidas.
- Testes: suíte completa anterior à última cobertura nova: 135 passaram; os 6 testes S6a passaram após incluir aceite pendente e symlink; OpenAPI atualizado e teste de igualdade passou; `ruff check .` limpo. S6a permanece em andamento para revisão do dono.
