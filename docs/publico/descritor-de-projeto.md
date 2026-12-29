# Descritor de projeto (`langchain-seif.project-descriptor.v2`)

`uv run langchain-seif projeto descrever [--projeto PASTA] [--sem-preflight] [--formato v2|v1]` e `GET /api/projeto/descritor` entregam, em JSON e só para leitura, o resumo de um projeto para quem vai exibi-lo ou gerenciá-lo. Junto com o [grafo de recursos](grafo-de-recursos.md), é tudo o que um renderizador precisa saber sem conhecer o framework por dentro. Nada é gravado, e **nada é criado**: num checkout novo, sem `.langchain-seif/`, a leitura não cria a pasta nem o SQLite e não roda `init_db()`; o banco, quando existe, abre em modo somente leitura. O JSON Schema é [`ProjectDescriptor.v2.schema.json`](../ProjectDescriptor.v2.schema.json).

| Campo | O que é |
|---|---|
| `formato` | `langchain-seif.project-descriptor.v2` |
| `projeto` | `id` ([estável](ids-estaveis.md)), `ref` (v2: o `project.ref` que as views do projeto precisam ter, `project:lcs:<nome>`), `nome`, `formato_versao` e `seif_habilitado`, do `projeto.yaml` |
| `tipo` | `unitario` ou `composto` (há `membros.yaml`) |
| `membros[]` | Projetos membros (`id`, `caminho`, `digest_esperado`, `papel`); vazio num projeto unitário |
| `destinos[]` | `execucao.destinos` do `projeto.yaml`, com `id` |
| `equipes[]` | `id`, `db_id`, `nome`, `consumers[]` (`id`, `db_id`, `agente`, `consumer_id`, `objetivos[]` com `id`, `db_id`, `nome`) e o `preflight` (estado da equipe e de cada agente) |
| `aceites.pendentes` | Arquivos de segurança sem aceite local ou alterados depois dele |
| `tools` | Contagem por liberação (`liberado`, `quarentena`, `bloqueado`), `obsoletas` e `nao_classificadas` |
| `releases[]` | Pastas em `releases/`, com `id` (o do `seif`), `integridade_interna` (o release confere consigo mesmo) e, quando confere, `digest_declarado` e `policy_digest` |
| `pendente[]` | O que falta, com `tipo` (`aceite`, `preflight`, `liberacao`, `classificacao`), `ref` e `motivo` |
| `unknowns[]` | O que não pôde ser apurado, como `{code, detail}` (vocabulário abaixo) |
| `operations[]` | As operações que o projeto declara (seção abaixo) |
| `views[]` | As views `seif.view.v1` do projeto (seção abaixo) |

O `digest_declarado` de um release é o que ele próprio declara, conferido só quanto à integridade (digest do `release.json` e `sha256` de cada artefato). A âncora de confiança continua vindo de fora: `carregar(pasta, digest_esperado=...)`.

O preflight é o mesmo do comando `preflight` e respeita os mesmos timeouts. Num projeto com composição declarada, ele pode consultar o `seif` para planejar a composição; use `--sem-preflight` (na rota, `?preflight=false`) quando só a estrutura interessa.

## Ids

Equipes, agentes, objetivos, membros, destinos, releases e o próprio projeto têm `id` no formato `lcs:<projeto>/<kind>/<slug>`, iguais aos do grafo e estáveis entre `projeto reconstruir`. O id de um release é a exceção: segue o `seif` (`lcs:<projeto do release.json>/<64 hex do digest>`). O inteiro do banco só aparece em `db_id`, como informação. Ver [Ids estáveis](ids-estaveis.md).

## `unknowns` com código

Cada item é `{"code": "...", "detail": "..."}`. O `code` é estável e fechado; o `detail` é o texto para pessoas e pode mudar. Um código novo é mudança de formato.

| `code` | Quando |
|---|---|
| `BANCO_AUSENTE` | O banco local (`.langchain-seif/projeto.sqlite`) não existe (checkout novo). Equipes, tools e aceites só aparecem depois que o projeto é aberto; nada foi criado |
| `BANCO_ILEGIVEL` | O banco existe, mas não pôde ser lido (esquema antigo ou arquivo inválido). A saída traz só o que vem dos arquivos |
| `PREFLIGHT_NAO_EXECUTADO` | O preflight não rodou (`--sem-preflight`, `?preflight=false`) |
| `MEMBROS_INDISPONIVEIS` | `membros.yaml` inválido, pendente de aceite ou sem banco para conferir o aceite |
| `DESTINOS_INVALIDOS` | `execucao.destinos` do `projeto.yaml` é inválido |
| `RELEASES_ALEM_DO_LIMITE` | Há mais de 50 releases; só os 50 primeiros são listados |
| `CONTEXTO_AUSENTE` | O contexto de um objetivo não está em `context/` (grafo; outro adaptador ou ausente) |
| `FLUXO_AUSENTE` | Um perfil cita um fluxo sem o arquivo `fluxos/<id>.yaml` (grafo) |
| `EXECUCAO_ILEGIVEL` | Um arquivo em `.langchain-seif/execucoes/` não é um registro legível (lista de `/api/execucoes`) |
| `VIEWS_ALEM_DO_LIMITE` | Há mais de 32 arquivos em `views/`; só os 32 primeiros entram em `views[]` |
| `ID_DUPLICADO` | Dois recursos diferentes geraram o mesmo id; só o primeiro entra no grafo |

## `views[]`

Lista os `views/*.view.yaml` e `*.view.json` do projeto (até 32), só leitura e sem criar nada. Cada item traz `arquivo`, `id`, `versao`, `titulo`, `digest` (`H(J(valor))`, o mesmo para o YAML e o JSON do mesmo valor), `valida` e `codigos` (os códigos da spec que o servidor aplica: `SCHEMA` e `R1` a `R7`, `R12`, `R14`, `R15`; as regras que precisam do catálogo do player ou do registro de source types, R8 a R11 e R13, ficam com o player), `aceite_local` e, quando válida, o `manifesto`. Uma view que declara exposição de evidências (`exposure.evidence` diferente de `none`) é **arquivo de segurança**: depois de gravada ou editada, aparece em `aceites.pendentes` até `langchain-seif projeto aceitar --arquivo views/<id>.view.yaml --motivo "…"`. Uma view sem essa declaração não precisa de aceite. A view nunca entra no digest de um release.

A escrita é `PUT /api/projeto/views/{id}` (operador): corpo `{"manifesto": {...}, "digest_esperado": "sha256:…"|null}`; o servidor confere o tamanho (R2) antes de qualquer validação, valida, recusa `version` que diminui e `project.ref` diferente do `projeto.ref` do descritor (422, código `PROJECT_REF`), e grava `views/<id>.view.yaml`. `GET /api/projeto/views/pacote` e `langchain-seif projeto views exportar --saida PASTA` montam o pacote `seif.view-app.v1` (views, source types exigidos por id, versão e digest, sem credencial e sem caminho absoluto). Os source types `langchain-seif.*` estão em [`docs/view/source-types/`](../view/source-types/).

## `operations[]`

O projeto declara o que sabe fazer; quem consome (uma view, um painel) só referencia `{source, id}` e nunca inventa uma operação. Cada item:

| Campo | Valores |
|---|---|
| `id` | Estável, `<dominio>.<acao>` (`aprovacao.decidir`, `comando.atualizar`, `projeto.descritor.ler`) |
| `effect` | `read` (não grava nada), `write_local` (grava no projeto), `write_remote` (grava fora da máquina) ou `approve` (decide uma escrita pendente) |
| `gate` | A autoridade mínima: `none`, `operator` ou `approver`. Para `effect: read` em HTTP, `operator` aceita também o token de observador (a leitura de aprovações tem `gate: approver`; `roles` diz que consumidor, observador e aprovador a leem). Vale para o bind padrão (loopback); fora dele toda rota fora do consumo exige o operador |
| `roles` | Os papéis cujo token a superfície aceita de fato: `operator`, `observer`, `approver`, `consumer` |
| `availability` | `available` ou `unavailable` (este vem com `reason_code`). Hoje tudo o que está declarado existe e está `available` |
| `surface` | A rota HTTP (`POST /api/aprovacoes/{aprovacao_id}/decidir`) ou o verbo da CLI (`langchain-seif projeto diff`) |

A decisão de uma aprovação, por exemplo, é `aprovacao.decidir`: `effect: approve`, `gate: approver`, `roles: ["approver"]`, superfície `POST /api/aprovacoes/{aprovacao_id}/decidir`. A lista cobre as leituras do projeto, as execuções, as aprovações, o catálogo (as 17 escritas REST e a classificação), as fontes, os toolkits, os perfis, as ligações, os fluxos, o pacote de equipe e os verbos de CLI de projeto e release. Os chats (papel consumidor) ficam fora desta versão. Um teste confere cada rota HTTP declarada contra o OpenAPI.

## Formato v1

`--formato v1` emite o descritor anterior (`langchain-seif.project-descriptor.v1`) por uma versão: `equipes[].id` é o inteiro do banco, `consumers[].objetivos` é a lista de nomes, `unknowns` é a lista de textos e não há `id` nos demais itens nem `operations`. A rota HTTP só emite v2. Quem lê o v1 deve migrar: o inteiro do banco muda em `projeto reconstruir`.

## Projeto composto e token por projeto

Um projeto composto declara `membros.yaml` na raiz, com uma lista de objetos contendo
`caminho`, `digest_esperado` e `papel`. Cada caminho é relativo ao projeto e aponta para
um release existente. O arquivo é uma proposta de segurança: revise-o e execute
`projeto aceitar --arquivo membros.yaml --motivo ...` antes de construir o composto.
O release composto fixa as referências e digests dos membros, sem copiar seu conteúdo;
a carga verifica cada âncora e mantém as ferramentas e a autoridade de cada projeto
isoladas. Alterações e remoção de `membros.yaml` também exigem aceite.

O operador pode configurar um token por projeto em `.langchain-seif/operator-token`.
Quando esse arquivo existe, seu conteúdo substitui o `OPERATOR_TOKEN` global para o
projeto ativo; proteja-o como segredo e não o inclua em modelos ou releases.
