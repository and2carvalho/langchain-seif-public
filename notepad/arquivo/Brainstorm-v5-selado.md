# Brainstorm v5: laboratório de treino, pods (composição) e suporte espacial e geométrico

Estado: **selado em 2026-12-05**. Todas as perguntas (Q1 a Q8) foram respondidas com as inclinações; decisão 97 de [docs/06](../../docs/06-handoff-avaliacao.md). Não editar. Referência: seif-cli `b19f63f` (binário instalado, engine 0.8.5), seif-context-workstation (leitura local), laboratório `legal-llm-training` em `mini` (somente leitura; `reports/private` não lido).

## 1. Pedido

Avaliar a análise do laboratório sobre o `langchain-seif`, entender como nos ajustamos, e definir como tratar de vez (a) o pod e (b) o suporte espacial e geométrico euclidiano, "fechando as pontas" da integração.

## 2. Fatos verificados

**seif-cli**
- Nossa issue **#559 foi atendida** (`b19f63f`): o catálogo tem `effect` sempre presente (`read`, `write_local`, `write_remote`, `account`, `unknown`) e `writes` (`store`, `journal`, `engine`, `network`). Os mesmos 394 verbos de `603f209`, nenhum novo nem removido. Contagem: 87 `read`, 60 `write_local`, 11 `account`, 6 `write_remote`, **230 `unknown`**. O doc do CLI manda tratar `unknown` como a classe mais restritiva e diz que `unknown` não afirma segurança. `pod create`, `pod reconcile`, `pod add-workspace`, `pod remove-workspace` são `write_remote` (engine); `pod list` e `pod show` são `read`; `pod bind` é `write_local`; `workspace kind` é `read`.
- Os verbos que mais importam para nós ainda são `unknown`: `compose plan`, `compose validate`, `compose up`, `context query`, `context retrieve`, `context project`, `workspace member list`.
- O engine 0.8.5 (`bb14387`) passou a **carregar o código-fonte** (`internal/contextengine/src`), e o `resolve.mjs` aceita `request.spatial` (`nexusId`, `actor{x,z}`, `agent{x,z}`). Posição ou peso inválido não muda a ordem (no-op). **A CLI e o MCP não expõem esse pedido** (nenhum flag nem campo nos 8 `context_*`).
- `compose plan` é **somente planejamento**: documento `context-compose/v0` com três partes independentes (composição portável, overlay do host, perspectiva); `compose apply` não existe. "Nenhum default do host preenche autoridade."

**Workstation (leitura do código local)**
- `spatial-affinity.mjs` (64 linhas): `score = gravity/(1+d_ator) + magnetism/(1+d_agente)`, com `d = hypot(Δx, Δz)` (distância euclidiana 2D), só para artefatos que **optam** com `metadata.spatial={nexusId, location{x,z}, gravity?, magnetism?}`; limites de 100; é "dica de ordenação", não regra.
- `station-contract.md` define `seif.inspect.v1` e `seif.resource-graph.v1` (nós e arestas; toda aresta nomeia a `origin`, o registro que a afirma; relação sem registro **não é desenhada**; `maxNodes` 400 e `truncated`; `unknowns` explícitos). O tipo `pod` é `owner/name`, e `pod.reconcile` aparece como `UNSUPPORTED`.

**Laboratório (`reports/GEO-01-v2-summary.json`)**
- GEO-01 compara cinco métodos de seleção de contexto (`lexical`, `euclidean`, `historical_affinity`, `mean_width_marginal`, `sunflower_core`) em 11 casos sintéticos. Cobertura obrigatória **igual (0,82)** em todos; `mean_width_marginal` gasta 144 acessos lógicos contra 21 dos demais. O próprio relatório lista as limitações: dados sintéticos pequenos, microbenchmarks locais, coeficiente geométrico arbitrário.

**Nosso framework**
- O release tem `releases/<hex>/` com `release.json` e `artefatos/` (`equipe.json`, `fluxos/`, `skills/`, `context/`, `grafos/`). `funcoes=` recebe as tools Python do cliente; o release só traz o contrato. O chat grava `snapshot_digest`, mas **não há registro único de execução** (release, snapshot, tool calls, rastro).
- Nosso pin do `seif-cli` é `603f209`; o binário está em `b19f63f`.

## 3. A análise do laboratório: o que confere e o que corrigir

| Afirmação | Situação |
|---|---|
| Release materializado com `artefatos/` e digest esperado fora do release | Confere (S9a a S9d) |
| Código das tools Python não vai no release; é preciso fixar a revisão do pacote | Confere; falta o campo para registrar essa revisão (item 6.4) |
| Classes de efeito Leitura/Cálculo/Inferência/Escrita/Custo | **Corrigir.** Nosso modelo tem só `read` e `write` + aprovação humana. Cálculo puro e inferência local são `read`; treino remoto é `write` com `max_chamadas` e aprovação. Custo e "impacto operacional" não existem como classe |
| `seif-cli` fixado em `603f209` (engine 0.8.4) e main em `bb14387` | **Desatualizado.** A main já está em `b19f63f`, e o binário instalado também. Falta rodar a deriva e subir o pin |
| Pods no backlog da integração | Confere, e este brainstorm propõe tratá-los (seção 5) |
| Modelo de manifesto de execução "proposta do laboratório" | Boa; parte dele já existe (release digest, `policy_digest`, `snapshot_digest`), parte falta (6.4) |
| World3D, gravidade e magnetismo como "base concreta" | Confere no código, mas é **dica de ordenação com opt-in**, não grafo de relações; e a CLI não expõe o pedido espacial |
| Visualização de pesos LoRA | Fora do framework; fica no laboratório e no desktop |

## 4. Suporte espacial e geométrico: o que significa para o framework

Princípios (do engine e das nossas decisões):
1. **Dica de ordenação, nunca autoridade.** O espaço só reordena candidatos que já foram autorizados; não amplia o conjunto, não libera tool, não dispensa aceite (decisões 71, 85, 93).
2. **Opt-in e no-op.** Item sem posição e pedido inválido não mudam nada. Sem SEIF e sem posição, o comportamento atual permanece.
3. **Determinismo.** Mesma entrada, mesmo resultado; ponto flutuante com precisão fixa e desempate estável.
4. **Espaços distintos.** Pesos, contexto, topologia e layout visual não são o mesmo espaço; uma projeção parecida não prova equivalência. O campo `espaco` nomeia qual é.
5. **Método é do laboratório.** O framework oferece a **porta** e o contrato; `mean_width_marginal` e `sunflower_core` são pesquisa (o GEO-01 mostra ganho pequeno em fixtures sintéticas e custo 7 vezes maior em acessos), então não entram no núcleo.

Quatro camadas, da mais simples à mais ampla:
- **E1. Posição como metadado do recurso de contexto.** `metadata.spatial` (mesma convenção do engine: `nexusId`, `location{x,z}`, `gravity`, `magnetism`) lida pelos resolvedores `pasta` e `seif-files` (front matter ou `.espacial.yaml` ao lado). Só leitura e validação.
- **E2. Seletor euclidiano nativo e opcional.** Reordena as seções já elegíveis com a mesma fórmula do engine (`d = hypot`, `score = g/(1+d_ator) + m/(1+d_agente)`), registra a pontuação na resolução (`secoes` com `evidencia.espacial`) e passa pelos testes de contexto da S6c (`deve_incluir` continua valendo).
- **E3. Porta `seletor` para métodos externos.** Contrato: entrada = candidatos elegíveis + consulta + posição; saída = ordem + evidência por item. Entrada por lista permitida do operador (como `integracao`). O laboratório entrega os seus como adaptador (`x-legal-training-lab`), o framework fornece um corpus de conformidade.
- **E4. Repasse ao engine do SEIF.** O `seif-ctx` precisa de um flag ou campo MCP para o pedido `spatial`; hoje não existe. Isso é uma **issue no `seif-cli`** (pedido de exposição, com o contrato do `request.spatial`), sem mudar nossa arquitetura.

Pontos de atrito:
- **Release congelado (K1):** o release congela o contexto por consumer e objetivo. A posição de ator e agente é **de execução**, então não entra no congelamento. Opções: (a) o release congela só a ordem base e a ordenação espacial vale na execução como dica sobre o conjunto congelado (não altera o digest); (b) o release declara posições fixas e as congela. Inclinação: (a).
- **Corte por orçamento:** reordenar muda o que cabe no orçamento de tokens. Por isso o teste de contexto precisa cobrir um caso espacial.
- **Privacidade e agência:** a posição do ator é dado do usuário; não vai para o Langfuse como conteúdo, só como metadado (mesma máscara do `registrar_conteudo`).

## 5. Pod: o que "atacar de vez" pode ser

O pod do `seif-cli` é composição **na conta do engine** (`write_remote`, rede e conta). Isso o torna fora do núcleo e do local. O que tem valor para nós está em outro lugar: o **`compose plan`**.

| Parte do documento `context-compose/v0` | Equivalente nosso |
|---|---|
| Composição portável (workspaces, relação, acesso, materialização) | Release + os membros declarados no umbrella (nexus, docs, projeto) |
| Overlay do host (localizadores, perfil de autenticação) | Configuração do projeto, `env_refs`, adaptadores permitidos |
| Perspectiva (perfil, objetivo, disclosure, foco) | Equipe, agente e objetivo |
| "Nenhum default preenche autoridade" | Aceite local do operador (decisão 71) |

Proposta de escopo em três degraus, sem engine:
- **P-a. Exportar `context-compose.yaml`** a partir do projeto e do umbrella (somente leitura, adaptador `seif`), e rodar `seif compose plan --json` como **verificação** no preflight (hoje o efeito de `compose plan` é `unknown`, então primeiro audit por leitura de código).
- **P-b. `workspace member list`** como fonte das condições dos fluxos (C7 original), lido por `detectar_workspace` (S6d já usa `workspace kind`).
- **P-c. Recurso `pod` apenas como referência** (`owner/name`) em `extensoes["x-seif"]` e no grafo de recursos, sem `pod create`, `bind` nem `reconcile`.

`pod create`, `reconcile`, `add-workspace` e `remove-workspace` continuam fora (decisão 92-P4 e 95).

## 6. Ajustes do nosso lado (com ordem)

1. **S6d.1, ressincronizar o seed:** pin em `b19f63f`; a deriva de verbos passa a ler `effect` e `writes`; verbo cuja classificação nossa **diverge** da do CLI entra no relatório como alerta; `unknown` do CLI continua `write` com aprovação aqui. O seed gerado (`seed gerar`) usa `effect` apenas como **proposta**, nunca como liberação.
2. **Auditar por leitura de código** `compose plan`, `compose validate`, `context query|retrieve|project`, `workspace member list` (hoje `unknown`).
3. **Grafo de recursos (`seif.resource-graph.v1`) como exportação neutra.** `langchain-seif projeto grafo --json` produz nós e arestas com `origin`, `unknowns` e `maxNodes`, sem citar o consumidor; o mapeamento para o desktop mora em `notepad/adaptadores/`. É a base do S12 (grafo de evidência) e da visualização.
4. **Registro de execução** (`execucao.json`): `release_digest`, `snapshot_digest`, `policy_digest`, tools usadas (nome, `contrato_digest`, pin), **revisão do pacote de funções Python** (campo `funcoes_revisao`, informado pelo cliente), `trace_ref`, `chamadas` (`call_id`, estado) e `resultado_digest`. Só **referencia** identidades; nada duplica. É o que o laboratório chama de manifesto, mas genérico.
5. **Espacial E1 e E2** (seção 4), com testes de contexto; E3 e E4 depois.
6. **Resposta ao laboratório (issue #2):** release, S9a a S9d e S10.1 existem; atualizar o pin; pedir que **o manifesto do experimento seja um adaptador dele**, que referencia `execucao.json` do framework.
7. **Issue no `seif-cli`:** expor o pedido `spatial` em `ctx resolve` e no MCP (ou confirmar que o engine só o recebe pelo servidor do workstation).

Ordem sugerida: terminar S13a/S13b (publicação), S6d.1 e a auditoria dos verbos; depois grafo de recursos (3) e registro de execução (4); depois E1 e E2; por fim P-a. A S11 continua sendo o primeiro projeto real; o laboratório vem depois.

## 7. Perguntas abertas

| # | Pergunta | Inclinação |
|---|---|---|
| Q1 | Posição ator e agente entram no release congelado? | Não; dica de execução sobre o conjunto congelado |
| Q2 | Onde a posição do recurso fica no projeto? | Front matter e `.espacial.yaml`, lidos por `pasta` e `seif-files` |
| Q3 | O seletor euclidiano nativo (E2) entra no núcleo ou como adaptador? | Adaptador padrão do pacote, opt-in |
| Q4 | `execucao.json` entra como sprint própria? | Sim (S14), antes do grafo se o laboratório precisar |
| Q5 | Vale a pena abrir a issue de exposição do `spatial` no `seif-cli` agora? | Sim, junto com o pedido de classificar `compose` e `context *` |
| Q6 | O grafo de recursos vai na S12 ou antes? | Exportação neutra antes (S14b); recuperação e RAG ficam na S12 |
| Q7 | Pods apenas como referência (P-c) basta por ora? | Sim |
| Q8 | `custo` e `impacto` viram campo da tool ou ficam em `x-<adaptador>`? | `x-<adaptador>` (o núcleo só conhece `read`/`write`) |

## 8. Respostas (2026-12-05)

O dono seguiu todas as inclinações (Q1 a Q8) e a ordem proposta: S13b, S6d.1, S14a, S14b, S15a, S16; S15b em espera. Registrado na decisão 97.
