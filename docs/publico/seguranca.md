# Guia de segurança

## Negação por padrão

- Toda tool importada nasce em `quarentena`, sem efeito classificado, `write`, com aprovação humana, uma chamada e registro de intenção. Anotações MCP (`readOnlyHint`) e efeitos declarados num manifesto são só **proposta**.
- Liberar exige o efeito classificado e o token de operador (CLI com `OPERATOR_TOKEN` ou `PATCH /api/comandos/{id}` com `X-Operator-Token`).
- Mudar o `efeito` de uma tool por `PUT /api/comandos/{id}` não rebaixa nada em silêncio: a classificação é zerada (`efeito_classificado=false`), uma tool liberada volta à `quarentena` (com registro em `liberacoes.yaml`) e só o `PATCH` do operador a reclassifica e a libera de novo.
- Mudou o contrato de uma tool (nome, descrição ou esquema), ela volta à quarentena na reimportação ou na reconstrução.
- A fonte também tem estado; tool MCP de fonte não liberada não roda.

## Execução

- Escrita (`efeito: write`) só depois de aprovação humana, no grafo, antes do despacho; a rejeição não executa. Quem decide é o **aprovador**, com credencial própria, e o despacho confere o digest dos argumentos e consome a aprovação uma única vez ([Aprovações de escrita](aprovacoes.md)).
- `max_chamadas` por tool e por thread, `retry` só em leitura, `call_id` com registro de intenção e estado `desconhecido` quando a resposta não chega.
- Saída de tool externa é dado não confiável; o contexto vai ao modelo num envelope `<untrusted-context>` com `<` escapado.
- O binário de uma fonte só roda se estiver na lista permitida (`FONTES_COMANDOS_PERMITIDOS`), sem shell, com ambiente mínimo e flags declaradas; flags proibidas por fonte são recusadas.

## Aceite local

`liberacoes.yaml`, `efeitos.yaml` das fontes, os fluxos, `membros.yaml` e `aprovadores.yaml` são **arquivos de segurança**. Gravados pela CLI ou pela API com token, ficam aceitos; editados por fora (outro editor, um merge, outra ferramenta), ficam `pendente_de_aceite` e bloqueiam o preflight até `projeto aceitar --motivo ...` com o token de operador. `projeto diff` mostra a diferença sem escrever.

## Papéis e tokens

| Papel | Cabeçalho | Pode |
|---|---|---|
| Operador | `X-Operator-Token` | liberar, classificar, aceitar, importar, editar perfis, fluxos e ligações |
| Consumidor | `X-Consumer-Token` | criar chats, mandar mensagens, retomar (despacha o que o aprovador decidiu), ler eventos e aprovações; `executar_comando` no MCP |
| Aprovador | `X-Approver-Token` | decidir escritas pendentes (`POST /api/aprovacoes/{id}/decidir`) e ler aprovações; cadastrado por `projeto aprovador adicionar` |
| Observador | `X-Observer-Token` | só ler o descritor, o grafo, as execuções (`GET /api/projeto/descritor`, `/api/projeto/grafo`, `/api/execucoes`) e as aprovações (`GET /api/aprovacoes`, `/api/aprovacoes/{id}`); configurado em `OBSERVER_TOKEN`; nunca escreve |

Os tokens são comparados em tempo constante, nunca valem no lugar um do outro, e tokens iguais são configuração inválida (o servidor não sobe, e a rota responde 503). Um token válido de **outro papel** numa rota que não é dele recebe 403 `PAPEL_INVALIDO`; sem token ou com token errado, 401. O token de aprovador não é guardado: `aprovadores.yaml` tem só o SHA-256, e o arquivo exige aceite local como os demais arquivos de segurança.

O token de operador por projeto fica em `.langchain-seif/operator-token`. O arquivo precisa ser regular (symlink é recusado) e **sem acesso de grupo ou de outros** (`chmod 600`); com qualquer bit em `0o077` o token é recusado. `langchain-seif projeto token gerar` cria o token (`secrets.token_urlsafe(32)`, gravado com `O_EXCL` e modo 0600) e o mostra uma única vez; se o arquivo já existe, recusa, e `--rotacionar` troca o token depois de pedir confirmação. O token nunca vai a log nem a journal.

## Escritas da API REST, em qualquer bind

Toda escrita do catálogo (`POST`, `PUT` e `DELETE` de categorias, subgrupos, comandos, relações, equipes, grupos, agentes, objetivos, capacidades e invariantes, e as associações entre eles) exige `X-Operator-Token` **também no loopback**. Antes só as exigia fora dele, e uma página web ou um processo local mudava policy, invariantes, `engine_url` e `token_ref` sem credencial. As leituras do catálogo continuam abertas no loopback (e com operador fora dele). A lista das operações, com efeito e portão, vem em `operations[]` do [descritor](descritor-de-projeto.md#operations).

`PUT /api/equipes/{id}` aceita `engine_url` e `token_ref` só do operador, e `token_ref: env:<VAR>` só com `VAR` na lista permitida: `SEIF_ENGINE_TOKEN` mais o que o operador acrescentar em `TOKEN_REF_ENV_PERMITIDAS` (lista JSON no ambiente). Qualquer outro nome (`OPERATOR_TOKEN`, `LLM_API_KEY`, ...) é 422; o `file:` segue confinado a `~/.seif`, `/etc/seif` e `./secrets`, com modo 0600. A resolução da credencial confere a mesma lista, para o caso de um valor gravado antes dela.

## Host e Origin da API REST

Como o MCP por HTTP, a API valida `Host` e `Origin` antes de qualquer rota (inclusive `/docs`, `/openapi.json` e `static/`), para que uma página web não a alcance por DNS rebinding:

- `Host` precisa ser `127.0.0.1`, `localhost` ou `[::1]` **com a porta do bind** (`servir --porta`, ou `LANGCHAIN_SEIF_API_PORTA` fora do `servir`; padrão 8000). Outro `Host` recebe 421 `host_invalido`, mesmo com o token certo. Com o servidor exposto (`--host` fora do loopback), valem também os nomes de `LANGCHAIN_SEIF_API_HOSTS_PERMITIDOS` (lista JSON; `nome` usa a porta do bind, `nome:porta` fixa a porta).
- `Origin` presente precisa estar em `LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS` (lista JSON, **vazia por padrão**); senão 403 `origem_invalida`. Pedido sem `Origin` (`curl`, um cliente de servidor) passa por esta checagem e segue para o token.
- Não há CORS aberto. Só uma origem da lista recebe `Access-Control-Allow-Origin` (a própria origem, nunca `*`, sem credenciais) e a resposta do *preflight*. Para o Studio no navegador, acrescente a origem dele à lista, por exemplo `LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS='["http://127.0.0.1:5173"]'`; ele continua precisando do token.

## Leitura do projeto

`GET /api/projeto/descritor`, `/api/projeto/grafo`, `/api/execucoes` e `/api/execucoes/{id}` exigem `X-Operator-Token` ou `X-Observer-Token`, em qualquer bind: nunca abertas. São leituras sem efeito colateral: não criam `.langchain-seif/`, não rodam `init_db()` e abrem o banco em modo somente leitura. O `OBSERVER_TOKEN` é o papel para quem só mostra o projeto (um painel); ele lê as aprovações, mas nunca decide: `POST /api/aprovacoes/{id}/decidir` com o token de observador dá 403 `PAPEL_INVALIDO`. Ele não escreve e não vale nas rotas do operador.

## Servidor exposto

`servir` com `--host` fora do loopback só sobe com os tokens de operador e de consumidor configurados e diferentes (e, havendo aprovadores, diferentes dos deles), e então toda rota fora do consumo exige o token de operador, inclusive leituras e `/docs`, `/redoc` e `/openapi.json`.

`mcp serve --http` só escuta no loopback e só inicia com os dois tokens; cada requisição precisa de um token válido (401 sem), `Host` e `Origin` são validados em modo estrito (421 e 403), e o chamador fica registrado na auditoria. O papel nega por padrão: uma chamada só conta como local (`stdio`) quando o servidor foi montado para stdio; fora disso, sem token válido, ela é `anonimo` e as tools que exigem papel são recusadas.

## Release

O release é imutável e endereçado por conteúdo. A âncora de confiança é o digest esperado **guardado pelo cliente fora do release**: `carregar(pasta, digest_esperado=...)` recusa um release sem âncora ou com digest diferente. Na carga, tools não liberadas, skills que não sejam `fixo` e invariantes violadas são recusadas independentemente do ambiente.

## Segredos

Credenciais ficam no ambiente e são referenciadas por nome (`env_refs`); o projeto e o release recusam conteúdo com forma de segredo; a auditoria e a observabilidade guardam metadados, não conteúdo (salvo `registrar_conteudo` explícito).

Para relatar uma vulnerabilidade, ver [SECURITY.md](../../SECURITY.md).
