# Brainstorm: produto (integração LangChain / LangGraph)

Regra desta fase: só anotar. Nenhum documento de `docs/` é alterado. Ao terminar, o resultado vai para o journal (`seif gov journal append --workspace ../langchain-seif-nexus`).

## Tese de trabalho (a testar, não decidida)

O produto é uma fábrica de agentes LangChain/LangGraph a partir de um catálogo de ferramentas do SEIF, com garantias de runtime. Três diferenciais candidatos:

1. **Composição visual:** o front escolhe as tools de um agente (CLI, MCP ou Python) e a ordem delas.
2. **Contexto determinístico:** o SEIF ctx decide o que cada agente recebe, sem chamar modelo.
3. **Garantia antes de rodar:** o preflight impede o chat de nascer se faltar algo que o consumer exige.

## Perguntas a responder

| # | Pergunta | Por que importa | Resposta | Estado |
|---|---|---|---|---|
| Q1 | **Quem é o usuário?** Um desenvolvedor que monta equipes de agentes para o próprio fluxo, ou alguém que descreve uma rotina ("assinar e publicar este arquivo") e recebe um agente pronto? | Muda o front, o vocabulário e o que o modo `rotina` precisa fazer bem. | Dois papéis. **Montador:** quem configura equipes, tools e políticas no front. **Usuário final:** profissional de um domínio (vertical) que conversa com cada consumer e **não precisa saber que usa SEIF**. A tradução de vocabulário por vertical (imagem) é parte do produto. | respondida (proposta) |
| Q2 | **Qual é o valor do grafo de relações?** Hoje `fluxo`, `depende`, `complementa` e `substitui` viram regras de composição e pré-condições. Eles também poderiam sugerir a próxima tool ao agente, ou gerar rotinas sozinhos a partir do catálogo. Qual desses faz sentido? | Decide se o grafo é só metadado ou o núcleo do produto. | Pré-condições e checagens: sim. Sugerir a próxima tool e gerar rotinas a partir do grafo: ainda sem evidência. Novo uso: as relações entram junto com as invariantes executáveis no preflight. | em exploração |
| Q3 | **Onde está o diferencial em relação a um agente MCP comum?** Hipótese: policy aplicada em código (a tool excluída nem chega ao modelo, a de escrita exige aprovação). | Sem um diferencial claro, o produto vira um `create_agent` com tela. | Policy negar-por-padrão com classificação de efeito das tools, invariantes executáveis no preflight e traces marcados com os nossos conceitos. Tudo aplicado em código, não pelo modelo. | respondida (proposta) |
| Q4 | **Qual caso de uso queremos ver funcionando primeiro?** Exemplos: "agente que audita um workspace SEIF", "agente que prepara e assina uma Build". | Define o que entra no núcleo e o que fica para depois. | Primeira instância própria: agente que audita um workspace SEIF (só tools do catálogo). Demonstração por vertical, com vocabulário traduzido, depois que a primeira instância funcionar. | em exploração |

## Pesquisa: integrações do LangChain como referência

Pedido: as 5 principais integrações do LangChain; como cada uma responderia as perguntas acima na sua realidade; como se capitaliza; que problema resolve; como as soluções diferem entre si.

### Critério do "top 5" (e seus limites)

Não existe ranking oficial de integrações. Usei downloads mensais no PyPI (API do pypistats, janela de 30 dias até a consulta) e escolhi **o representante mais baixado de cada papel**, para que as cinco comparações cubram realidades diferentes. Limites:

- Downloads incluem CI, espelhos e dependências transitivas. Medem presença, não uso real.
- Ficaram de fora: `langsmith` (98,3 M; é da própria LangChain e dependência do `langchain-core`), `langchain-community` (29,5 M; pacote genérico), e os provedores de modelo além do OpenAI (Anthropic 27,1 M, Google 20,5 M, AWS 11,2 M), porque cumprem o mesmo papel.
- `langfuse` e `tavily-python` não são exclusivos de LangChain; parte dos downloads vem de outros usos.

| # | Integração | Papel | Downloads (30 dias) |
|---|---|---|---|
| 1 | `langchain-openai` (OpenAI) | Modelo | 48,6 M |
| 2 | `langfuse` | Observabilidade e gestão de prompts | 32,5 M |
| 3 | `langchain-mcp-adapters` | Ponte de protocolo para tools | 7,1 M |
| 4 | `tavily-python` (e `langchain-tavily`, 0,9 M) | Tool de busca na web | 6,9 M |
| 5 | `langchain-postgres` | Dados: vector store (pgvector) | 1,7 M (maior entre os vector stores: Qdrant 1,1 M, Chroma 0,8 M, Pinecone 0,5 M) |

Referências fora do top 5: **LangSmith** (primeiro-partido; observabilidade) e **Composio** (plataforma de tools com autenticação gerenciada; 0,24 M no PyPI, mas é o análogo mais próximo do nosso catálogo de tools).

### Perfil de cada integração

**1. OpenAI (`langchain-openai`)**
- *Problema:* chamar um modelo com uma interface uniforme (`BaseChatModel`), trocável por outro provedor.
- *Ponto de encaixe no LangChain:* implementa a interface de modelo. É o encaixe mais profundo: sem ele nada roda.
- *Como capitaliza:* cobrança por uso de tokens na API do provedor. A integração é distribuição, não produto.

**2. Langfuse**
- *Problema:* ver por que o agente falhou ou ficou caro: traces, avaliações, gestão de prompts.
- *Ponto de encaixe:* um `CallbackHandler` passado em `config={"callbacks": [handler]}`. Não muda a lógica do app. Também oferece prompts versionados (`get_langchain_prompt()`), e anexa `user_id`, `session_id` e `tags` ao trace.
- *Como capitaliza:* open-core. Núcleo MIT com self-host gratuito. Na nuvem: Hobby grátis (50 mil unidades por mês), Core US$ 29, Pro US$ 199, SSO num complemento de US$ 499, Enterprise US$ 2.499. Parte da periferia (avaliação por modelo, playground) é comercial. A ClickHouse adquiriu a Langfuse em 16/01/2026 e depois acrescentou um AI Gateway, o que sugere que o valor estratégico é puxar consumo do banco e da plataforma de dados.
- *Observação de fonte:* os preços e a comparação com a LangSmith vêm do site da própria Langfuse (parte interessada).

**3. Adaptadores MCP (`langchain-mcp-adapters`, hoje também `langchain.mcp.MCPAdapter`)**
- *Problema:* usar tools de servidores de terceiros sem escrever código de cada um.
- *Ponto de encaixe:* converte tools de um protocolo externo em `BaseTool`. A integração é do protocolo, não de um fornecedor.
- *Como capitaliza:* é código aberto e gratuito. O valor vai para quem opera servidores MCP e, por inferência minha, para os produtos pagos da LangChain que consomem agentes. A documentação atual fala em beta no novo namespace.

**4. Tavily**
- *Problema:* busca na web feita para agentes (resultado já extraído, em uma chamada), em vez de raspar páginas.
- *Ponto de encaixe:* uma única tool.
- *Como capitaliza:* créditos. 1.000 grátis por mês, pay-as-you-go a US$ 0,008 por crédito, planos de US$ 30 (4 mil créditos) a US$ 500 (100 mil), e Enterprise sob consulta.

**5. Postgres/pgvector (`langchain-postgres`)**
- *Problema:* guardar e buscar embeddings no banco que o time já opera.
- *Ponto de encaixe:* implementa `VectorStore` (`PGVectorStore`, com busca híbrida). O pacote é mantido no GitHub da organização `langchain-ai`.
- *Como capitaliza:* a extensão é aberta. O dinheiro está nos provedores de Postgres gerenciado (Azure, Supabase e outros, citados na documentação), não na integração.

**Referências.** LangSmith: tracing, avaliação e deployment da própria LangChain; segundo a Langfuse, cobra por assento (US$ 39 por usuário convidado) mais traces. Composio: segundo a documentação da LangChain, dá acesso a mais de 1.000 toolkits e 20.000 tools, com OAuth e renovação de token gerenciados e um "tool router". Preços da Composio não foram pesquisados.

### Como cada uma responderia as nossas perguntas (inferência minha, a discutir)

| | Q1 Quem é o usuário | Q2 Valor do grafo de relações | Q3 Diferencial | Q4 Primeiro caso de uso |
|---|---|---|---|---|
| OpenAI | Quem constrói apps e tem uma chave de API | Nenhum | Qualidade e preço do modelo | "Responder a esta mensagem" |
| Langfuse | Time que opera um app em produção; também quem anota e revisa | O grafo é **observado** (árvore de spans), não projetado | Aberto e auto-hospedável, preço por unidade em vez de por assento | "Por que este agente falhou?" |
| MCP adapters | Quem consome servidores de terceiros | Lista plana de tools, sem relações | Neutralidade: um protocolo, qualquer servidor | "Usar a tool do servidor X" |
| Tavily | Quem precisa de busca confiável para o agente | Nenhum | Resultado pronto para LLM | "Pesquisar isto na web" |
| Postgres | Quem já tem Postgres | Nenhum | Não adicionar mais um banco | "Buscar nos meus documentos" |

### O que isso sugere para o produto (hipóteses, não decisões)

1. **Cada integração escolhe um ponto de encaixe e o domina.** Modelo, callback, tool, vector store. O nosso produto toca vários ao mesmo tempo (tools, contexto, policy como middleware, store, checkpointer). Isso é força (um lugar só para governar o agente) e risco (superfície grande para uma primeira versão). Pergunta: qual é o nosso ponto de encaixe principal?
2. **Ninguém no top 5 modela relações entre tools.** Os grafos que aparecem são observados (Langfuse) ou implícitos. O mais próximo é o "tool router" da Composio, que escolhe tools relevantes. Ou nosso grafo de relações é o diferencial, ou é um custo sem precedente no mercado. Vale testar com um caso concreto.
3. **Removibilidade.** A Langfuse entra por um callback e sai sem mudar a lógica do app. Isso baixa o custo de adoção. O nosso produto fica no caminho crítico (policy, contexto, preflight), então o nível de confiança exigido é maior. Pergunta: existe uma saída, por exemplo exportar a equipe como código LangChain puro?
4. **Gravidade de dados.** Langfuse guarda seus traces; o Postgres guarda seus vetores; o OpenAI não guarda nada seu. Nós guardaríamos o catálogo, as equipes e as referências ao contexto. O que fica conosco e o que fica em arquivos do usuário?
5. **Tempo até o primeiro valor.** Todas resolvem uma dor aguda com poucas linhas. Referência: a Langfuse precisa de uma linha de configuração mais o handler. Qual seria a nossa versão, por exemplo "`tools = equipe.tools(); agent = create_agent(model, tools, middleware=equipe.middleware())`"?
6. **Modelo de negócio.** Os cinco usam modelos diferentes: tokens, open-core com nuvem, grátis com valor indireto, créditos, extensão aberta com ganho no hospedeiro. Ainda não decidimos se isto precisa de modelo de negócio.

### Perguntas novas que surgiram

| # | Pergunta | Resposta | Estado |
|---|---|---|---|
| Q5 | **Qual é o nosso ponto de encaixe principal no LangChain?** (provedor de tools, middleware de policy, resolvedor de contexto, store) | Ser um lugar só para configurar a fábrica: tools (inclusive MCP de terceiros), consumers e objetivos interligados, com LangChain, LangGraph e Langfuse funcionando sobre isso. | respondida |
| Q6 | **O produto é removível?** Existe um caminho de saída (exportar como código LangChain puro)? Isso ajuda ou prejudica a adoção? | Saída de emergência (eject para código LangChain puro) no backlog. Primeiro, pacote declarativo exportável. | proposta (backlog) |
| Q7 | **O que fica conosco e o que fica em arquivos do usuário?** (banco do catálogo, `context/`, traces) | Arquivos em `context/` e pacote exportável são do usuário; o banco indexa e referencia (caminho + digest). Traces ficam no Langfuse/LangSmith do usuário, se ligados. | respondida (proposta) |
| Q8 | **Qual é o "primeiro valor" em poucas linhas?** | Local-first: `langchain-seif` na CLI, sem servidor. Meta: uma equipe pronta conversando em poucos comandos. | em exploração |
| Q9 | **Precisamos de um modelo de negócio, ou isto é uma ferramenta do ecossistema SEIF?** | Adiado. | adiada |
| Q10 | **A observabilidade entra no produto?** (por exemplo, `CallbackHandler` do Langfuse ou LangSmith ligável por configuração, ao lado do journal do SEIF) | Sim: Langfuse ou LangSmith ligável por configuração por agente, com tags e metadados dos nossos conceitos. | respondida (proposta) |

## Anotações


### Rodada 2: Q5, invariantes, verticais e local-first

**Q5, resposta do dono:** o ponto de encaixe é ser **um lugar só para configurar a fábrica**: adicionar MCPs de terceiros e gerenciar cada agente e consumer, interligados, de modo que LangChain, LangGraph e Langfuse funcionem sobre isso. Aceito.

**Acréscimos aceitos pelo dono:**
- **MCP de terceiro é código não confiável.** Importar um servidor exige classificar o efeito de cada tool (`read` ou `write`) e liberá-la explicitamente. A fábrica nega por padrão.
- **Traces com os nossos conceitos.** Langfuse (ou LangSmith) ligado por configuração por agente, marcando cada trace com equipe, consumer, objetivo e o digest da policy.
- **Invariantes executáveis.** Transformar as invariantes do registro de governança (campos `id`, `statement`, `status`, `tier`, `forbids_patterns`) em checagens de preflight sobre as tools de um agente. Hoje são prosa mais regex; o mapeamento para efeitos de tool é novo e exige um campo de aplicação.

**Esclarecimentos do dono nesta rodada:**
1. **Não confundir um projeto de domínio com este produto.** O que importa aqui é o motor. Os projetos de domínio são instâncias, e o produto deve provar algo real ao usuário por baixo dos panos.
2. **Verticais.** A imagem de referência ("Como verticais usam o mesmo protocolo, sem forks") mostra um único modelo mental com tradução por domínio: Pod, Workspace, Memo → ratify, Cycle, Session, Seed, Pending e Memory viram, por exemplo, Departamento/Caso/Parecer/Fase/Pesquisa/Passagem/Prazo/Padrões (advocacia), ou Unidade/Protocolo/Ciclo/Chart-assist/Passagem de plantão (clínica). O front deve conseguir montar isso com o que a CLI do SEIF já tem, mais LangChain, LangGraph e Langfuse.
3. **Saída consumível.** O resultado da montagem deve poder ser consumido por outras aplicações.
4. **Consumers interagindo.** Perfis (consumers), cada um com uma função, interagindo entre si; o usuário acompanha no chat e explora cada um deles. O `seif room` pode existir por baixo dos panos, mas o chat do usuário é nosso.
5. **Local-first.** Quem tem a CLI usa sem passar por servidor, porque as informações são locais. Sugestão do dono: stdio. MCP também, se o usuário configurar.
6. **Foco.** O caso de domínio que serviu de exemplo na exploração fica em pausa e não é referenciado nos documentos.

**Leitura do assistente (aceita ou a discutir):**
- Chat via `seif room` para o usuário final: sem vantagem. O room fica como transporte/log local por baixo dos panos; a interface de chat, o endereçamento por consumer e o acompanhamento são nossos.
- Os papéis reutilizáveis de qualquer vertical são: catálogo de tools com efeito, policy negar-por-padrão, projeto de contexto, preflight e avaliação por modelo. O que muda por vertical é o **pacote de domínio**: tools, schema de saída, invariantes, conhecimento, vocabulário e conjunto de avaliação.
- Padrão recorrente que a fábrica deve favorecer: saída estruturada, verificação determinística no código (sem LLM), revisão humana (`interrupt`) e auditoria.
- Teste de generalidade ("regra de duas instâncias"): dois pacotes de domínio rodando no mesmo motor sem alterar o motor.

### Q11 (nova): a fábrica gera código ou executa agentes?

O dono não tinha certeza e pediu uma proposta.

**Proposta do assistente: híbrido, com o motor declarativo executando localmente e exportando pacotes.** A fábrica **não** gera código de projeto por padrão.

- A fábrica guarda a configuração (equipe, consumers, objetivos, tools, policy, invariantes, vocabulário, referências a `context/`).
- O **motor** interpreta essa configuração e executa os agentes. Roda como biblioteca, CLI (`langchain-seif`) e servidor MCP por stdio, sem servidor HTTP. O HTTP é uma camada opcional.
- O resultado é exportado como **pacote de equipe** declarativo (e como projeto SEIF ctx em `context/`), que outras aplicações consomem pela API, pela CLI ou por MCP.
- Uma **saída de emergência** (eject), como exportar para código LangChain puro, fica no backlog.

**Por quê:**
1. **Sem forks.** A imagem de referência pede "um único modelo mental, sem forks". Gerar código por vertical cria cópias que divergem; um motor único que interpreta configuração mantém um só comportamento.
2. **Governança precisa se propagar.** Uma correção de policy, de invariante ou de preflight no motor chega a todas as instâncias. Com código gerado, cada projeto precisaria ser regenerado e conferido.
3. **Local-first.** Biblioteca, CLI e stdio atendem quem usa a CLI sem servidor. Um painel SaaS obrigaria a ter servidor.
4. **Consumo por terceiros.** O pacote declarativo e a API/MCP são interfaces estáveis para outras aplicações.

**Alternativas:**

| Alternativa | Vantagem | Desvantagem | Quando faria sentido |
|---|---|---|---|
| A. Gerador de código (scaffold) | Cada projeto é dono do código; sem dependência do motor | Forks que divergem; sem governança depois que o código é editado; cada projeto reimplementa o preflight | Se os usuários exigirem alterar a topologia do grafo além da configuração |
| B. Serviço hospedado com painel (SaaS) | Administração central; UI única | Exige servidor; contradiz o uso local da CLI; custódia de dados e multi-inquilino | Se surgir a necessidade de administração centralizada |
| C. Híbrido (proposto) | Um motor, configuração declarativa, local-first, exportável | O motor vira dependência; exige um bom formato de pacote | Padrão |

Critérios para trocar de decisão: se duas ou mais instâncias precisarem mudar a topologia do grafo fora da configuração, adicionar o eject/scaffold; se for exigida administração central, adicionar o serviço hospedado sobre o mesmo motor.

Estado: **proposta aguardando aceite do dono.**

### Perguntas novas desta rodada

| # | Pergunta | Resposta | Estado |
|---|---|---|---|
| Q11 | A fábrica gera código ou executa agentes? | Proposta híbrida (ver acima) | aguardando aceite |
| Q12 | Como o pacote de domínio traduz o vocabulário (Workspace → Caso, Session → Atendimento)? | Proposta básica: mapa de rótulos por equipe, usado pela interface; sem alterar o modelo interno | proposta (requer aprimoramento) |
| Q13 | Como as invariantes viram regras checáveis? | Proposta básica: regras tipadas (efeito máximo, tools proibidas, aprovação exigida, só tools liberadas), importadas do registro e completadas à mão | proposta (requer aprimoramento) |

## Fechamento da rodada 2: o que vai para implementação

| # | Item | Estado | Destino |
|---|---|---|---|
| 1 | Classificação de efeito e liberação de MCP de terceiros (quarentena, classificar, liberar) | **Proposto para implementação** | S1.1, S2, S4, S5, S9 |
| 2 | Observabilidade por agente (Langfuse ou LangSmith) com tags e metadados dos nossos conceitos | **Proposto para implementação** | S5, S7 |
| 3 | Invariantes executáveis no preflight | **Proposto para implementação** (básico; requer aprimoramento) | S5, S6 |
| 4 | Núcleo sem servidor: domínio e runtime não importam FastAPI; CLI e MCP por stdio como padrão; HTTP opcional | **Proposto para implementação** | regra transversal, S10 |
| 5 | Consumers interagindo, com o usuário acompanhando e explorando cada um no chat | **Proposto para implementação** | S8, S9 |
| 6 | Pacote de equipe exportável e API de consumo por outras aplicações | **Proposto para implementação** | S9 |
| 7 | Vocabulário por vertical (mapa de rótulos) | **Proposto para implementação** (básico; requer aprimoramento) | S1.1, S9 |
| 8 | Fábrica híbrida (motor executa, pacote exporta, sem scaffold por padrão) | **Proposta do assistente, aguardando aceite** | S9, S10 |
| 9 | Eject para código LangChain puro | Backlog (requer aprimoramento) | Backlog |
| 10 | Valor do grafo de relações além de pré-condições (sugerir próxima tool, gerar rotinas) | **Em exploração** | sem destino |
| 11 | Modelo de negócio | **Adiado** | sem destino |
| 12 | SaaS multi-inquilino | **Adiado** | Backlog |
| 13 | Chat de usuário final via `seif room` | **Descartado como produto**; o room permanece como transporte local por baixo dos panos | S8 |
| 14 | Caso de domínio específico usado como exemplo | **Em pausa**, fora do escopo e dos documentos | sem destino |

## Rodada 3: `seed/`, entrega, generalidade e integrações

Pontos levantados pelo dono ao revisar a S2:
- Para que serve `seed/` e se esse tipo de material deve ser peça gerada pelo front para cada projeto de cada vertical.
- Qual é a entrega e a vantagem de usar o projeto; se ele é de fato agnóstico de vertical, inclusive no sentido do SEIF.
- Usuários podem trazer MCPs externos (por exemplo, um de cobranças) e ganhar alguma vantagem ao oferecer o produto como integração; os nossos processos (como o do `seed/`) poderiam ser ferramentas que oferecemos para o workflow ou para a gestão de contexto do projeto deles.
- Sessão e métricas no Langfuse; convivência com quem controla contexto pelo Context Hub da LangSmith.

Análise completa em [`docs/07-fontes-entrega-e-generalidade.md`](../docs/07-fontes-entrega-e-generalidade.md). Resumo:

1. **`seed/` é a entrada do catálogo.** Tem instantâneos gerados (HTML, sonda MCP) e julgamento curado (efeitos, equivalência de verbos). O valor está no julgamento.
2. **Deve ser generalizado, sim.** Qualquer fonte de ferramentas (CLI, MCP de terceiros, Python) precisa do ciclo capturar, classificar, liberar, detectar mudança. Proposta: manifesto de fonte versionado (`fontes/<id>/`), com `contrato_digest` que devolve a tool à quarentena se mudar. O pacote de equipe leva a classificação como proposta; a liberação não viaja.
3. **Agnóstico de vertical?** Por desenho, de domínio, sim. Não é agnóstico de SEIF: o contexto usa `seif ctx`, e room, journal e assinatura também. E ainda não está provado: existe uma única instância. Proposta de S11 (segunda instância com um MCP de terceiros simulado, sem alterar o motor).
4. **Entrega:** biblioteca, CLI e MCP por stdio, e pacote com API e front. Vantagem: governança local e declarativa de ferramentas de qualquer origem. Não compensa para um agente único com poucas ferramentas próprias e confiáveis.
5. **Oferecer a terceiros:** tools de governança (listar fontes, importar em quarentena, propor classificação, comparar contrato, preflight como gate, exportar pacote). **Nenhuma libera tool nem aprova escrita**: isso é de uma pessoa.
6. **Langfuse:** `session_id` = `thread_id`; `user_id` pseudônimo; tags e metadados com equipe, consumer, objetivo e digests; eventos de preflight e aprovação.
7. **Context Hub da LangSmith:** `pull_agent` e `push_agent` existem (verificado). Dois usos: o Hub como fonte de contexto (`ResolvedorHub`) para quem já controla contexto lá, e como destino de `context/`. Qual plano inclui o Hub: não verificado.

### Perguntas novas

| # | Pergunta | Resposta | Estado |
|---|---|---|---|
| Q14 | O julgamento de fontes (efeito, equivalência) deve ser um artefato versionado por projeto, além de estar no banco? | Sim, como manifesto de fonte (`fontes/<id>/`) | proposta |
| Q15 | Como provar que o produto é agnóstico de vertical? | Segunda instância sem alterar o motor (S11) | proposta |
| Q16 | O que oferecemos a terceiros como ferramenta, e o que nunca oferecemos? | Governança, preflight e exportação; nunca liberar, aprovar ou mudar policy | proposta |
| Q17 | Como convivemos com quem usa o Context Hub? | `ResolvedorHub` (pull) e push de `context/`; o Hub não governa tools | descartada (sem LangSmith) |

### Fechamento da rodada 3

| # | Item | Estado | Destino |
|---|---|---|---|
| 15 | Manifesto de fonte e `contrato_digest` com deriva | **Aceito pelo dono** | S4, S9 |
| 16 | Tools de governança para terceiros, sem poder de liberar | **Proposta, aguardando aceite** | S10 |
| 17 | Langfuse com sessão, usuário pseudônimo e eventos | **Proposta; Langfuse é a única observabilidade (decisão do dono)** | S7 |
| 18 | Segunda instância para provar a generalidade | **Aceito pelo dono** (agora sem o SEIF) | S11 |
| 19 | `ResolvedorHub` (Context Hub da LangSmith) | **Descartado por custo**; o resolvedor sem SEIF virou requisito da S11 | — |
| 20 | Efeito presumido `write` para tudo que não foi revisado | **Regra a aplicar** (correção da revisão da S2.1) | S2.1 |

## Rodada 4: adaptadores, Langfuse e S3

Decisões do dono:
1. **Manifesto de fonte, `contrato_digest` e pacote com propostas de classificação:** aceitos.
2. **SEIF como adaptador, não como requisito.** Contexto, auditoria, transporte e assinatura devem ser rotinas padrão que o front traz ligadas, mas que o usuário pode desligar ou trocar por um adaptador próprio. Pergunta do dono: por que seriam obrigatórios? Não são: o argumento anterior (o SEIF ctx já compila contexto) justifica o **padrão**, não a obrigação. A dependência passa a existir só no adaptador padrão.
3. **S11 aceita**, agora com a exigência de rodar sem o SEIF.
4. **Sem gastar com a LangSmith.** Observabilidade só com Langfuse (camada gratuita na nuvem ou hospedagem própria). O Context Hub da LangSmith não será integrado.

Consequências registradas:
- Portas e adaptadores: `contexto` (`seif-ctx` | `pasta` | `desligado`), `auditoria` (`seif-journal` | `arquivo` | `desligado`), `transporte` (`memoria` | `seif-room`), (sem porta de assinatura, Q29). Escolha em `equipe.adaptadores`.
- Adaptador próprio executa código: só por lista permitida do **operador**, nunca por campo de API.
- As capacidades `ctx_projeto` e `binario node >= 24` deixam de ser obrigatórias por padrão e passam a depender do adaptador `seif-ctx`.
- O preflight avisa se `LANGSMITH_TRACING` estiver ativo, porque a LangChain enviaria traces a um serviço pago.
- Pergunta nova **Q18**: contrato exato das portas (o que cada adaptador recebe e devolve). Fica como "requer aprimoramento" até a S6.

Revisão da S3 (registrada em `docs/05-sprints.md`, seção "Revisão da entrega da S3"): dois defeitos P0 (a API não persiste com a sessão real por falta de `commit`; `static/` fora do git quebra o import em uma cópia limpa) e demandas pendentes (referências de engine por equipe; servidores MCP e liberação com a regra 9; 422 padronizado; paginação).

## Rodada 5: transporte, Carimbo e importação guiada

Pontos do dono:
1. Quais são as opções de transporte entre consumers, por que a recomendada é a melhor, e se há algo nativo do LangGraph. Concordou com o `seif-room` só entre processos diferentes, e pediu que isso conste do roadmap.
2. Usar a estrutura do **Carimbo** (`../carimbo`) como outra vertente. O dono havia criado um contexto simples no Context Hub (persona "Jornalista"), cujo texto está nos `AGENTS.md` do projeto.
3. Aproveitar o fluxo de migração/importação do `seif-context-workstation` para extrair um início guiado de montagem de projeto.

Análise (detalhes em `docs/04`, "Opções de transporte", e `docs/07`, seções 8 e 9):

- **Transporte.** O nativo do LangGraph existe e é o padrão: consumers como nós ou subgrafos, handoff por `Command(goto=..., update=..., graph=Command.PARENT)`, estado persistido pelo checkpointer e `interrupt` para aprovação (verificado no ambiente: `Command`, `Send`, `interrupt` e `RemoteGraph`). Entre processos: `seif-room` (existe, local, sem servidor, aceita agentes externos, mas sem privacidade e dependente do `seif`), caixa de correio em SQLite (futura, sem SEIF), `RemoteGraph` (exige servidor LangGraph; custo e licença não verificados) e corretor ou A2A (fora do plano).
- **Carimbo como instância B.** Tem 6 personas (`agents/<persona>/AGENTS.md`, 69 linhas cada; só 5 linhas mudam entre elas, o resto é texto comum) e um MCP com 33 tools (verificado com `tools/list` público; 18 com `readOnlyHint=true`). Encaixa em: persona = consumer; texto comum = política compartilhada; limites da rodada = `max_chamadas`; "Nunca fazer" = invariantes; aprovação na `/mesa` = `aprovacao='humana'`.
- **Descoberta de modelo.** `efeito` binário é grosso demais. `ponderar` é escrita com efeito imediato (sem aprovação), enquanto `propor_afirmacao` é escrita que só cria rascunho para revisão humana. Proposta: `aprovacao` (`humana`/`nenhuma`) ao lado de `efeito`, uma invariante `escrita_exige_aprovacao` e `saida_nao_confiavel` para conteúdo de terceiros. Anotações do servidor (`readOnlyHint`) são auto-declaradas: só viram sugestão. Note que 15 tools do Carimbo não têm `readOnlyHint`, incluindo `novidades`, que só lê.
- **Importação guiada.** O `seif ctx migration scan` devolve um inventário só com metadados e o `plan` devolve um plano com digest e riscos (verificado sobre `../carimbo`, somente leitura, nada criado). O `apply` gera um projeto vazio, sem copiar fatos. Falta o que é nosso: reconhecer personas, separar o texto comum do próprio, extrair limites e regras, e declarar a fonte MCP. Proposta de fluxo em cinco etapas.
- **Cuidado.** O Carimbo é um serviço em produção. Testes só offline (simulador do `tools/list` capturado); contra o serviço real, no máximo leitura.

### Perguntas novas

| # | Pergunta | Resposta | Estado |
|---|---|---|---|
| Q19 | Qual o transporte padrão entre consumers e quando entra o `seif-room`? | Padrão `memoria` (nativo do LangGraph); `seif-room` só entre processos | aceito |
| Q20 | O tema da instância B é o Carimbo? | Proposta: sim, montado pelo fluxo de importação | aguardando aceite |
| Q21 | O efeito binário basta? | Não: `aprovacao` e `saida_nao_confiavel` | proposta |
| Q22 | Como adaptar a migração do SEIF? | Reaproveitar `scan`/`plan`; importador próprio de personas, regras e fontes | proposta |

### Fechamento da rodada 5

| # | Item | Estado | Destino |
|---|---|---|---|
| 21 | Transporte `memoria` por padrão e `seif-room` só entre processos | **Aceito** | S8 |
| 22 | Carimbo como tema da S11 | **Proposta, aguardando aceite** | S11 |
| 23 | Modelo de efeito com `aprovacao` e `saida_nao_confiavel` | **Proposta** | S4, S5 |
| 24 | Fluxo guiado de importação (reaproveita `scan`/`plan`) | **Proposta** | S6, S9 |
| 25 | Transportes C, D e E | **Backlog** | — |

## Rodada 6: decisões e política de credenciais

Decisões do dono: transporte **A** (nativo do LangGraph, `memoria`); modelo de efeito com `aprovacao` e `saida_nao_confiavel` **aceito** (a S4 apaga e recria o banco); S3.1 autorizada e entregue.

Pedido de testar online as tools e de obter do banco do Carimbo a chave para "usar todas":
- **Não extraímos credenciais de servidores de produção.** Verificado no código do Carimbo: o token de agente é guardado só como hash (`tokenHash`); não há chave a recuperar. O caminho previsto pelo próprio projeto é o dono emitir o token em `/agentes`. Proposta: um agente **de teste** dedicado e revogável, token em `CARIMBO_AGENT_TOKEN`.
- **"Usar todas" = catalogar e classificar as 33.** Chamar todas em produção não: `ponderar` publica na hora.
- **Testes online feitos hoje (só leitura, sem token extra):** `tools/list` do Carimbo (33 tools, público) e, no `seif mcp serve` com a sessão do `seif login`, `list_pods` (engine) e `runtime_identity` (local). As 54 tools não têm anotações; o efeito vem de `seed/efeitos.yaml`.
- **Radar econômico:** o diretório `radarEconomico` é um workspace SEIF (seu `AGENTS.md` manda o agente chamar `session_orient`, tool do `seif mcp serve`). Pelo que li, ele **usa** as 54 tools, não as fornece. Pergunta ao dono: era isso que se queria dizer, ou há um MCP próprio do radar?

Fechamento: itens 21 e 23 (transporte e modelo de efeito) **aceitos**; item 22 (Carimbo como S11) continua aguardando aceite.

## Rodada 7: economia do Carimbo e projeção do catálogo

Correção de entendimento: a pergunta "as 54 tools são do radar econômico?" foi mal interpretada por mim. O `radarEconomico` é o **nexus** (pasta de governança com store) do trabalho de economia; o código está no repositório do Carimbo. O dono apontou que a `master` ou a `development` devem ter a seção de economia (Copom, indicadores; o "B1" citado pelo dono não foi identificado nos artefatos lidos).

Verificado (somente leitura):
- **Não se perdeu no git.** `src/economia/` e as tools de investigação e economia estão em `master` e `origin/master` (`d4b8d4d`) e em `development` local (`415ea74`); commits `f42650c` e `b554dd6` (29/11). `origin/development` (`87edd2a`) não tem.
- **A produção não tem.** O MCP público responde 33 tools; a `master` registra 45. Faltam 12: as 10 de economia e investigação (`acontecimento_detalhe`, `agenda_economica`, `assunto_contexto`, `assuntos_buscar`, `documento_diff`, `focus_consultar`, `focus_vs_realizado`, `fonte_consultar`, `fontes_buscar`, `serie_economica`), `propor_contribuicao` e `tema_contexto`. A imagem implantada é `carimbo:fix-20261121T203937Z`.
- As 10 de economia são anotadas como leitura e leem só o armazenamento local.

Consequência: a fonte da S11 vem da `master`, e o teste online roda numa **instância local** do Carimbo, sem risco à produção.

Ideia do dono: as funções de listagem e contagem do serviço podem ser uma **capacidade de projeção e perspectiva de contexto**, já que a camada 3 está organizada e sem relação com a camada 1. Proposta registrada em `docs/07`, seção 11: perspectivas `catalogo`, `ferramentas_do_consumer` e `lacunas`; somente leitura; com digest; a perspectiva do agente só mostra o que ele pode usar.

### Fechamento da rodada 7

| # | Item | Estado | Destino |
|---|---|---|---|
| 26 | Fonte do Carimbo a partir da `master` (45 tools) e testes numa instância local | **Proposta** | S11 |
| 27 | Projeção do catálogo como perspectiva de contexto | **Proposta** | S5, S10 |
| 28 | Reimplantar a produção do Carimbo com a economia | **Fora do escopo** (decisão do dono, no projeto do Carimbo) | — |

## Rodada 8: fontes, módulos e a sessão de composição

Pontos do dono: o que é cada arquivo de `fontes/seif/`; se o front deve cadastrar integrações e módulos (verticais como o Carimbo); se uma vertical nova deve gerar um HTML e reusar o script de extração; se os campos dos YAML viram configuração do usuário e alimentam o banco; módulos que chamam clientes locais (`gh`) dentro do fluxo do MCP do Carimbo e do SEIF; policy, invariantes e capacidades por módulo; o que é a quarentena; subdividir `catalogo-html.json`; padrão compatível com LangChain e LangGraph.

Análise completa em [`docs/08-toolkits-fontes-e-composicao.md`](../docs/08-toolkits-fontes-e-composicao.md). Resumo:
1. **Sim ao cadastro de fontes e módulos no front.** O SEIF é o módulo padrão.
2. **Não ao HTML para fontes novas.** O HTML é visão e bootstrap da fonte `seif`; fonte nova gera dados (manifesto).
3. **Cada YAML vira uma tela** (cadastro, sondagem, classificação, equivalências). Fonte da verdade nos arquivos; o banco é o índice.
4. **Fonte `cli` declarativa** para `gh` e afins, com binário de uma lista permitida do operador. O risco é o mesmo do P0 e do P1, então o endurecimento é escrito de forma genérica.
5. **Composição só estreita:** policy pelo menor limite; invariantes e capacidades em união.
6. **Quarentena** é o estado inicial e de retorno (deriva de contrato, servidor fora de `liberado`); nega por padrão.
7. **Dividir `catalogo-html.json`** (275 KB, 10.087 linhas, 518 nós) por categoria; o monólito sai do git.
8. **Padrão:** `StructuredTool` e `tools/list` do MCP para tools; não há padrão conhecido para módulo e governança (o registro MCP e o A2A não foram verificados).

### Perguntas novas

| # | Pergunta | Estado |
|---|---|---|
| Q23 | O nome "módulo" serve? | respondida: Toolkit |
| Q24 | Renomear `servidor_mcp` para `fonte` agora? | respondida: sim |
| Q25 | Um banco por projeto? | respondida: sim |
| Q26 | Fonte `cli` mínima antes da S6? | respondida: junto à S5.1 |
| Q27 | Arquivos como fonte da verdade? | respondida: sim, com release para o cliente |

### Fechamento da rodada 8

| # | Item | Estado | Destino |
|---|---|---|---|
| 29 | S5.1: P0 e P1, de forma genérica por fonte | **Obrigatório** | S5.1 |
| 30 | Divisão do catálogo e `efeitos.yaml` unificado | **Proposta** | S5.2 |
| 31 | Fonte, módulo, projeto e composição com herança | **Proposta, aguarda respostas Q23 a Q27** | S5.2, S9 |
| 32 | Fonte `cli` declarativa (`gh`) | **Proposta** | S5.2 |

## Rodada 9: nome, projeto por cliente, nexus e release

Respostas do dono:
1. **Nome:** o que melhor se encaixa no ecossistema LangChain e LangGraph. **Escolha: Toolkit** (`BaseToolkit`, método `get_tools()`, verificado). "Skill" dos Deep Agents é uma pasta de instruções (`SKILL.md`), não um conjunto de tools. Projeto = *application* do LangGraph.
2. **`servidor_mcp` vira `fonte`:** aceito.
3. **Banco por projeto:** aceito. O dono pediu revisar como o `coord-ai-workstation` e o `seif-context-workstation` tratavam a store como nexus, sem importar a nomenclatura do SEIF.
4. **Fonte `cli` mínima junto à S5.1:** aceito.
5. **Fonte da verdade:** o dono não quer um projeto com vários toolkits de clientes diferentes; quer **um projeto novo por cliente**, com os toolkits que ele precisa, e a **aplicação do cliente integrando de forma simples** segundo LangGraph, LangChain e Langfuse.

Análise (`docs/08`, seções 10 e 11):
- **Nexus:** é uma pasta de projeto declarativa (`seif.yaml`, `agents/`, `connections/`, `knowledge/` e artefatos de governança de desenvolvimento). Ideias que valem: projeto com identidade, store, build e autorização próprios; **compor é referenciar, sem conceder autoridade**; publicar exige **build fixado e verificado**; conexões são declarações em arquivo; ambientes. O que não levamos: `plans/`, `tasks/` e `handoffs/` (governança do desenvolvimento, não runtime).
- **Encaixe:** projeto = *application* do LangGraph; fonte = conexão MCP ou CLI; toolkit = `BaseToolkit`; equipe = grafo multiagente; release = versão fixada.
- **Resposta ao item 5:** os arquivos do projeto são a fonte da verdade; o banco é o índice do estúdio; a aplicação do cliente **não usa estúdio, banco nem API**: carrega um **release** (imutável, com digest, sem segredos, só nomes de variáveis). Caminho principal sem custo: `carregar(release)` na biblioteca. `langgraph.json` exportado é compatibilidade opcional, com cuidado de custo (a doc do servidor local usa uma chave da LangSmith e `langgraph up` pede licença; não verificado em detalhe).

### Perguntas novas

| # | Pergunta | Estado |
|---|---|---|
| Q28 | Caminho principal de integração: importar a biblioteca, com `langgraph.json` de primeira classe? | **Sim** (dono) |
| Q29 | O release deve poder ser assinado? | **Não** (dono): `seif sign` é ferramenta opcional do toolkit `seif`; integridade = digest |
| Q30 | Clientes não Python: como entregar? | **A primeiro**; B em análise com o Workstation; sem TS |

### Fechamento da rodada 9

| # | Item | Estado | Destino |
|---|---|---|---|
| 33 | Nome Toolkit; `fonte`; banco por projeto; fonte `cli` mínima | **Aceito** | S5.1, S5.2 |
| 34 | Projeto por cliente; release como unidade de entrega; `carregar(release)` | **Proposta** | S5.2, S9, S11 |
| 35 | Aplicação cliente de exemplo no teste da S11 | **Proposta** | S11 |

## Rodada 10: LangSmith, `langgraph.json`, assinatura e clientes não Python

- **Q28 respondida:** biblioteca como caminho principal; `langgraph.json` + `graph.py` de primeira classe e sincronizáveis. Sem LangSmith (`langgraph dev` pede chave, verificado na doc).
- **Q29 respondida: não.** Sem adaptador `assinatura`; integridade = digest.
- **Q30 respondida:** Carimbo e leitor-processual são só exemplos (nenhuma vertical entra no repositório); começar pela biblioteca (A); sem runtime TypeScript; serviço (B) em análise com o `seif-context-workstation`, que já tem Build, Runtime e gateway de tools e reserva "integrations.langchain-native" como futuro. Detalhes em `docs/08`, seção 13.

## Rodada 11: S5.1 revisada e spike do Workstation

- **S5.1 entregue** (e831271, 3b13b00): ruff limpo, 64 testes passam, testes cobrem token, allowlist, 502 padronizado, injeção de opções, `VERBOS_DESTRUTIVOS` derivado e fonte `cli` com binário falso. O resíduo do adaptador foi removido na S5.1.1.
- **Spike no papel:** `docs/09-mapeamento-release-workstation.md`. Cuidado de vocabulário: `source` do Workstation = conhecimento (nosso contexto), não a nossa `fonte`. Recomendação: exportador unidirecional na S9; adaptador `workstation-runtime` depois de decidir executor e aprovação.
- **Contrato do framework como fonte da verdade (dono):** `max_chamadas` e `timeout_ms` já existiam no nosso modelo (o doc 09 estava errado e foi corrigido); campos mapeados às primitivas `ToolCallLimitMiddleware`, `HumanInTheLoopMiddleware`, `TimeoutPolicy` (por nó, não por tool), `ToolRetryMiddleware`; bloco `runtime` de versões no release.
- **Contrato de execução (rodada 11b):** `max_chamadas` por execução, `max_chamadas_thread` opcional; retry só em `read`; `desconhecido` como terceiro estado; executor X; `aprovacao_por`; `idempotencia: registro` com `call_id` = `tool_call_id`. Fato novo: `interrupt` reexecuta o nó desde o início. Sprint S5.3.
- **Agnosticismo (rodada 11c):** o Workstation é um adaptador; núcleo sem regra de consumidor; porta `integracao` + `extensoes` namespaced. Experimento `@task`: memoriza concluído, repete se morre dentro. `aprovacao_por` removido.
- **S5.2a aceita (rodada 11d):** cinco recomendações aceitas (processo único por projeto, descoberta por diretório, dois bancos, `seif` copiado, toolkit com filtro). Incoerência achada: docs usam `langchain_seif.*` e o código é `app/`; renomear no item 0 da S5.2a.
- **Renomeação (rodada 11e):** o projeto passa a ser `langchain-seif` (repositório existente do dono, privado, POC de callback/guardrail). Docs renomeados; código e pastas físicas esperam o fim da S5.3. Ver `docs/11`.
- **Rodada 12:** framework × projeto separados (um projeto por cliente; o framework não carrega dado de cliente); código antigo do `langchain-seif` descartado (fica no histórico/tag); renomeação aplicada (pacote `langchain_seif`, CLI `langchain-seif`, `.langchain-seif/`, nexus `langchain-seif-nexus`); S5.3 entregue; S5.2a em andamento.
- **Layout `src/` (rodada 12b):** aceito; itens 8a (layout) e 8b (semente como dado do pacote) na S5.2a.
- **Revisão S5.2a (rodada 13):** P1 validação de toolkits (500 e nome vazio), P2 toolkit `seif` vazio no projeto novo, P3 `.gitignore`; S5.2b dividida em b e c.
- **S5.2 dividida** em S5.2a (projeto, banco por projeto, Toolkit) e S5.2b (o restante).

## Resultado final

Registrado no journal do nexus ao encerrar a rodada 2.
