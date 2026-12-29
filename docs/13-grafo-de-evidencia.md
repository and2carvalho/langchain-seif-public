# 13. Grafo de evidência, fluxos herdáveis e recuperação (brainstorm)

**Estado:** análise e proposta; nada implementado; sprint S12 em **roadmap futuro** (decisão 69). Perguntas abertas: `notepad/arquivo/Brainstorm-v2-selado.md`, parte E. Decisões 68, 69 e 70 em `docs/06`.

## 1. O pedido

Configurar, pelo front e sem depender de provedor, **tipos de documento** cujo fluxo selado deixa evidências: nós e arestas de vários tipos (o `seif evidence` envolve nós e relações diferentes). O LangChain e o LangGraph devem entender esse grafo para **ressaltar** partes dele, **herdar** de fluxos e usar as arestas também como **embedding** e **RAG**.

## 2. Fatos verificados

| Fato | Fonte |
|---|---|
| O grafo atual relaciona **só comandos** (`relacao.origem_id` e `destino_id` apontam para `comando`), com cinco tipos fixos por `CHECK` (`fluxo`, `contem`, `depende`, `complementa`, `substitui`) | `src/langchain_seif/models.py`, classe `Relacao` |
| A S7 prevê `modo='rotina'` **linear** (ordem topológica, sem condição nem ramo) | `docs/05`, S7 item 7 |
| O SEIF separa em um **envelope epistêmico** eixos ortogonais: `support` (`MEASURED`, `EXPLICIT`, `DERIVED`, `INFERRED`, `UNPROVEN`, `UNAVAILABLE`), `authority`, `evidence` (lista de `{ref, status}`), `freshness` e três loci. Uma `EvidenceRef` é "uma referência expansível, **não prova por si só**"; a verificação é relatada à parte. Suporte "não é pontuação de confiança" | `seif-cli`, `internal/epistemic/envelope.go` |
| Um ciclo selado é YAML de cabeçalho (`protocol`, `cycle_id`, `classification`, `status`, `integrity_hash`) seguido de corpo JSON (`absorptions`, `arc_summary`, …) | `radarEconomico/.seif/cycles/c3-2-tema-contexto-SEALED.seif` (leitura) |
| O `SqliteStore` do LangGraph faz **busca vetorial local** (`sqlite-vec` 0.1.9 instalado): `index={"dims", "embed", "fields"}`, `put(namespace, chave, valor)`, `search(namespace, query=...)`. Teste com embedding falso devolveu os dois itens ordenados por distância, e as arestas guardadas no valor voltaram intactas | Execução em 2026-12-03 |
| O `embed` é uma função ou um `Embeddings` do LangChain, portanto **agnóstico de provedor** (inclusive modelos locais) | `langgraph/store/base`, `IndexConfig` |
| `langchain_core` traz `BaseRetriever` e `Document`; o `get_graph().draw_mermaid()` do LangChain desenha um grafo compilado | Código instalado |

**Não verificado:** os tipos de nó e de aresta que o `seif evidence` e o store produzem de fato (só li o envelope e um ciclo); qualquer pacote de GraphRAG de terceiros (`langchain-community` não está instalado).

## 2b. Referência canônica: como o SEIF liga evidências entre stores (leitura, 2026-12-03)

O dono indicou os repositórios `seif-labs` e `seif-context-meta` como a melhor referência de ligação entre stores diferentes, ressalvando que os **caminhos absolutos podem estar desatualizados** (repositórios parados). Lidos (somente leitura, em `~/Documents/seif-labs`): `notepad/17 - context-workstation-federated-context.md`, `c301-source-binding.json`, `seif-compose.json` e as notas `notepad/guru-gates/`.

| Princípio observado | Onde | Consequência para o nosso modelo |
|---|---|---|
| A identidade de um workspace é o **`workspace_id`** (`ws_…`), nunca o caminho nem o nome do repositório ("do NOT trust the filesystem path or repository name as proof of Workspace identity") | `notepad/guru-gates/` | Nó e referência se identificam por **id estável**; caminho é só **dica de localização**, sem autoridade, e pode estar velho |
| Observação acontece em uma **coordenada** (commit, árvore, instante) e o recurso **pode se mover**: SHA remoto X observado no instante T, SHA local Y limpo ou sujo | nota 17 | Aresta entre stores carrega um **pin** (commit, digest, instante de observação) |
| Estados explícitos de não-prova: `UNKNOWN`, `UNRESOLVED`, `NOT_PROVEN`, `NOT_GRANTED` | nota 17 | Os eixos aceitam valores de **não conhecido**; nada vira "verdadeiro por omissão" |
| `FEDERATED READ OBSERVATION != POD COMPOSITION`; `FEDERATED KNOWLEDGE != FEDERATED AUTHORITY`; `authority_effect = NONE` na leitura expandida | nota 17 | Ler outro store **não concede autoridade**; a aresta de leitura declara `authority_effect` |
| Cadeia: pergunta, perspectiva, **aresta epistêmica relevante**, necessidade limitada de evidência, qual recurso observar, observar na coordenada | nota 17 | O retriever é **dirigido pela pergunta** e limitado (profundidade e orçamento), não uma travessia total |
| Ligação de evidência de código: `claim`, `source_before`/`source_after` (SHAs), `tree`, `diff_sha256`, `packet_evidence` e `measurement_evidence` (ids `ev_<16 hex>`), `packet_sha256`, `scope` | `c301-source-binding.json` | Um nó de evidência tem id, digest e **escopo**; uma **ligação** relaciona alegação, fonte antes e depois, e evidências |
| Pod declarativo: `workspaces[]` com `image.workspace_id`, `roles` e `pin_commit` com `pin_policy` | `seif-compose.json` | A composição declara membros por id com pin |

O próprio texto da nota 17 recomenda **não** fazer "linkage definitivo + Evidence" ainda e não criar uma camada de federação no produto. Conclusão para nós: o framework **não define** os tipos de aresta do SEIF. Ele oferece o **contêiner** (nós, arestas, atributos, `EvidenceRef` atribuível a uma aresta) e o **adaptador** do SEIF mapeia o que o SEIF produz.

**Tipologia provisória a validar** (inferida de poucos exemplos; **não verificada** no código do `seif evidence`): nós `workspace`, `recurso@commit`, `ciclo`, `evidencia`, `pacote`, `alegacao`; arestas `liga_fonte`, `observa_em`, `fixa` (pin), `sustenta`, `expande`.

## 3. Avaliação: estamos no caminho certo?

**Em parte.** O que temos serve de base: fluxo declarativo (docs/12), herança na composição (S5.2c), skills, release com digest, projeções somente leitura, `extensoes` namespaced. O que falta, e **não cabe** em `comando`/`relacao` como estão:

1. **Nós que não são tools** (documento, evento, ciclo, evidência) e **arestas com tipo e atributos configuráveis**.
2. **Tipo de documento** como padrão de grafo esperado (nós e arestas exigidos, cardinalidades).
3. **Recuperação** que combine similaridade, travessia por tipo de aresta e filtro pelos eixos epistêmicos.

## 4. É possível e tem valor?

**É possível** com peças que já existem (store vetorial local, retriever, grafo declarativo). O **valor** está onde a cadeia de evidência entra na decisão do agente: verificar se um documento selado está completo para o seu tipo, explicar a proveniência de uma resposta, e recuperar contexto que respeita autoridade e atualidade. Não vale como um editor de ontologias genérico: o escopo precisa ficar pequeno.

## 4b. Bibliotecas de GraphRAG avaliadas (2026-12-03)

| Biblioteca | Licença | Atividade (último push) | Como se liga ao LangChain e LangGraph | Requisitos | Serve para nós? |
|---|---|---|---|---|---|
| `langchain-graph-retriever` / `graph-retriever` (DataStax) | Apache-2.0 | 2025-05-05, 91 estrelas: **praticamente parada** | `GraphRetriever` do LangChain: busca vetorial mais **travessia por metadados** de um vector store existente; arestas definidas na hora; estratégias plugáveis (Eager, MMR, própria); adaptadores Astra, Cassandra, Chroma, OpenSearch, em memória e um genérico para `VectorStore` do LangChain | Nenhum serviço extra; **não há adaptador para o `Store` do LangGraph** (verificado na lista de adaptadores) | **Como desenho, sim** (arestas por metadados, estratégias); como dependência, **não** (parada, sem adaptador para o nosso store) |
| `GraphVectorStore` do `langchain-community` | MIT | (pacote da comunidade; não instalado aqui) | Chunks ligados por `Link` e retriever de grafo | `langchain-community` | Não verificado em detalhe; mesmo conceito do item acima |
| Graphiti (Zep) | Apache-2.0 | 2026-12-03, 33 mil estrelas: **ativa** | Grafos de contexto **temporais** com proveniência; arestas com tempo de validade e de transação; uso com LangGraph documentado em guias | **Banco de grafos** (Neo4j, FalkorDB, Neptune ou o embutido Relate) **e** uma chave de LLM para extração (padrão OpenAI) | **Referência de modelo** (bi-temporal e proveniência combinam com a "coordenada" do SEIF); como dependência, só **opcional**: extrai arestas por LLM, o que as torna `INFERRED`, e tem custo |
| Microsoft GraphRAG | MIT | 2026-12-01, ativa | Pipeline de indexação em lote com resumos de comunidades | LLM em todo o índice (custo) | Não: não é um retriever para LangGraph e o custo de indexação foge da regra de custo zero |
| LightRAG | MIT | 2026-12-03, ativa | Pipeline próprio | LLM na indexação | Não pelo mesmo motivo |
| `langchain-neo4j` | MIT | 2026-12-03, ativa | Integração oficial com Neo4j | Servidor Neo4j | Só como adaptador opcional futuro |

**Conclusão:** nossas arestas são **declaradas** (referências de evidência, pins, ligações), não extraídas por LLM. O que é útil é o **desenho** do `GraphRetriever` (arestas lidas de metadados, estratégias de travessia plugáveis) e do Graphiti (tempo e proveniência). A implementação mínima é um `BaseRetriever` nosso (cerca de poucas centenas de linhas) sobre o `SqliteStore`, que já faz busca vetorial local (verificado). Graphiti e Neo4j entram só como **adaptadores opcionais** para quem quiser um banco de grafos ou extração por LLM. Não verificado: o funcionamento real do `graph-retriever` com um `Store` do LangGraph; só testaríamos se a dependência valesse a pena.

## 5. Proposta (mínima)

| Peça | O que é |
|---|---|
| **Tipo de nó** e **tipo de aresta** | Registros declarativos em arquivo (`grafos/tipos.yaml`), com atributos; os cinco tipos atuais viram o conteúdo inicial |
| **Esquema de documento** | Padrão de grafo esperado para um tipo de documento: nós e arestas obrigatórios, opcionais e cardinalidades |
| **Atributos da aresta** | `tipo`, `origem` e `destino` por **id estável**, `evidence` (lista de `{ref, status}`, atribuível à aresta), `pin` (commit, digest ou instante de observação), `authority_effect`, `eixos` (`support`, `authority`, `freshness`, cada um aceitando `UNKNOWN`), `origem_da_aresta` (`declarada` ou `inferida`), `dica_de_localizacao` (caminho, sem autoridade) |
| **Instância** | Nós e arestas reais de um documento, vindos de um **adaptador** (o SEIF mapeia envelope e `EvidenceRef` para os nossos atributos; outro provedor mapeia o seu; namespace `x-seif`) |
| **Verificação** | Nó de LangGraph que compara a instância com o esquema e relata o que falta; **não impõe** nada (decisão 65) |
| **Fluxo herdável** | Fluxo declarativo com `extends`; o filho acrescenta, sobrescreve ou remove passos do pai, **a menos que** o pai marque o passo como `fixo` (escolha do autor, não regra do framework); compilado em `StateGraph`, com subgrafos para reuso |
| **Ressaltar** | A interface colore nós e arestas por tipo e por eixo epistêmico e sobrepõe o caminho percorrido por uma execução (o trace do Langfuse usa os ids dos nós) |
| **Recuperação** | `BaseRetriever` de grafo: sementes por busca vetorial no `SqliteStore`, expansão por tipos de aresta permitidos, filtro por `support`, `authority` e `freshness`; devolve o caminho junto do texto |

**Regra epistêmica (herdada do SEIF):** os eixos continuam **ortogonais**, e a similaridade do embedding **não substitui** autoridade nem prova. Uma aresta **derivada de embedding** é sempre `INFERRED` e rotulada assim; nunca se mistura com uma aresta declarada (`EXPLICIT` ou `MEASURED`). A referência de evidência não vale como verificada até que a verificação diga.

## 5b. Arestas declaradas × extraídas, tempo e política de inferência (decisão 70)

**Declaradas** (o nosso padrão) e **extraídas** (por LLM ou por embedding) se complementam:

| | Declaradas | Extraídas (LLM ou embedding) |
|---|---|---|
| Precisão e auditoria | Alta: cada aresta tem autor, pin e `EvidenceRef` | Variável: pode alucinar ou ligar o que não tem relação |
| Reprodutibilidade | Determinística, com digest do grafo | Depende do modelo e da versão |
| Custo | Nenhum | LLM e, às vezes, banco de grafos |
| Segurança | O conteúdo lido não cria arestas | Texto não confiável pode induzir arestas (injeção de prompt) |
| Cobertura | Limitada ao que alguém declarou; **partida a frio** sem arestas | Descobre ligações implícitas e multi-salto |
| Atualização | Não se atualiza sozinha; precisa de pin e checagem de atualidade | Atualiza ao reingerir |

**Decisão:** a camada declarada é a base com autoridade. A camada extraída é **sugestão**, sempre `INFERRED`, opcional e **controlável**:
- Campo `origem_da_aresta`: `declarada` ou `inferida`. Aresta derivada de embedding nasce **`INFERRED`** (padrão).
- **Política de inferência por projeto:** `desligada`, `sugerir` (padrão; cria sugestões que não entram na recuperação com autoridade) ou `aplicar` (reservada: um adaptador futuro, como o do Workstation, pode implementá-la com a lógica dele).
- **Mudar o status** de uma aresta (por exemplo `INFERRED` para `EXPLICIT`) só por ação registrada: quem, quando, motivo, status anterior e novo. O front mostra esse **histórico** e o que foi feito (decisão do dono). Nada é apagado: arestas são **invalidadas**, não removidas (mesma regra dos comandos `obsoleto`).

**Tempo, no estilo do Graphiti** (campos de `EntityEdge` lidos no código: `fact`, `fact_embedding`, `episodes`, `valid_at`, `invalid_at`, `expired_at`, `created_at`, `reference_time`, `attributes`):

| Atributo nosso | Graphiti | Significado |
|---|---|---|
| `valido_de`, `valido_ate` | `valid_at`, `invalid_at` | Tempo de **validade**: quando o fato é verdadeiro no mundo |
| `registrado_em`, `expirado_em` | `created_at`, `expired_at` | Tempo de **transação**: quando o sistema soube e quando passou a considerá-lo substituído |
| `observado_em` | `reference_time` | O instante da **coordenada** de observação (par do `pin` do SEIF) |
| `evidence` | `episodes` | Proveniência: de onde vem a aresta |
| `fato` (texto) | `fact`, `fact_embedding` | Texto curto da relação, indexável no `SqliteStore` (aresta como item de RAG) |

O retriever aceita **"em tal data"** (`em=` para validade e `conhecido_em=` para transação), o que responde "o que valia, e o que sabíamos, naquele dia".

**Backend (E8):** `GRAFO_BACKEND=sqlite` (padrão). `GRAFO_ADAPTADORES_PERMITIDOS=graphiti,neo4j` autoriza adaptadores opcionais, definidos no ambiente, na mesma convenção das demais listas permitidas do operador; credenciais ficam em variáveis de ambiente, nunca no projeto.

## 5c. O que significa "identidade por id e pin" na prática (E7)

- **Exemplo real:** o `seif-compose.json` do `seif-labs` aponta `../seif-projects/seif-core`, pasta que **não existe** em `~/Documents` (lá existe `seif-core`). O `workspace_id` (`ws_e62e0839…`) continua válido. Se a aresta guardasse o caminho, estaria quebrada; guardando o id, só a dica de localização está velha.
- **Pin:** a aresta registra em que coordenada observou o alvo (commit, digest, instante). Comparando com a observação atual, a atualidade se calcula: igual é `FRESH`, diferente é `STALE`, sem como observar é `UNKNOWN`. Nada fica "verdadeiro por omissão".
- **Resolvedor:** componente que, dado um id e dicas locais, devolve a observação atual ou `UNKNOWN`. Cada adaptador implementa o seu (o do SEIF sabe resolver `ws_…`).
- **Release portátil:** sem caminhos absolutos, o digest é o mesmo em qualquer máquina. As dicas locais ficam em um arquivo por máquina, fora do digest e do git (por exemplo `locais.yaml`).
- **Custo:** uma indireção a mais (id para local) e o resolvedor por adaptador. Sem entrada para um id em uma máquina, o resultado é `UNKNOWN`, explícito, e não um caminho errado em silêncio.
- **Código de hoje:** há caminhos em `Fonte.comando`/`binario`, `equipe.ctx_caminho`, `artefato_ref` (caminho e `sha256`) e `SEIF_WORKSPACE`. O teste do item 6f da S5.2c vai mostrar quais precisam virar relativos ao projeto ou nomes de variável.

## 6. Ajustes baratos agora (decisão 68)

1. **`relacao.tipo` orientado por dados:** remover o `CHECK` fixo e ler os tipos de um registro do projeto (os cinco atuais como semente). Alterar um `CHECK` no SQLite exige recriar a tabela, por isso é barato **agora** e caro depois (S5.2c).
2. **`ReleaseManifest` reserva `grafos`** (referências a esquemas e tipos, com `sha256`), como já faz com `skills` (S5.2c).
3. **Nó de fluxo com tipo:** o fluxo da S7 aceita nós de tipos `tool`, `skill`, `verificacao`, `subfluxo` e `humano`, e não só tool.
4. **Não sobrecarregar `comando`:** documentos e evidências terão tabelas próprias (`no`, `aresta`), quando chegar a hora.

## 7. Roadmap futuro (decisão 69)

**S12 — Grafo de evidência e recuperação** (depois da S9; **roadmap futuro**): registros de tipos, esquemas de documento, adaptador do SEIF, nó de verificação, retriever de grafo sobre o `SqliteStore`, fluxo com `extends`. O front **visualiza e ressalta** na primeira versão; **editar** tipos, esquemas e fluxos pelo front é a etapa seguinte (E6). Antes de qualquer código, validar a tipologia lendo o código do `seif evidence` e um store real.
