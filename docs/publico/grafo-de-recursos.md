# Grafo de recursos (`langchain-seif.project-graph.v2`)

`uv run langchain-seif projeto grafo --json [EQUIPE_ID] [--max-nos 500] [--formato v2|v1]` e `GET /api/projeto/grafo?equipe_id=&max_nos=` imprimem os recursos do projeto e as relações entre eles, num formato neutro para quem quiser desenhar ou analisar (um editor, um desktop, um grafo de evidência). O JSON Schema é [`ProjectGraph.v2.schema.json`](../ProjectGraph.v2.schema.json).

- **Nós** (`nodes`): `projeto`, `equipe`, `agente`, `objetivo`, `perfil`, `fluxo`, `toolkit`, `fonte`, `invariante`, `capacidade`, `contexto`, `skill` e `tool`, com `id` (`lcs:<projeto>/<kind>/<slug>`, ver [Ids estáveis](ids-estaveis.md)), `kind` (o mesmo recurso no vocabulário de inspeção: `team`, `agent`, `tool`, ...), `tipo`, `rotulo`, `db_id` (o inteiro do banco, **só informação**) e atributos (efeito e liberação da tool, estado da fonte, consumer do agente). O nó do projeto usa o `nome` do `projeto.yaml`, não o nome da pasta.
- **Arestas** (`edges`): `de`, `para` (ids dos nós), `relacao` e `origin`, o registro que afirma a relação: uma tabela do banco do projeto (`db:objetivo_comando`, `db:ligacao_capacidade`, `db:relacao`, ...) ou um arquivo (`context/<consumer>/<objetivo>/`). **Relação sem registro não é desenhada**: uma skill sem uso registrado aparece como nó sem aresta.
- `unknowns`: o que foi citado mas não pôde ser resolvido, como `{code, detail}` (`FLUXO_AUSENTE`, `CONTEXTO_AUSENTE`, `BANCO_AUSENTE`, ...; vocabulário em [Descritor de projeto](descritor-de-projeto.md#unknowns-com-código)).
- `maxNodes` e `truncated`: acima do limite, o grafo é cortado por prioridade de tipo, e as arestas sem uma das pontas saem junto.

O grafo é somente leitura e não cita nenhum consumidor: quem o desenha faz o mapeamento do lado dele. A leitura **não cria nada**: sem `.langchain-seif/`, o grafo traz o nó do projeto e as skills (o que vem dos arquivos) e `unknowns` com `BANCO_AUSENTE`; com banco, ele abre em modo somente leitura.

## Formato v1

`--formato v1` emite `langchain-seif.project-graph.v1` por uma versão: `id` é `<tipo>:<chave>` com o inteiro do banco (`equipe:1`, `agente:3`), o nó raiz usa o nome da pasta, não há `kind` nem `db_id`, e `unknowns` é a lista de textos. Esses ids mudam em `projeto reconstruir`; quem os guardou deve migrar para o v2. A rota HTTP só emite v2.
