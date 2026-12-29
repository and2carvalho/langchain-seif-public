# Brainstorm v6: portfólio de projetos, projetos compostos, runtimes externos e presets

Estado: **selado em 2026-12-05**. Perguntas R1 a R10 respondidas (decisão 98 de [docs/06](../../docs/06-handoff-avaliacao.md)); R1 ajustada para `membros.yaml`. Não editar.

## 1. Pedido e correção de postura

O dono pediu para olhar o ecossistema como **um conjunto de repositórios seus**: `seif-cli`, `seif-context-workstation`, `seif-protocol-contract`, o kit de operação comercial e o laboratório de treino podem mudar para se encaixar. Nossa arquitetura continua prevalecendo (decisão 79): adaptamos os outros a ela, e as issues viram **lista de trabalho em cada repositório**, não pedidos a terceiros.

O produto de interface (o "front") deste projeto vai lidar com **vários projetos**: unitários ou compostos, criados do zero, a partir de **presets configuráveis**, ou importados, desde que sigam as nossas regras. Ele também deve gerenciar consumers que rodam em runtimes externos (Trinity, OpenBot, como o workstation fazia). O workstation precisa entender e renderizar isso, mas o foco aqui é o **framework e o front**. Regra: no framework não se atribui nada diretamente; só o front oferece presets que o usuário vai montando.

## 2. Fatos verificados

**O que o framework já tem** (`docs/publico/conceitos.md`)
- Projeto = pasta com `projeto.yaml` (um por cliente, decisão 64). `listar_projetos(pasta)` já existe. Os arquivos são a fonte da verdade e o banco é derivado.
- Release imutável por digest; pacote de equipe `.seif-equipe.json` (composição sem a decisão do operador; tools novas entram no mais restritivo); porta `integracao` com extensões `x-<nome>`; toolkits com composição que **só estreita**; `projeto diff` e aceite local.
- `projeto.yaml` não tem tipo (unitário ou composto) nem referência a outros projetos.

**O que o workstation tinha (leitura de código e docs)**
- **Composição por referência.** ADR 008: um *Server Project* lista, em `federation.projects`, *Context Projects* que "participam" dele como composições. A composição **não transfere propriedade, não copia dados e não concede acesso em execução**. O que é só apresentação é derivado, nada é reescrito.
- **Contrato de inspeção** `seif.inspect.v1` e `seif.resource-graph.v1`: tipos `project`, `server`, `composition`, `build`, `agent`, `team`, `routine`, `evidence`; toda aresta nomeia a `origin`.
- **Runtimes externos** (`docs/trinity.md`, `openbot-portability.md`, `openbot-observability.md`, `web/mcp-link.mjs`): três modos de conexão (hospedado, bridge, incorporado), um **token de cliente por agente** (`trinity`, `openbot`, `n8n`, `claude`, `cursor`, `codex`, `custom`), pacote `seif.openbot-pack.v1` (uma pasta por membro) com exportação e importação, e recibos que **só afirmam o que a ponte observou** (fila, processo iniciado, terminou), nunca raciocínio, custo nem qualidade. HTTP 200/202 de um webhook prova só "aceito", não "executado".
- Segredos e tokens ficam no destino, **fora do bundle** do projeto.

**Kit de operação comercial** (mapa em `notepad/adaptadores/mapeamento-kit-revenue-ops.md`): vertical com cinco papéis, formato `context-project.v1` que o `seif ctx` atual não aceita (`PROJECT_MANIFEST_REQUIRED`), aprovação ligada ao digest do payload, frescor de fonte e varredura de instruções.

## 3. Modelo proposto

### 3.1 Quatro níveis (nenhum é vertical)
| Nível | O que é | Onde mora |
|---|---|---|
| **Projeto unitário** | Como hoje: uma equipe, um release | framework |
| **Projeto composto** | Projeto cujo `projeto.yaml` tem `composicao:` com **referências** a outros projetos (nome, digest de release esperado, papel na composição) | framework |
| **Portfólio** | Conjunto de projetos que o front gerencia (lista, estado, pins); não é projeto | front, com um registro mínimo no framework |
| **Preset** | Modelo configurável de projeto (equipe, toolkits, skills, contexto, política, fluxos) que o usuário monta | **só no front**; o framework só aplica um modelo, sem conhecê-lo |

### 3.2 Composição (regras)
1. **Por referência e por digest.** O composto guarda `{projeto, release_digest_esperado}` de cada membro. O digest vem de fora do release do composto (mesma âncora da decisão 87 e 88).
2. **Nada é herdado em autoridade.** Liberações, efeitos, aceites e tokens são **de cada projeto**; o composto só **estreita** (decisão sobre toolkits). Um membro nunca ganha tool pelo composto.
3. **Arestas entre membros** são declaradas (delegação `@consumer`, transporte, evidência) e entram no grafo de recursos (S14b) com `origin`.
4. **Release composto.** Manifesto imutável que lista os releases dos membros por digest e as arestas; não copia conteúdo. Carregar o composto carrega cada membro com seu `digest_esperado`.
5. **Isolamento.** Cada projeto mantém banco, aceites, auditoria e tokens próprios. Um portfólio com clientes diferentes **nunca** compartilha banco nem token de operador (hoje `OPERATOR_TOKEN` é global por processo, então um front multiprojeto precisa de um token por projeto ou de um processo por projeto).

### 3.3 Runtimes externos (Trinity, OpenBot, n8n e outros)
- O **destino de execução** é separado do projeto: `execucao.destinos[]` com `tipo` (`langgraph-local`, `trinity`, `openbot`, `n8n`, `mcp-cliente`), `modo` (`hospedado`, `ponte`, `incorporado`) e `consumers` atendidos.
- Cada tipo é um **adaptador** da porta `integracao` (`x-trinity`, `x-openbot`), fora do núcleo: exporta o consumer ou a equipe no formato do destino, importa de volta como **proposta**, e emite recibos de observação.
- **Princípio de evidência do destino:** o recibo afirma só o que foi observado (o registro de execução, S14a, passa a ter `observado_por` e `nivel`: `chamada-aceita`, `iniciada`, `terminou`, `resultado-verificado`). Nada de "executou" quando só houve "aceitou".
- Segredos e tokens de cada runtime ficam no ambiente do destino; o release e o pacote nunca os carregam.

### 3.4 Presets (só no front)
- Um preset é **dado**: uma pasta ou pacote com um modelo de projeto (`projeto.yaml`, equipe, toolkits, skills por referência, esqueleto de contexto, política e fluxos), com parâmetros que o usuário preenche.
- O framework oferece **uma operação genérica**: `projeto novo --de <modelo>` (ou `projeto aplicar-modelo`), que **gera arquivos como proposta**: liberações, efeitos e fluxos entram **pendentes de aceite**; nenhuma tool nasce liberada; nenhuma fonte entra sem a lista permitida; segredo nunca vem do modelo. O framework não conhece presets nem seus nomes.
- Exemplo de modelo a existir no front: um fluxo de revisão (autor, revisor, verificação, aprovação humana). É conteúdo do front, versionado lá.
- **Importar qualquer projeto** que siga as regras = o mesmo caminho: pacote de equipe, release, ou importador de formato estrangeiro (proposta, nunca aplicação direta).

### 3.5 Inspeção para quem renderiza
Um **descritor de projeto** neutro (`projeto descrever --json`): `tipo` (unitário ou composto), membros e digests, consumers e destinos, estado do preflight e dos aceites, o que está pendente, e `unknowns`. Junto com o grafo de recursos (S14b) é tudo o que um renderizador precisa; o workstation consome isso sem o framework o conhecer.

## 4. O que muda em cada repositório (todos do dono)

| Repositório | Mudança possível |
|---|---|
| `langchain-seif` | `composicao:` no `projeto.yaml`; release composto; `projeto descrever`; `projeto novo --de <modelo>`; destinos de execução; níveis de observação em `execucao.json` |
| `seif-cli` | aceitar um projeto gerado por nós (`seif.yaml`) ou importar `context-project.v1`; expor `spatial`; terminar de classificar `unknown`; guarda do mapa de pods |
| `seif-context-workstation` | ler o descritor e o grafo de recursos do framework como projeto; manter composição por referência (ADR 008); pontes de runtime como adaptadores |
| `seif-protocol-contract` | vetores para composição por digest, recibos com níveis de observação e identidade de ativo |
| kit comercial e laboratório | passam a ser projetos gerados pelo framework (verticais), com presets no front |

## 5. Riscos e pontos de atrito

- **Autoridade pelo preset:** o preset não pode carregar liberação, efeito classificado, token nem aceite; senão vira o atalho que o aceite local existe para fechar. Teste: instanciar um modelo hostil não libera nada.
- **Composição como escalada:** um membro "ganhar" capacidade ao entrar num composto. Regra: autoridade de execução de cada membro é a do **seu** release.
- **Multi-inquilino:** dois clientes no mesmo front exigem isolamento por projeto (banco, token, auditoria), e uma decisão sobre tokens por projeto.
- **Escopo:** presets, portfólio e runtimes são muita coisa. Ordem: descritor e composição primeiro, depois modelo, depois destinos.
- **Número crescente de formatos:** cada runtime vira adaptador; o núcleo só enxerga `consumer`, `objetivo`, `destino` e `recibo`.

## 6. Perguntas abertas

| # | Pergunta | Inclinação |
|---|---|---|
| R1 | Projeto composto é parte do `projeto.yaml` ou um arquivo à parte (`composicao.yaml`)? | `composicao.yaml` à parte, arquivo de segurança (aceite local) |
| R2 | O portfólio tem registro no framework ou só no front? | Só no front; o framework oferece `descrever` e `listar` |
| R3 | Token de operador por projeto ou processo por projeto? | Token por projeto, em `.langchain-seif/`, com o global só como compatibilidade |
| R4 | `projeto novo --de` aceita só pasta ou também pacote? | Pasta e pacote (digest conferido) |
| R5 | Destinos (`execucao.destinos`) entram no `projeto.yaml` ou no release? | No projeto; o release só registra qual foi usado |
| R6 | Níveis de observação do recibo (`chamada-aceita`, `iniciada`, `terminou`, `resultado-verificado`) entram no S14a? | Sim |
| R7 | Importar `context-project.v1` e `seif.openbot-pack.v1` | Importadores (proposta), em sprints separadas, depois do composto |
| R8 | O `seif-cli` ganha importação direta de `context-project.v1` ou só o nosso importador? | Só o nosso; o `seif-cli` ganha a leitura do `seif.yaml` que o framework gera |
| R9 | O descritor e o grafo de recursos viram um contrato versionado em `seif-protocol-contract`? | Sim, como perfil candidato |
| R10 | Trazer a aprovação ligada ao payload e o frescor (do mapa do kit comercial) neste brainstorm ou em outro? | Outro (v7), para não misturar |

## 7. Respostas (2026-12-05)

O dono seguiu todas as inclinações (R1 a R10). R1 foi ajustada na revisão: o arquivo do composto é `membros.yaml`, porque `composicao:` já existe no `projeto.yaml` (S16). R10 abre o Brainstorm v7 (aprovação ligada ao payload e frescor).
