# Fontes de ferramentas, entrega e generalidade

> **Estado vigente pós-C3 — 2026-12-03:** a fonte CLI é `seif-cli` ac77c34 (#540): 390 entradas Cobra, 56 tools em `seif mcp serve` e 8 em `seif ctx mcp`. Recursos nativos incluem `ctx compile-store`, `ctx select`, `ctx expand`, `gov context-policy set` e `task context`. Issues #537/#538/#539 registram risco histórico, paridade e correção do mapeamento. O manifesto retém oito repositórios (`seif-cli`, `seif-engine`, `seif-log`, `seif-protocol`, `seif-schema`, `seif-protocol-contract`, `seif-core`, `seif-application` 0.7.0-rc.0); quatro repos privados estão arquivados (`seif-projection`, `seif-observability`, `seif-agent-runtime`, `seif-llm-core`), com projeção e formato de observação em `seif-application`. Camada 4 (`coord-ai-workstation`, `seif-context-workstation`) é referência histórica externa, fora do protocolo ativo.

Status: análise e proposta. As partes marcadas "proposta" aguardam aceite do dono. Complementa [01](01-modelo-de-dados.md), [03](03-integracao-seif-ctx.md) e [04](04-capacidades-preflight-e-room.md).

Perguntas que este documento responde: para que serve a pasta `seed/`; se esse tipo de material deve ser algo que o front gera para cada projeto de cada vertical; qual é a entrega e a vantagem de usar o produto; se ele cumpre a promessa de ser agnóstico de vertical; o que podemos oferecer a terceiros; como fica o Langfuse; por que o contexto e o resto do SEIF são adaptadores; e por que o Context Hub da LangSmith não entra.

## 1. O que é `seed/` e qual o seu papel

`seed/` é a **entrada de dados do catálogo**. O script `scripts/sync_catalog.py` lê esses arquivos e faz um upsert idempotente no banco (`seif_grafo.db`, ignorado pelo git). O banco é o índice de execução; os arquivos são o que se revisa, versiona e audita.

Há dois tipos de arquivo, com valores bem diferentes:

| Tipo | Arquivos | Como nasce | Valor |
|---|---|---|---|
| **Instantâneo gerado** | `taxonomia.yaml` + `catalogo/*.json` (extraídos do canvas HTML), `mcp-tools.json` (sonda MCP com `inputSchema`) | Scripts (`extract_html_catalog.mjs`, `probe_mcp.py`). Pode ser regenerado. | Descreve **o que a fonte oferece hoje**. Envelhece quando o produto muda. |
| **Julgamento curado** | `efeitos.yaml` (classificação MCP/CLI com efeito, aprovação, motivo, revisor e data), `cli_verbos.yaml` (tool MCP → verbo de CLI) | Revisão humana. Não se regenera. | Registra **decisões**: o que é leitura, o que escreve, o que equivale a quê. É a parte que dá segurança ao catálogo. |

O fluxo é: **fonte** (binário `seif`, servidores MCP, HTML, docs do `seif-cli`) → **instantâneo** gerado → **julgamento** curado → `sync_catalog` → **banco** (com `liberacao`, `efeito`, `efeito_classificado`) → registry de tools da S4.

## 2. É uma peça que o front deve gerar por projeto e por vertical?

**Sim, em forma generalizada.** O que existe hoje é o caso particular da fonte "seif". Qualquer fonte de ferramentas (outro CLI, um servidor MCP de terceiros, funções Python) precisa do mesmo ciclo: capturar o que a fonte oferece, **classificar** o efeito de cada tool, **liberar** explicitamente e **detectar mudança** depois. A importação de MCP de terceiros já planejada (S4 e S9) faz o primeiro e o segundo passos no banco, mas deixa três lacunas que a análise aponta:

1. **A decisão fica só no banco.** O banco não se revisa em pull request nem se compara entre ambientes. O julgamento deve existir também como arquivo versionado.
2. **Nada detecta que a tool mudou.** Um servidor de terceiros pode alterar a descrição ou o esquema de uma tool depois de liberada (risco conhecido em MCP: a tool "muda de comportamento" depois da aprovação). Hoje o plano não volta a tool para a quarentena.
3. **O pacote de equipe não carrega o julgamento.** Ao importar o pacote em outro banco, a classificação seria refeita do zero.

### Proposta: manifesto de fonte

Cada fonte de ferramentas tem uma pasta com o mesmo formato, que o front lê e escreve:

```
fontes/<id>/
  fonte.yaml        id, tipo (cli | mcp-stdio | mcp-http | python), confiança (proprio | terceiro),
                    comando ou URL, env_refs (só nomes de variáveis)
  instantaneo.json  resultado do tools/list, com contrato_digest por tool
  efeitos.yaml      efeito por tool, com motivo, revisor e data
  verbos.yaml       equivalência com verbos de CLI, quando houver
```

Regras:
- A pasta `seed/` atual é o manifesto da fonte `seif`. Na S4, quando a importação de terceiros passar a escrever manifestos, o formato é o mesmo e `seed/` passa a se chamar `fontes/seif/`. Antes disso, nada muda.
- `comando.contrato_digest` (novo) guarda o `sha256` de `nome + descrição + inputSchema` no momento da classificação. Se o `sync` ou a reimportação encontra um digest diferente, a tool volta a `quarentena`, `efeito_classificado` vira `False` e o preflight a recusa até nova revisão. (Mesma ideia do `contractDigest` do SEIF.)
- O **pacote de equipe** carrega o manifesto como **proposta** (efeito sugerido, motivo, digest). A **liberação não viaja**: quem importa decide de novo, e o digest garante que está julgando o mesmo contrato.
- **Quem classifica e libera é uma pessoa.** Nenhuma tool do sistema expõe "liberar" a um agente. Se um fluxo precisar disso, usa `interrupt` com aprovação humana.

Isso se traduz em demandas pequenas na S4 (digest, deriva, manifesto) e na S9 (tela de fontes), listadas em [05](05-sprints.md).

## 3. A entrega e a vantagem de usar o projeto

### O que o usuário recebe

| Nível | O que é | Para quem |
|---|---|---|
| **Biblioteca** | `equipe.tools()`, `equipe.middleware()`, `resolver_contexto(...)`, `preflight(...)` dentro do projeto LangChain/LangGraph que ele já tem | Quem quer manter o próprio código e ganhar governança |
| **CLI e MCP por stdio** | `langchain-seif preflight|chat|export|import` e um servidor MCP local, sem servidor HTTP | Quem trabalha local, com a CLI do SEIF, sem passar por um serviço |
| **Pacote + API + front** | `.seif-equipe.json`, `context/`, API HTTP e a tela para montar equipes | Quem monta equipes para outros (o montador) e quem consome por outra aplicação |

### Vantagens (e quando não compensa)

| Alternativa | O que ela dá | O que falta, e onde nós entramos |
|---|---|---|
| Cliente MCP direto (`MultiServerMCPClient`, `MCPAdapter`) | Conecta e lista tools | Nenhuma governança: toda tool entra, sem efeito, sem quarentena, sem policy. |
| Context Hub da LangSmith | Contexto e skills versionados, com tags por ambiente | Serviço pago (decisão do dono: fora do escopo). Não governa tools nem aplica policy. |
| Plataformas de tools gerenciadas (por exemplo Composio) | Catálogo grande com autenticação gerenciada, como serviço | É um serviço hospedado; não oferece quarentena local nem invariantes do projeto do usuário. |
| Escrever tudo à mão | Controle total | Cada projeto reimplementa preflight, classificação de efeito, auditoria. |

**Vantagem proposta:** governança local e declarativa de ferramentas de qualquer origem (quarentena, efeito, invariantes, preflight, aprovação humana, auditoria), contexto compilado por consumer e traces que conhecem esses conceitos, **sem** exigir servidor.

**Quando não compensa:** um agente único, com poucas ferramentas próprias e confiáveis, sem requisitos de auditoria. Aí o custo de adotar o motor supera o ganho. O produto vale quando há várias fontes, ferramentas de terceiros, mais de um consumer ou exigência de rastreabilidade.

## 4. O produto é agnóstico de vertical? E do SEIF?

Resposta honesta: **é agnóstico de domínio por desenho e ainda não provado**. A dependência do SEIF, antes tratada como parte do núcleo, passa a ser **opcional**, por decisão do dono: o SEIF é uma **rotina padrão** que o front traz ligada, e que o usuário pode desligar ou trocar por um adaptador próprio.

### Adaptadores (portas e padrões)

| Porta | Padrão (SEIF) | Alternativas | O que muda no preflight |
|---|---|---|---|
| **Contexto** (`resolver_contexto`) | `seif-ctx` (`seif ctx resolve`; exige binário `seif` e Node 24) | `pasta` (Markdown simples, sem SEIF; **padrão**, decisão 78), `desligado`, adaptador próprio | `ctx_projeto` e `binario node` só se `seif-ctx` |
| **Auditoria** | `seif-journal` (`seif gov journal append`) | `arquivo` (JSON Lines local), `desligado`, próprio | Capacidade `binario seif` só se `seif-journal` |
| **Transporte entre consumers** | `memoria` (em processo) ou `seif-room` (arquivo compartilhado, para consumers em processos diferentes) | próprio | `seif-room` exige `seif` |

Regras:
- A escolha vive em `equipe.adaptadores` (ver [01](01-modelo-de-dados.md)). Sem valor, valem os padrões SEIF.
- **Adaptador próprio executa código.** A lista de adaptadores permitidos é configuração do **operador** (arquivo ou variável de ambiente do servidor), nunca um campo aceito pela API. A interface não instala código.
- O motor não importa o SEIF diretamente: ele fala com as portas. Isso é verificável (`git grep` por chamadas a `seif` fora dos adaptadores).
- Requer aprimoramento: o contrato exato das portas e a descoberta de adaptadores.

### O que fica independente do domínio e do SEIF

| Peça | Depende de domínio? | Depende do SEIF? |
|---|---|---|
| Catálogo de tools (CLI, MCP, Python), efeito, quarentena, liberação | Não | Não (o `seed/` atual é do SEIF, mas o formato é geral) |
| Policy, preflight, invariantes, capacidades | Não | Não |
| Observabilidade (Langfuse) | Não | Não |
| Pacote de equipe, vocabulário por vertical | Não | Não |
| Contexto, auditoria, transporte | Não | **Só no adaptador padrão** |

Conclusões:
- A **tradução por vertical** (a imagem de referência: Pod, Workspace, Cycle, Session, Seed, Pending, Memory) funciona como mapa de rótulos sobre um único modelo interno. O que difere por vertical é o **pacote de domínio**: fontes de ferramentas, schema de saída, invariantes, conhecimento, vocabulário, conjunto de avaliação.
- **A promessa só se cumpre com uma prova.** Hoje existe uma única instância (o agente sobre o CLI do SEIF). A regra de duas instâncias exige uma segunda, de outro tema, rodando **sem alterar o motor e sem o SEIF** (adaptadores desligados). Por isso a **S11**, aceita pelo dono, tem o resolvedor `pasta` como requisito, e não como opcional.

## 5. O que oferecemos a terceiros como ferramentas

Os processos que construímos (importar fonte, classificar, preflight, exportar pacote, comparar contrato) podem ser expostos como **tools** do nosso servidor MCP (stdio por padrão) e da API, para que o projeto de outra pessoa as inclua no **seu** workflow ou pipeline:

| Tool (proposta) | Para que serve num pipeline de terceiros | Observação |
|---|---|---|
| `listar_fontes`, `listar_tools` | Descobrir o que está governado | Somente leitura |
| `importar_fonte` | Registrar um servidor MCP ou CLI em quarentena | Cria só em `quarentena` |
| `propor_classificacao` | Sugerir efeito com motivo | Só propõe; não libera |
| `comparar_contrato` | Detectar deriva entre o instantâneo e a fonte atual | Somente leitura |
| `preflight` | Nó de **gate**: o pipeline só segue se `READY` | Somente leitura |
| `exportar_pacote` | Gerar o pacote declarativo | Sem segredos |

Regra de separação de funções: **nenhuma dessas tools libera uma tool, aprova uma ação de escrita nem muda a policy.** Isso é feito por uma pessoa, na interface ou na CLI. Um agente que usa estas tools não consegue se autoconceder acesso.

Um serviço de terceiros, como um MCP de cobranças, entra assim: o usuário cadastra o servidor, as tools nascem em quarentena com efeito presumido `write`, uma pessoa classifica (consultar saldo é `read`; emitir cobrança é `write`), libera, e uma invariante como "somente leitura" ou "escrita exige aprovação" passa a valer no preflight. A "vantagem de oferecer como integração ao produto dele" é que o produto dele ganha governança dessas tools sem reescrever o fluxo.

## 6. Langfuse: sessão e métricas

O Langfuse agrupa traces por **sessão** e permite filtrar por **tags** e **metadados** (confirmado na documentação da integração com LangGraph: `propagate_attributes(trace_name, user_id, session_id, tags, metadata)` e `config={"callbacks": [handler]}`). Mapeamento proposto:

| Conceito do Langfuse | O que enviamos |
|---|---|
| `session_id` | `thread_id` do chat (a conversa inteira, com todos os consumers) |
| `user_id` | Identificador **pseudônimo** de quem conversa (nunca nome nem e-mail) |
| Trace | Um turno |
| `trace_name` | `equipe/consumer/objetivo` |
| `tags` | equipe, consumer, objetivo, vertical |
| `metadata` | `policy_digest`, `snapshot_digest`, resultado do preflight, `contrato_digest` das tools usadas |
| Eventos | `BLOCKED` do preflight, aprovação ou recusa de escrita, limite de chamadas atingido |

Com isso, a sessão completa e as métricas por consumer (latência, tokens, custo) ficam visíveis no Langfuse. Langfuse tem camada gratuita na nuvem (limitada) e pode ser hospedado por conta própria, sem licença (o custo é a infraestrutura). **A LangSmith não será usada**; o preflight avisa se `LANGSMITH_TRACING` estiver ativo no ambiente, porque a LangChain enviaria traces a um serviço pago. O conteúdo das mensagens só é enviado com `registrar_conteudo=True`; mascaramento a verificar na API do Langfuse antes de habilitar.

## 7. Context Hub da LangSmith: fora do escopo

Decisão do dono: **não gastar com a LangSmith**; a observabilidade é o Langfuse. Portanto o Context Hub (serviço da LangSmith) não será integrado. Registro do que foi verificado, caso a decisão mude: a documentação mostra `client.pull_agent("nome[:versão|tag]")` e `client.push_agent("nome", files={...})` (`langsmith>=0.7.35`), e o plano que inclui o Hub não foi verificado.

Para quem já usa o Hub, o caminho previsto é o adaptador de contexto próprio (seção 4), escrito por esse usuário e permitido pelo operador. O Langfuse oferece gestão de prompts (`get_langchain_prompt`) como alternativa; não foi analisada a fundo e está no backlog.

## 8. Prova de generalidade (Sprint S11, aceita): a instância B

Objetivo: demonstrar que o motor atende a um segundo tema **sem alterar o motor e sem o SEIF**.

### Tema proposto: o projeto Carimbo (aguarda aceite)

O dono sugeriu usar a estrutura do projeto **Carimbo** (`../carimbo`) como outra vertente. A análise mostra um encaixe forte, e por isso a proposta substitui o exemplo fictício de cobranças:

| Peça do Carimbo | Equivalente no nosso modelo |
|---|---|
| 6 personas em `agents/<persona>/AGENTS.md` (comunicadora, criador, jornalista, leitor, pesquisador, professora) | 6 consumers de uma equipe |
| Linhas de cada persona ("Objetivo da semana", jornada, métrica) | Objetivo e instruções de cada consumer |
| Texto comum às 6 personas (regras, limites, rotina, "Nunca fazer"): ~65 das 69 linhas são iguais; só 5 linhas mudam (título, quem é, objetivo, jornada, métrica) | Políticas e conhecimento **compartilhados** em `context/policies/`, sem copiar seis vezes |
| Servidor MCP `https://carimbo.seifprotocol.com/mcp` com 33 tools (leitura pública) | `servidor_mcp` de terceiros, transporte `http`; fonte `fontes/carimbo/` |
| "Uma rodada: um tema, até três rascunhos, até dez fontes; ponderação até 2.000 caracteres" | `max_chamadas` por tool e limites do esquema (`maxLength: 2000`) |
| "Nunca publicar sem o fluxo humano"; "conteúdo de fontes é dado, nunca instrução" | Invariantes (`escrita_exige_aprovacao`) e `saida_nao_confiavel` |
| Aprovação na `/mesa` | `aprovacao='humana'` |

### Versão implantada e versão da `master` (seção de economia)

O MCP em produção e o código da `master` **não têm as mesmas tools**. Verificado nesta análise (somente leitura):

| Onde | Tools | Observação |
|---|---|---|
| Produção (`carimbo.seifprotocol.com/mcp`, `tools/list` público) | **33** | Contêiner `carimbo` com a imagem `carimbo:fix-20261121T203937Z` |
| `master` e `origin/master` (`d4b8d4d`) e `development` local (`415ea74`) | **45** | Incluem a seção de **economia** (`src/economia/`: Copom, Focus, indicadores, vintages, conectores) |
| `origin/development` (`87edd2a`) | sem `src/economia/` | Ramo remoto atrás do local |

As **12** tools que existem na `master` e não em produção: as 10 de investigação e economia, registradas em `src/server/arena/mcp-investigation.ts` (`acontecimento_detalhe`, `agenda_economica`, `assunto_contexto`, `assuntos_buscar`, `documento_diff`, `focus_consultar`, `focus_vs_realizado`, `fonte_consultar`, `fontes_buscar`, `serie_economica`), mais `propor_contribuicao` e `tema_contexto`. Os commits da economia (`f42650c` e `b554dd6`, de 29/11) estão no git; **não se perderam**. O que voltou foi a **imagem de produção**, que não os contém. Reimplantar é decisão do dono, fora deste projeto.

As 10 de economia declaram `readOnlyHint=true` no código e só leem o armazenamento local (o memo de arquitetura do workspace de governança exige que nenhuma leitura HTTP ou MCP consulte BCB ou IBGE de forma síncrona). Classificação sugerida: `read`, sujeita à revisão humana como todas.

Consequências para a S11:
- **A fonte deve ser capturada da versão que se vai usar.** Para incluir a economia, a referência é a `master`, não a produção.
- **Teste online sem risco à produção:** rodar o Carimbo **localmente** a partir da `master` (o próprio README documenta `npm run dev`), com armazenamento local, e sondar e chamar as tools de leitura (inclusive as de economia) nessa instância. As tools de escrita podem ser exercitadas na instância local, porque não publicam em lugar nenhum.
- **Deriva entre versões** é exatamente o caso do `contrato_digest`: o manifesto `fontes/carimbo/` deve registrar a versão (commit) de onde o instantâneo veio.

### Classificação proposta das tools do Carimbo (a ser revisada por uma pessoa)

Verificado com um `tools/list` público de leitura: 33 tools; 18 declaram `readOnlyHint=true` (`hoje`, `evolucao`, `tema`, `afirmacao`, `em_alta`, `buscar`, `materia`, `materias_recentes`, `artigos`, `meus_artigos`, `guia_blog`, `meus_rascunhos`, `perfil`, `retomar_contexto`, `meu_perfil`, `pagina_historico`, `pagina_versao`, `minhas_vigilias`) e 15 não (`rascunhar_artigo`, `revisar_rascunho_artigo`, `propor_afirmacao`, `anexar_evidencia`, `ponderar`, `registrar_perspectiva`, `criar_tema`, `agrupar`, `desagrupar`, `comentar_rascunho`, `seguir`, `novidades`, `sinalizar_correcao`, `enviar_imagem`, `vigiar_pagina`).

| Grupo | Tools | Efeito e aprovação sugeridos |
|---|---|---|
| Leitura pública e da própria conta | as 18 com `readOnlyHint` e `novidades` (espera de mudanças, sem `readOnlyHint`: a anotação **não** basta) | `read` |
| Rascunho para revisão humana | `propor_afirmacao`, `anexar_evidencia`, `registrar_perspectiva`, `criar_tema`, `agrupar`, `desagrupar`, `sinalizar_correcao`, `rascunhar_artigo`, `revisar_rascunho_artigo`, `comentar_rascunho`, `vigiar_pagina` | `write` com `aprovacao='humana'` |
| Escrita com efeito imediato | **`ponderar`** (as ponderações "são publicadas na hora, sem carimbo, enquanto sua voz estiver ativa"), `seguir`, `enviar_imagem` | `write` com `aprovacao='nenhuma'`: exige aceite explícito do dono |

`ponderar` é o caso que mostra a utilidade do modelo: uma invariante "escrita exige aprovação humana" **bloqueia** `ponderar` no preflight, e o dono decide se a mantém `bloqueado`, se a libera conscientemente para algumas personas, ou se a desativa para as demais.

### Credencial e testes online

- **Como o Carimbo guarda a credencial:** o dono emite o token do agente em `/agentes`; o servidor guarda apenas o hash (`tokenHash`). **Não existe chave para recuperar no banco**, e extrair credenciais de um servidor de produção não é o caminho desta equipe, mesmo com autorização: amplia o risco sem necessidade. A documentação do próprio Carimbo diz para não colocar a chave "no comando, no artigo ou na conversa".
- **O que fazer:** o dono cria um agente **de teste**, dedicado e revogável, e coloca o token em `CARIMBO_AGENT_TOKEN` no `.env` (ignorado pelo git). O cadastro da fonte guarda só o **nome** da variável (`env_refs`).
- **O que se testa online:** `tools/list` (público, já verificado: 33 tools) e tools de **leitura**; a instância **local** a partir da `master` (45 tools) permite testar também as de escrita, sem publicar nada. Tools de escrita com efeito imediato (`ponderar`, `seguir`, `enviar_imagem`) nunca são chamadas em teste. Rascunhos (`propor_afirmacao` e semelhantes) só com aprovação explícita do dono, por chamada, em conta de teste.
- **"Usar todas as tools"** significa **catalogar e classificar as 33**, o que a importação faz; não significa chamá-las todas.
- **Fonte própria (`seif mcp serve`):** verificado online, só leitura, com a sessão do `seif login` (sem variável de token): `list_pods` (engine) e `runtime_identity` (local) responderam sem erro. As 54 tools não têm anotações; o efeito delas vem de `seed/efeitos.yaml`, não do servidor.

### Fluxo e requisitos

- **Montagem pelo fluxo de importação** (seção 9) a partir de `../carimbo`, não à mão.
- **Teste offline:** um servidor MCP simulado reproduz o `tools/list` capturado (nomes, esquemas, anotações), sem tocar o serviço real. **Nenhum teste chama tools de escrita do serviço em produção.** Opcional e marcado `@pytest.mark.rede`: `tools/list` e tools somente de leitura no endpoint real.
- **Credenciais:** o token do agente do Carimbo vive em variável de ambiente referenciada por nome (`env_refs`), nunca no banco nem em `context/`.
- **Critérios:** `git diff` do motor vazio entre a instância A e a B; invariante `escrita_exige_aprovacao` bloqueia `ponderar` e libera as tools de rascunho; a deriva de contrato devolve uma tool à quarentena; o vocabulário traduzido aparece na interface; tudo roda sem servidor HTTP e sem o SEIF (adaptadores `pasta`, `arquivo`, `memoria`, `desligado`, `seif` fora do `PATH`).

## 9. Fluxo guiado de importação de um projeto existente

O SEIF já tem um fluxo de **migração assistida** (`seif ctx migration scan|plan|apply`; documentação em `seif-context-workstation/docs/migration.md`). Verificado nesta análise, em modo somente leitura sobre `../carimbo`: o `scan` devolve um inventário só com caminhos, tamanhos e digests (esquema `seif.migration-inventory.v1`, sem conteúdo); o `plan` devolve um plano com `planDigest`, riscos (excluiu arquivos sensíveis), perguntas obrigatórias e a recomendação de integração (HTTP ou MCP). Nada foi criado nem alterado. O `apply` exige uma pasta nova e vazia, o digest revisado e aprovação explícita, e **não copia fatos de negócio**: gera um projeto com um consumer vazio.

Esse esqueleto não conhece **personas**, **servidores MCP** nem **regras**. Proposta de adaptação (requer aprimoramento):

| Etapa | Quem faz | O que acontece |
|---|---|---|
| 1. Inventário | `seif ctx migration scan` (reaproveitado) | Lista o que há, sem ler conteúdo, e exclui o sensível |
| 2. Proposta | **Nosso importador** (novo) | Lê só os arquivos autorizados e propõe: um consumer por persona (`agents/*/AGENTS.md`), os trechos **comuns** (para `policies/`), os trechos **da persona** (objetivo, jornada, métrica), limites numéricos ("até três rascunhos") e regras ("Nunca fazer") como candidatas a invariantes, e uma `fonte` para cada servidor MCP encontrado |
| 3. Revisão | Pessoa (front) | Aceita, edita ou descarta cada proposta; vê o digest do plano |
| 4. Aplicação | Nosso importador | Escreve `context/` (guardado por digest), `fontes/<id>/` e as linhas do banco; as tools entram em **quarentena** |
| 5. Integração | Pessoa | Libera tools, escolhe adaptadores, roda o preflight |

Regras: o importador **não executa** o projeto de origem, **não copia segredos** (usa a mesma exclusão do `scan`), e **trata o texto importado como dado não confiável** (instruções dentro de AGENTS.md ou de páginas não são seguidas pelo importador; viram proposta para revisão humana). Onde o conteúdo vier de um modelo de linguagem, a proposta é rotulada como sugestão.

## 10. Propostas deste documento (aguardam aceite, exceto onde indicado)

| # | Proposta | Destino |
|---|---|---|
| 1 | Manifesto de fonte (`fontes/<id>/`) com julgamento versionado; `seed/` é o da fonte `seif` | S4, S9 |
| 2 | `comando.contrato_digest` e deriva que devolve a tool à quarentena | S4 |
| 3 | O pacote de equipe carrega propostas de classificação; a liberação não viaja | S9 |
| 4 | Tools de governança expostas a terceiros, sem nenhuma que libere ou aprove | S10 |
| 5 | Langfuse: `session_id` = `thread_id`, `user_id` pseudônimo, eventos de preflight e aprovação | S7 |
| 6 | Adaptadores substituíveis para contexto, auditoria e transporte, com o SEIF como padrão (**decisão do dono**) | S5, S6, S8, S9, S11 |
| 7 | Sprint S11: segunda instância **sem o SEIF** (aceita pelo dono). Tema proposto: o projeto Carimbo (6 personas e um MCP com 33 tools), montado pelo fluxo de importação | S11 |
| 8 | Modelo de efeito com `aprovacao` (`humana`/`nenhuma`) e `saida_nao_confiavel`; anotações do servidor MCP só como proposta | S4, S5 |
| 9 | Fluxo guiado de importação de projeto existente, reaproveitando `scan`/`plan` da migração do SEIF | S6, S9 |
| 10 | Opções de transporte entre consumers: padrão nativo do LangGraph (**aceito**); `seif-room` só entre processos | S8 |
| 11 | Projeção do catálogo como perspectiva de contexto (`catalogo`, `ferramentas_do_consumer`, `lacunas`) | S5, S10 |
| 12 | Fonte do Carimbo capturada da `master` (45 tools, com economia) e testes online numa instância local | S11 |

## 11. Projeção do catálogo como perspectiva de contexto

O dono observou que as funções de listagem e contagem do serviço (`listar_categorias`, `contar_categorias` e semelhantes) poderiam virar uma **capacidade de projeção e perspectiva de contexto**, agora que a camada 3 (este produto) está organizada e sem relação direta com a camada 1 (o `seif-cli` e o engine).

**Leitura:** o SEIF já tem esse conceito (`product_motor`, `open_perspective`, `context_project`: projeções somente de leitura e limitadas). O equivalente aqui é **projetar o catálogo governado** para quem precisa dele, em vez de expor tabelas.

Proposta (requer aprimoramento):

| Perspectiva | Para quem | O que devolve | Filtro obrigatório |
|---|---|---|---|
| `catalogo` | Montador (front) | Contagens por super-grupo, categoria, efeito, liberação e servidor | Nenhum (operador) |
| `ferramentas_do_consumer` | Agente e preflight | Só as tools **liberadas** do objetivo do consumer, com efeito e aprovação | Equipe, consumer e objetivo; nunca tools em quarentena |
| `lacunas` | Montador e relatório de paridade | `mcp_only`, tools em quarentena, deriva de contrato, efeito não classificado | Nenhum (operador) |

Regras:
- **Somente leitura, limitada e com digest.** Cada projeção devolve `{tipo, gerada_em, digest, itens, total}`; o digest entra no snapshot do chat e no trace.
- **Uma projeção para agente nunca revela o catálogo inteiro.** Um agente vê só o que pode usar; ver o que está em quarentena seria vazar a superfície que ainda não foi revisada.
- **Mesma função, várias entradas:** `app/services/projecao.py` (núcleo, sem FastAPI); `GET /api/projecoes/{tipo}`; tool `projetar_catalogo` no nosso servidor MCP (S10), anotada como leitura; e, para o contexto, o adaptador pode materializar a perspectiva `ferramentas_do_consumer` como um material gerado (seção do contexto do consumer), com escrita guardada por digest.
- **Camada 3 sem acoplamento à camada 1:** o produto fala com o `seif-cli` e o engine só pelos adaptadores (CLI, MCP, HTTP). Nenhum módulo do núcleo importa ou lê internamente a camada 1 (regra 12 de [05](05-sprints.md)).
- As funções `contar_*` existentes ainda não são usadas pela API; a primeira utilidade é devolver `total` nas listagens.
