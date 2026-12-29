# 12. Perfil de papel, fluxo de ancoragem e skills versionadas

**Estado:** desenho aceito em parte (decisões 62 e 63); **sem itens abertos** (brainstorm selado em [`notepad/arquivo/Brainstorm-v2-selado.md`](../notepad/arquivo/Brainstorm-v2-selado.md)). Nenhum código ainda.

## 1. O pedido do dono

Um consumer (ou equipe) segue um **fluxo padrão de ancoragem** ao começar, como faz o assistente de desenvolvimento deste projeto: descobrir o tipo de workspace e agir conforme o caso.

| Condição | Ação |
|---|---|
| Workspace **lite** (sem `.seif/`) | Manter (ou criar) a estrutura de notas e docs; relacionar-se a uma store |
| Workspace com **store** (`.seif/`) | Rodar o bootstrap de governança (`seif role governance`, `seif doctor`) |
| **Nenhum** workspace | **Propor** `seif init --lite`; executar só com aprovação humana (decisão 62) |

Requisitos do dono: o fluxo é **editável**; o usuário do web troca os comandos (usar Colab ou outra tool em vez do CLI `seif`); o contexto e as skills mudam **sem deploy de código**, por nova versão; e nada disso é fixo deste projeto: são **integrações** reconhecidas, com fluxos padronizados do LangChain e do LangGraph (decisão 55, agnosticismo).

## 2. Fatos verificados

**CLI `seif` (`seif-cli` a13dd6d, leitura e execuções em `/tmp`)**
1. `seif init --lite` cria `README.md`, `.seif-lite/refs.md`, `session-log.md` e `decisions-pending.md`; não cria `.seif/` e não assina. `seif workspace upgrade-lite` promove para um workspace completo.
2. `seif role governance [--json]` devolve regras, hierarquia de evidências, checklist e referências.
3. A issue [seif-cli#543](https://github.com/and2carvalho/seif-cli/issues/543) pede um verbo de detecção do tipo de workspace como conveniência. Não bloqueia o framework: a ligação padrão pode sondar os arquivos e subir diretórios; quem preferir troca pela autoridade do CLI.
4. `seif workspace bind` liga um workspace completo a um workspace do **engine**; não relaciona uma pasta lite a uma store.
5. **Pods:** `seif pod create|list|show` e `seif pod bind` gerenciam "compose pods" no engine, contêineres da conta que agrupam workspaces (`user-slug/pod-slug`); `seif pod reconcile` faz reconciliação declarativa da associação; o `SessionStart` do wrapper mostra um resumo quando o diretório está numa árvore com `seif-compose.json`. **Não verificado:** se uma pasta lite pode ser membro de um pod.

**Agent Skills** ([agentskills.io/specification](https://agentskills.io/specification), lido em 2026-12-03)
- Uma skill é uma pasta com `SKILL.md` obrigatório e opcionais `scripts/`, `references/`, `assets/` e quaisquer outros arquivos.
- Frontmatter: `name` (1 a 64, minúsculas, números e hífens, igual ao nome da pasta) e `description` (1 a 1024) obrigatórios; `license`, `compatibility`, `metadata` (mapa de textos) e `allowed-tools` (experimental) opcionais.
- **Divulgação progressiva** em três níveis: metadados (cerca de 100 tokens por skill, no início), corpo do `SKILL.md` (menos de 5000 tokens, ao ativar), recursos (sob demanda).

**Langfuse Prompt and Skill Management** ([concepts](https://langfuse.com/docs/prompt-and-skill-management/concepts), [get started](https://langfuse.com/docs/skill-management/get-started))
- Skills seguem o formato Agent Skills. **Versão** é imutável e vale para a skill inteira (um arquivo muda, todas as versões dos arquivos mudam). **Rótulos** (`production`, `latest`, personalizados) apontam para versões; mudar o rótulo implanta ou reverte sem alterar código.
- A API devolve um **manifesto** com `name`, `description`, `version` e a lista de arquivos com `path` e `sha256Hash`; o conteúdo pode ser buscado por hash e armazenado em cache.
- Acesso por CLI (`langfuse skills install` com `langfuse-skills.lock`), SDK Python (`langfuse.api.skills.get(name, label=..., include_content=True)`), JS e REST. A documentação manda **fixar a versão resolvida durante uma execução**.
- Disponibilidade: Hobby, Core, Pro, Enterprise; autohospedado a partir da **v4.73.0**. Limites do plano gratuito **não verificados**.

**LangChain / Deep Agents** ([doc de skills](https://docs.langchain.com/oss/python/deepagents/skills))
- Os Deep Agents seguem a mesma especificação: `create_deep_agent(..., skills=["./skills/"])`, com `SkillsMiddleware` que injeta `name` e `description` no prompt e deixa o agente ler o `SKILL.md` com `read_file`. Fontes de skill por backend (`StateBackend`, `FilesystemBackend`, `StoreBackend`); em nomes repetidos, a última fonte vence. É um pacote à parte (`deepagents`); o `langchain` 1.5.2 instalado aqui não traz um middleware de skills.

**Neste repositório**
- `Objetivo.modo='rotina'` existe, mas a S7 o define **linear** (ordem topológica, sem condição nem ramo).
- LangChain 1.5.2: hooks `before_agent`, `before_model`, `after_model`, `wrap_model_call`, `after_agent`. LangGraph 1.2.25: `StateGraph` com arestas condicionais.

## 3. Desenho

| Peça | O que é | Onde mora |
|---|---|---|
| **Perfil de papel** | Instruções, **fluxo de ancoragem**, toolkits, policy e invariantes de um papel (decisão 62) | Entidade do projeto; consumer e objetivo o referenciam |
| **Fluxo** | Passos com condição, compilados em `StateGraph` (grafo determinístico) **e** renderizados como texto de instruções (decisão 62: os dois, de uma só declaração) | `fluxos/<id>.yaml` no projeto |
| **Passo** | `id`, `capacidade` abstrata, `quando`, `em_sucesso`, `em_falha`, `grava_em` | dentro do fluxo |
| **Ligação** | Capacidade para tool; trocar uma tool é trocar a ligação, sem editar o fluxo. O preflight confere o **contrato da capacidade** (esquema de entrada e saída) | por projeto |
| **Skill** | Pasta no formato Agent Skills; instruções e referências que mudam por versão, sem deploy | Fonte de skills (seção 4) |
| **Pacote de estrutura** | Skill cujos `assets/` são modelos de arquivos (por exemplo `notepad/`, `docs/`); aplicado **só criando o que falta, nunca sobrescrevendo** (como o `initlite` faz com `Skipped`) | Skill |

Capacidades candidatas: `detectar_workspace`, `ler_regras_de_governanca`, `verificar_saude`, `garantir_estrutura`, `listar_pendencias`, `registrar_decisao`, `propor_init`.

Execução: nó `before_agent` (uma vez por execução) ou subgrafo de entrada. O código chama as tools; o modelo não decide a ancoragem. Resultado em campos do estado (`tipo_workspace`, `regras`, `estrutura_ok`), que alimentam `resolver_contexto` e o texto de instruções.

### 3.0 Princípio: sem imposição (decisão 65)

Não impomos nada à plataforma (CLI, store, workspace do usuário). O framework entrega um **comportamento padrão, enxuto e de exemplo**; o usuário o usa como está, se tiver as mesmas ferramentas, ou o ajusta ao que tiver. Nenhum passo do fluxo é obrigatório. O que o motor **aplica** é só o que é dele: a governança das tools que ele próprio expõe (quarentena, policy, aprovação), controlada pelo operador.

**As condições não precisam do CLI.** Um passo pode depender de um **arquivo**: por exemplo, se existe o que o `--lite` cria, aplica-se uma skill; se existe `.seif/`, aplica-se outra. Conjunto pequeno e fechado de condições (decisão 65): `existe(caminho)`, `glob(padrão)`, `perfil == x`, `papel == x`, `capacidade_presente(x)`. A capacidade `detectar_workspace` tem uma ligação padrão por sondagem de arquivos, subindo os diretórios como o CLI faz: marcador `workspace.seif.json` ou `.seif/` indica store, `.seif-lite/` indica lite, nada disso indica nenhum. É heurística; quem preferir a autoridade do CLI troca a ligação. O verbo pedido na issue #543 vira conveniência, **não dependência**.

Definições adotadas na S7b: na condição `perfil` o valor é comparado com `objetivo.perfil_contexto`; na condição `papel`, com o nome do perfil de papel do objetivo; `nao` e uma lista (E) combinam condições, sem executar código. As ligações (capacidade para tool) são resolvidas **quando o agente é construído**: trocar uma ligação só vale para agentes construídos depois.

### 3.1 Regras

- Passo com efeito `write` segue as regras de qualquer tool: quarentena, aprovação, `call_id`, estado `desconhecido`. O fluxo não é atalho.
- O fluxo nunca descobre verbos por `--help` (incidente #537).
- Conteúdo lido de um workspace (`AGENTS.md`, `README.md`, `refs.md`) é entrada não confiável quando vira contexto do modelo.
- Só o operador edita fluxos, ligações e skills de produção; edição com digest e guarda, como `efeitos.yaml`.
- **O fluxo é um arquivo próprio** (`fluxos/<id>.yaml`), **não** parte de uma skill (decisão 81): ele **executa** (chama tools em ordem, com condições), e uma skill é texto que o modelo escolhe ler. Entra na lista de arquivos de segurança do **aceite local** (decisão 71) e no digest do projeto; o release o fixa por `sha256` (`fluxos`, referência `id` e `pin`). Uma skill pode **descrever** o fluxo em prosa, sem carregá-lo.
- **Confiança nas skills da pasta** (decisão 81): a pasta `skills/` do projeto vale como **configuração do operador**; nome e descrição entram no prompt de sistema. Em produção a skill é `fixo` (`sha256` no release), o que protege contra alteração; em desenvolvimento confia-se na pasta. Risco residual conhecido: um projeto de origem não confiável pode orientar o modelo pela descrição de uma skill, mas não libera tool nem dispensa a aprovação humana.
- **Skill nunca concede nem estreita tools** (decisão 91, C3): quem estreita é a policy e o perfil de papel; texto de skill não vira política.
- **Skill não concede tool.** `allowed-tools` é experimental na especificação e vira, no máximo, sugestão; o acesso a tools continua sendo toolkit e policy, com negação por padrão.
- A estrutura de notas **não é fixa** do projeto (decisão 62, A4): nomes de pastas e arquivos são parâmetros do pacote de estrutura; os do lite (`session-log.md`, `decisions-pending.md`, `.seif-lite/refs.md`) são o padrão.

## 4. Skills e contexto versionados (C1 adiada para a S8; ver decisão 81)

Porta `skills` (adaptador, no estilo das portas `contexto`, `auditoria`, `transporte`):

| Adaptador | Fonte | Observação |
|---|---|---|
| `pasta` (padrão) | `skills/` no projeto | Sem dependência; versionável no git |
| `langfuse` | Skills do Langfuse por rótulo ou versão | Já usamos o Langfuse; manifesto com `sha256Hash` por arquivo |
| `seif-store` | Skills na store SEIF (frontmatter e Markdown), via os verbos de ingestão do CLI | Depende de verbos do CLI; mudanças a pedir como issue |
| backend do Deep Agents | `FilesystemBackend`, `StoreBackend` | Para quem já usa `deepagents` |

**Tensão a resolver (C1):** o release é imutável (digest), e o dono quer mudar skill e contexto **sem deploy**. Proposta: cada referência de skill no release tem modo `fixo` (versão e `sha256` no release; padrão para produção) ou `rotulo` (o rótulo é resolvido ao **iniciar a execução** e a versão fica fixa durante ela, como o Langfuse recomenda). O trace registra nome, versão e hashes; o preflight avisa quando há referência por rótulo.

## 4.1 Como carregar skills no LangChain (avaliação, 2026-12-03)

Testado em venv temporário (`deepagents 0.7.44`, `langchain 1.5.2`, `langgraph 1.2.25`):
- `SkillsMiddleware(backend=..., sources=[...])` funciona em um `create_agent` comum, sem o agente profundo: o prompt recebe nome e descrição de cada skill (nível 1) e **não** recebe o corpo (nível 2). O corpo só chega se o agente tiver uma tool de leitura (`read_file`), que o `create_agent` puro não traz.
- `deepagents` exige `langchain-anthropic`, `langchain-google-genai` e `langsmith` (58 pacotes no ambiente de teste, contra 105 do ambiente atual do projeto antes dele). É MIT. A estrutura do backend (`ls`, `read`, `glob`, `download_files`, …) permite escrever um backend para o Langfuse.
- O middleware não conhece nossas regras: skill nunca concede tool, confiança por fonte, `fixo` ou `rotulo`, `sha256`.

**Recomendação (decisão 66, proposta):** porta `skills` **própria** e pequena (validador conforme a especificação, adaptador `pasta`, tool `ler_skill`, middleware de prompt para o nível 1), sem `deepagents` como dependência obrigatória. Um adaptador opcional (`pip install langchain-seif[deepagents]`) expõe nossas skills como backend do Deep Agents para quem já o usa. Atualizar dependências quando isso entrar (`langchain-core` 1.9.0 é compatível).

## 5. Impacto no plano

| Sprint | Mudança |
|---|---|
| S5.2b.2 | `liberacoes.yaml` e comandos `obsoleto` (decisões 63 e 64) |
| S5.2c | `ReleaseManifest` reserva `skills` (referências `fixo` ou `rotulo`) e o bloco `runtime` |
| S5.4 (nova, antes da S5.2c) | Porta `skills`: validador, adaptador `pasta`, tool e middleware de prompt, skill de exemplo no `projeto novo` |
| S6 | Porta `skills` (`pasta` primeiro) e `resolver_contexto` consumindo skills |
| S7 | Condições (`existe`, `glob`, `perfil`, `papel`, `capacidade_presente`), pacotes de estrutura e o fluxo, que estende `modo='rotina'` com condições e ramos; perfil de papel; ligação capacidade para tool |
| S8 | Pacotes de estrutura e adaptador de skills do Langfuse |
| Backlog | Adaptador `seif-store`, após os verbos do CLI (#543 e os que se seguirem) |
