# 14. Adaptador de contexto `seif-files` (S6b, item 0)

**Estado:** implementado (`langchain_seif.adaptadores.seif_files`). Somente leitura, fora do núcleo, ligado pela porta `contexto` como adaptador próprio e só pela lista permitida do operador (decisão 79).

## 1. Como ligar

```yaml
# adaptadores da equipe
contexto:
  ref: "langchain_seif.adaptadores.seif_files:SeifFilesResolver"
  opcoes: {raiz: "kits/meu-kit"}     # relativa ao projeto, sem ".."
```

Com `ADAPTADORES_PERMITIDOS=["langchain_seif.adaptadores.seif_files:SeifFilesResolver"]`. Sem a referência na lista, o preflight devolve `ADAPTADOR_INDISPONIVEL`. Um projeto `seif-files` que não abre (sem `seif.yaml`, formato errado, raiz inexistente) dá `CONTEXTO_INVALIDO`, e um par consumer e objetivo que o projeto não declara dá `CONSUMER_SEM_CONTEXTO`. Opções de adaptador são texto curto e recusam valores com forma de segredo.

## 2. O formato, conferido no corpus

Corpus lido em 2026-12-04, somente leitura: 11 projetos locais no formato `seif.files.v1` (kits de infraestrutura e exemplos de equipe), com 16 agentes e 23 pares consumer e objetivo; todos resolvem sem exceção (teste opcional com `SEIF_FILES_CORPUS`).

| Arquivo | O que a versão 1 usa | O que existe além disso |
|---|---|---|
| `seif.yaml` | `format: seif.files.v1`, `agents`, `sources[]` (`id`, `type` `folder`/`git`, `path`, `include`, `exclude`) | `schema`, `projectId`, `name`, `description`, `buildName`, `defaultEnvironment`, `environments[]` (`traceRetention`, `maxTraces`), `language`, `federation.origin`, `projectKind`, `world`, `spots`, `items`, `plugins`, `tools`, `providers`; em `sources[]`: `resolution` (`pinned`), `inline`, `inlineFile` |
| `agents/<id>/AGENT.md` | frontmatter `objectives[{id, instructionsFile}]` e `consumers[{id, defaultObjective, defaultProfile, profiles: {objetivo: perfil}}]`; o arquivo inteiro vai ao contexto | `consumers[].render` (`style`, `includeProvenance`, `preamble`, `modelFamily`), `consumers[].budget`, `workspace.<consumer>.capabilities` e `audience` |
| `agents/<id>/context.yaml` | `layers[{id, bindings[{source, include, exclude}], appliesTo{objectives, consumers}}]` e `profiles[{id, budget.maxTokens, rules[...]}]` | `layers[].kind`, `layers[].itemFilter`, `appliesTo.requiresInput`, `bindings[].provider`, `profiles[].toolRules` |
| regras do perfil | `layer`, `participation` (`auto`, `include`, `exclude`), `mode: inline`, `required`, `priority`, `maxItems`, `maxTokens`, `order: path` | `mode` `retrieve` e `on-demand`, `currentness` |
| `knowledge/**`, `policies/**` | frontmatter `layer:` liga o arquivo à camada | `updated`, `source` |
| outros | ignorados | `tests/*.ctx.md` (`query`, `must` com seções; decisão 91: S6c), `builds/` imutáveis, `connections/`, `plugins/`, `deploy/`, `tools/`, `team/`, `team.yaml`, `context-project.json` |

Observações do corpus: o **consumer** não é o nome da pasta do agente, e um agente pode ter vários consumers; o objetivo aponta para `instructionsFile`, que nem sempre é `objectives/<objetivo>.md`; o perfil vem de `consumers[].profiles[objetivo]` e, na falta, de `defaultProfile`; um arquivo entra numa camada pelo frontmatter `layer:` (48 de 49 arquivos do corpus) **ou** pela `source` ligada à camada; `include: ["**/*.md"]` precisa casar arquivos na raiz da fonte (o `**` vale zero pastas). Kits de infraestrutura carregam hosts, portas, rotas e containers: **não** os copiamos para este repositório; as fixtures (`tests/fixtures/seif-files/`) são sintéticas.

## 3. Contrato da versão 1

`resolver_contexto(consumer, objective, input)` devolve, nesta ordem, o `AGENT.md`, o arquivo do objetivo e os itens das camadas do perfil, por prioridade decrescente, cada um num envelope `<untrusted-context path=… sha256=… layer=…>` com todo `<` escapado, e por último a entrada do usuário.

- Entram só regras `inline` com participação `auto` ou `include`; `exclude` sai sem aviso.
- Camada com `appliesTo` só vale para os objetivos e consumers listados.
- `maxItems` e o `maxTokens` da regra limitam cada camada; o orçamento do perfil (`budget.maxTokens`, tokens aproximados por caracteres/4) corta da menor prioridade para a maior e, na mesma prioridade, do fim da ordem; o `AGENT.md` e o objetivo sempre ficam.
- Vira `unknowns` (status `READY_WITH_UNKNOWNS`), sem erro: `retrieve`, `on-demand`, `itemFilter`, `requiresInput`, `bindings.provider`, perfil inexistente, camada obrigatória vazia, item além de `maxItems` e corte por orçamento.
- Defesas iguais às do `PastaResolver`: nomes de consumer e objetivo validados (`..` é recusado), caminhos relativos e confinados ao projeto, symlink para fora tratado como inexistente, arquivo grande demais recusado. Um `instructionsFile` que aponte para fora vira `ContextoBloqueado` (o grafo vai ao nó de bloqueio).
- O contexto é só texto: nada do projeto `seif-files` concede tool, muda policy ou dispensa aprovação. `toolRules` e `workspace.capabilities` são ignorados.

**Fora da versão 1 (próximas versões, se pedirem):** busca para `retrieve` e `on-demand`, filtro por entrada (`itemFilter`), `providers`, `currentness`, o `render` (estilo e preâmbulo como instrução) e os testes por seção (H1).

## 4. No release: contexto congelado (S6b.1, decisão 90)

O release não leva código de adaptador. Ao construir, o adaptador congela o contexto de cada consumer e objetivo da equipe em `artefatos/context/<consumer>/<objetivo>/NN-<nome>.md`, sem envelope, na ordem e com o corte dele (`congelar(consumer, objetivo)`, a mesma seleção de `resolver_contexto` com entrada vazia). A equipe do release passa a usar `pasta` sobre esse conteúdo, e o `PastaResolver` aplica o envelope na carga. O cliente carrega sem o `seif-files` instalado e com a lista permitida vazia.

A proveniência fica em `extensoes.release["x-contexto-congelado"]` (namespace reservado): `adaptador`, `digest_origem` (hash dos conteúdos lidos, sem caminho; muda quando a origem muda), `arquivos` e, por par, a contagem e os `unknowns` do congelamento (cortes por orçamento, camadas `retrieve` e afins).

A construção recusa: par que não resolve, caminho de origem para fora da raiz, camada obrigatória vazia, contexto vazio, segredo no conteúdo e adaptador sem `congelar`. Perde-se a resolução dinâmica por entrada (`requiresInput`, `itemFilter`, `retrieve`), que o adaptador já tratava como `unknowns`.
