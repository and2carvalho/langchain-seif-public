# Contrato de view no langchain-seif

- `source-types/`: os source types `seif.view-source-type.v1` que o langchain-seif publica (`langchain-seif.project-graph.v2`,
  `langchain-seif.project-descriptor.v2`, `langchain-seif.executions.v1`, `langchain-seif.approvals.v1`; adaptador `http-json`). São gerados por
  `scripts/export_source_types.py` a partir de `langchain_seif.views_source_types`; um teste confere a igualdade, a validade contra o
  schema e a resposta real de cada rota contra o schema embutido. Cada um traz as `operations` da tabela do descritor v2 (efeito e
  portão); pelo contrato só as de `effect: read` são executáveis por um player.
- Um source type não vale por estar neste repositório: o player só usa o que o operador instalou no registro confiável, com o
  digest exigido pelo pacote. O pacote exportado leva a definição como **proposta**.
- Os schemas usados pelo servidor estão em `src/langchain_seif/contratos/view/v1/`, com digest registrado em `DIGESTS.json`.

## Binding dos source types (`http-json`)

Os quatro source types declaram `producer.adapter: http-json`, o que o daemon do seif-cli resolve: um `GET` no endereço de loopback do
binding, com os `params` na query string (um booleano vira `true`/`false`). O source type não leva endereço nem credencial. O operador
da máquina os põe no binding, depois de instalar o source type no registro confiável (`seif view source-type install`):

| Source type | Rota (`--loopback-url`) | `params` (query) |
|---|---|---|
| `langchain-seif.project-graph.v2` | `http://127.0.0.1:8000/api/projeto/grafo` | `equipe_id`, `max_nos` |
| `langchain-seif.project-descriptor.v2` | `http://127.0.0.1:8000/api/projeto/descritor` | `preflight` |
| `langchain-seif.executions.v1` | `http://127.0.0.1:8000/api/execucoes` | `limit`, `offset` |
| `langchain-seif.approvals.v1` | `http://127.0.0.1:8000/api/aprovacoes` | `chat_id`, `estado` |

```bash
seif view binding add <alias> --type langchain-seif.project-graph.v2 \
  --loopback-url http://127.0.0.1:8000/api/projeto/grafo \
  --header-from-file X-Observer-Token=<arquivo 0600 com o token do observador>
```

- O arquivo do cabeçalho tem o modo `0600` e guarda só o valor do token. O daemon o lê a cada requisição; o valor não vai para o binding,
  para o manifesto nem para o log. O papel de observador só lê: as quatro rotas o aceitam (`X-Observer-Token`).
- Só o endereço de loopback (`127.0.0.1` ou `[::1]`), sem redirecionamento nem proxy. Para outra máquina, abra um túnel ssh e ligue a
  porta local.
- O `<alias>` é o `binding` que o manifesto da view cita em `sources`. Os `params` valem o que a rota aceita (um teste os confere com o
  OpenAPI).
- A versão dos tipos subiu (`2.1.0`, `2.1.0`, `1.1.0`, `1.1.0`) porque o adaptador mudou: o digest de cada definição mudou, e um pacote
  exportado antes pede o digest antigo. Reexporte o pacote (`projeto views exportar`) e reinstale os tipos.
