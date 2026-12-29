# Brainstorm v4: repositório público, nexus, workspace lite e umbrella

Estado: **selado em 2026-12-05**. Todas as perguntas (P1 a P8) foram respondidas; decisões 95 e 96 de [docs/06](../../docs/06-handoff-avaliacao.md). Não editar.
Referência: seif-cli `603f209`. Os experimentos rodaram em `/tmp/exp` com `HOME` e `SEIF_HOME` isolados.

## 1. Pergunta do dono

O `langchain-seif` deve ser **público**. Hoje a pasta mistura código com material interno (`docs/`, `notepad/`, `ROADMAP.md`, relatórios). Podemos tirar o interno do repositório, deixar o nexus como store governado, um workspace lite com documentação, roadmap, notepad e journal, e o repositório público só com a documentação oficial do framework, sem perder governança? E o que isso muda na integração com LangChain, LangGraph e Langfuse, e no que o workstation poderá configurar sozinho?

## 2. Fatos verificados

**No ambiente do dono**
- Os repositórios `langchain-seif`, `seif-cli` e `seif-protocol-contract` estão **privados** hoje (`gh repo view`).
- O repositório tem 94 commits, e o histórico contém `docs/`, `notepad/`, `ROADMAP.md`, `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md` e `seif-cli-grafo.html`.
- `../langchain-seif-nexus` é workspace `full` (`seif workspace kind`), **não é repositório git**, tem `members: []` e `pin_drift_policy: fail-closed-with-auditable-override`. O journal (84 entradas) mora no store dele.
- O repositório `langchain-seif` é `kind: none` para o `seif`: sem ponteiro e sem store.
- Material com dado do dono: `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md` e `seif-cli-grafo.html` (da superfície privada do `seif-cli`), `seed/seif/taxonomia.yaml` (caminho absoluto `/home/user/...`), `tests/test_release.py` (nome `oracle-course` como fixture), `tests/test_segunda_instancia.py` (lista de nomes de vertical para provar que o núcleo não os cita). Há 21 comentários `decisão N` em `src/` e vários `docs/NN` e `notepad/` em docstrings e no README.

**No `seif-cli` (leitura de código e experimento)**
- `workspace member add --path ../x` declara um clone git irmão como membro, com `git_url` do `origin` e `pin_commit` do HEAD. Aceita `--allow-unpublished` (grava `pin_published:false`). O `workspace_type` vira `umbrella`.
- `workspace member sync-pointers` grava `.seif-pointer.json` em cada membro e o **adiciona a `.git/info/exclude`** (local, nunca ao `.gitignore`). Experimento: `git status` do membro ficou **limpo**; `seif workspace kind` dentro dele devolveu `member` com o container; `seif gov journal append` rodado de dentro do membro gravou no store do nexus, sem `--workspace`.
- O ponteiro guarda caminho relativo (`../nexus/.seif/`). Num clone novo (CI, outra pessoa) não existe ponteiro: o repositório vira `kind: none` e tudo roda sem SEIF (decisão 93).
- `seif init --lite` cria `.seif-lite/`, `README.md`, `session-log.md`, `decisions-pending.md`: **sem store e sem assinatura**. Experimento: uma pasta lite que é repositório git pode ser declarada **membro** do mesmo nexus e passa a `kind: member`.
- Um pod (`pod create`, `pod reconcile`) é composição **na conta do engine** (rede e conta), não uma pasta local. O equivalente local de pod é o **umbrella com membros fixados**.
- `share_allowlist` do `workspace.seif.json` governa só o que de `.seif/` pode ser compartilhado (`private`, `keys`, `identities` são confidenciais). Não governa arquivos comuns da raiz.

## 3. Três desenhos para comparar

**A. Nexus guarda tudo** (store + documentos internos como arquivos comuns na raiz do nexus).
- Prós: uma pasta interna, um umbrella, um lugar para o journal.
- Contras: o nexus precisaria virar git para versionar a prosa, e então o `.seif/` (com chaves e `private`) fica perto de um repositório; é fácil commitar o que não deve. Hoje o nexus nem é git.

**B. Três pastas** (proposta do dono, refinada).
```
projects/
  langchain-seif-nexus/     full, umbrella, só store e journal (sem remoto git; backup local)
  langchain-seif-docs/      lite, repositório git PRIVADO: docs internas, ROADMAP, notepad
  langchain-seif/           público: código, testes, docs oficiais, seed
```
`langchain-seif-docs` e `langchain-seif` entram no nexus como **membros** (`workspace member add`), cada um com ponteiro excluído do git. Quem trabalha dentro de qualquer pasta resolve o mesmo store.
- Prós: separa o que é **assinado e governado** (store) do que é **prosa que muda todo dia** (docs); o público não carrega nada interno nem ponteiro; o lite sobe para `full` depois com `workspace upgrade-lite` se o dono quiser governá-lo.
- Contras: três pastas para lembrar; o ponteiro é local (cada máquina refaz `sync-pointers`).

**C. Dois repositórios sem lite** (docs internas dentro de um repositório privado `langchain-seif-dev` que é o atual, e o público é uma exportação filtrada).
- Prós: mantém os 94 hashes; menos mudança.
- Contras: dois históricos para sincronizar à mão; o código mora nos dois.

Inclinação: **B**, porque é o único em que o repositório público nasce limpo e a governança do store não depende de git.

## 4. Pontos que o desenho B obriga a resolver

### 4.1 Histórico e a coluna `Commits`
Tornar o repositório atual público **expõe o histórico inteiro** (decisões, brainstorms, nomes, caminhos). Trocar de visibilidade sem limpar não serve. Opções:
1. **Repositório novo e público**, com o histórico filtrado (`git filter-repo` removendo `docs/`, `notepad/`, `ROADMAP.md`, relatório e HTML) ou com um único commit inicial.
2. **Manter o repositório atual como registro privado** (arquivado), e o público ser outro.
A coluna `Commits` da tabela de sprints cita hashes **do repositório atual**. Se o público for reescrito, os hashes mudam. Proposta: o registro interno guarda `hash antigo → hash público` (o `filter-repo` gera o `commit-map`) e o repositório atual fica como `langchain-seif-dev` (privado, intocado) para as docs continuarem apontando para ele.
- P1. Preservar histórico público (filtrado) ou começar com um commit limpo? Inclinação: filtrado, para manter o rastro de autoria e dos testes.

### 4.2 O que vai para onde

| Arquivo | Destino | Observação |
|---|---|---|
| `docs/01` a `08`, `11`, `13`, `05`, `06` | `docs` (lite, privado) | desenho, decisões, avaliação; contêm nomes e estratégia |
| `ROADMAP.md`, `notepad/` | `docs` (lite) | o `notepad/adaptadores/` já é interno por regra |
| `RELATORIO_SEIF_CLI_FUNCIONALIDADES.md`, `seif-cli-grafo.html` | `docs` (lite) | superfície do `seif-cli`, hoje privado |
| `docs/09`, `10`, `14`, `ReleaseManifest.schema.json`, `openapi.json`, `relatorio-paridade.md` | **público**, revisados | já são contratos para quem integra |
| `docs/12` | misto | a parte de papéis e skills vira guia público; decisões ficam internas |
| README | público, reescrito | sem referência a `notepad/` nem a decisão numerada |
| `seed/` | pergunta aberta (4.4) | |
| Journal | nexus | continua `seif gov journal`; não vai ao público |

Docs públicas novas (a escrever): visão geral, instalação, conceitos (equipe, agente, release, policy), guia de segurança (quarentena, aceite local, tokens), guia de integração com LangChain, LangGraph e Langfuse, `SECURITY.md` e `CONTRIBUTING.md`.
- P2. Idioma da documentação pública: português, inglês ou os dois? Inclinação: português primeiro, inglês depois para os contratos.

### 4.3 Referências do código às docs internas
`src/` tem 21 comentários `decisão N` e docstrings com `docs/NN` e `notepad/`. Em repositório público elas apontam para algo que não existe.
- Opção a: trocar por **códigos estáveis** públicos (`ADAPTADORES_INVALIDOS`, nome do requisito) e remover o número da decisão.
- Opção b: manter `decisão N` e publicar um `DECISIONS.md` resumido (só as decisões que são contrato).
Inclinação: a, com uma lista curta de "garantias de segurança" no guia público. O número da decisão só vive nas docs internas, que citam o código.
- P3. a ou b?

### 4.4 O seed é do `seif-cli` (privado)
`seed/seif/` tem 394 verbos, 64 tools MCP e efeitos auditados do `seif-cli`. Publicar isso expõe a superfície de um produto ainda privado.
- Opção a: o **seed vai no pacote**, com o `seif-cli` público ou em vias de ser.
- Opção b: o framework distribui só um seed **mínimo** (formato e exemplos) e o seed real é **gerado** localmente (`sync_catalog` com a sonda do binário instalado), em pasta do projeto.
- Opção c: o seed real vira pacote opcional separado (`langchain-seif-seed-seif`).
Inclinação: b com c depois. Combina com S6d (deriva de verbos) e com a decisão 93 (SEIF opcional).
- P4. O `seif-cli` será público junto? Se sim, a vale.

### 4.5 Governança sem git
O store do nexus não está em git. Se o repositório de docs for público ou privado, o journal e as decisões assinadas não vão junto. Precisamos de política de backup: cópia local, `seif push` (pago) ou `git` privado só do nexus **sem** `.seif/private`, `keys`, `identities`.
- P5. O nexus ganha remoto git privado? Inclinação: não; backup local e verificação do journal (`seif gov journal verify`) como rotina.

### 4.6 Segundo nível: projetos de cliente
Um projeto de cliente (por exemplo `oracle-course`) tem repositório próprio (decisão 64). Cada um pode ter o **seu** nexus e docs, ou entrar como membro do nexus do dono. Para o dono, um nexus por cliente isola dados; um nexus de ecossistema une a governança.
- P6. Um nexus por projeto de cliente ou um comum? Inclinação: um por cliente (um projeto por cliente, dados isolados), com o nexus do framework só para o framework.

## 5. LangChain, LangGraph, Langfuse e o workstation

A mudança de pastas **não altera** a integração: ela acontece no projeto de cada cliente e no release (`carregar`, `langgraph.json`, `x-<nome>`). O repositório público só traz o motor. O que muda é o que o workstation **pode** fazer sozinho, e isso já está definido pelas decisões de segurança. Resumo para o contrato do workstation:

| Configuração | Workstation sozinho? | Por quê |
|---|---|---|
| Criar projeto, agentes, objetivos, equipe, vincular contexto | Sim | dado do projeto, sem permissão |
| Rodar preflight, testes de contexto, construir release | Sim, e mostra o resultado | o release só é aceito com as regras do cliente |
| Liberar tool, classificar efeito, `liberacoes.yaml`, `efeitos.yaml`, `fluxos/*.yaml`, `protocolo.yaml` | **Não**: aceite local do operador (decisão 71), com o token de operador | arquivo de segurança; a UI só **apresenta** o diff, quem aceita é uma pessoa |
| Chaves e URL do Langfuse | **Não** guarda no projeto: só **nome da variável** (`env_refs`); o valor vem do ambiente ou cofre | segredo fora de arquivo (regra 6) |
| Langfuse em produção: skills por `rotulo` | **Não**: produção só aceita `fixo` (decisão 85) | rótulo muda sem revisão |
| Âncora de confiança do release (`digest_esperado`) | **Não** pelo próprio release: a aplicação cliente fixa o digest | o release não se autoatesta (87, 88) |
| Adaptadores de integração e código de adaptador | **Não**: lista permitida do operador (`INTEGRACOES`) | terceiro nega por padrão |
| Servidor exposto (fora do loopback) | **Não** sem os dois tokens (operador e consumidor), com `/docs` protegido (K2) | superfície exposta |
| MCP por HTTP | hoje **sem token**: S10.1 | lacuna registrada |
| Versões de `langchain` e `langgraph` | **Não**: fixadas em `pyproject`/`uv.lock` | reprodutibilidade do release |
| Escrever no store do SEIF | **Não** direto: só por verbos (propose→approve) | decisão 91 e store governado |

O que o workstation **precisa** do framework e ainda não temos: uma API de **proposta de configuração** (ele propõe, o operador aceita no `projeto diff`) e a leitura do `protocolo.yaml` (S6e) para saber que comportamentos integrados existem. Isso reforça fazer S6e e S10.1 antes de abrir o repositório.

## 6. Plano em ordem (proposta; nada executado)

1. **Preparar** no repositório atual: classificar cada arquivo (tabela 4.2), tirar o caminho absoluto do `taxonomia.yaml`, renomear o fixture `oracle-course` e a lista de verticais nos testes, remover `decisão N` do código (opção 4.3a).
2. Criar `langchain-seif-docs` (lite, git privado) e **mover** `docs/` internos, ROADMAP e notepad com `git mv` no repositório antigo, depois copiar para o novo.
3. No nexus: `workspace member add` (`../langchain-seif`, `../langchain-seif-docs`) e `sync-pointers`; conferir `workspace kind` e `pins verify`.
4. Escrever as docs públicas e o `SECURITY.md`; conferir que `pytest` passa **sem** o ponteiro e sem o `seif`.
5. Gerar o repositório público (`filter-repo` ou commit limpo), com varredura de segredos (`gitleaks`) no histórico antes de publicar. Guardar o `commit-map`.
6. Só então mudar a visibilidade e proteger a branch `main`.
Ordem sugerida em relação às sprints: S6d, S6e e S10.1 antes do passo 5; a S11 não depende disso.

## 7. Perguntas abertas

| # | Pergunta | Inclinação |
|---|---|---|
| P1 | Histórico público filtrado ou commit limpo? | Filtrado, com `commit-map` |
| P2 | Idioma das docs públicas | Português primeiro, contratos em inglês depois |
| P3 | Referência a decisões no código | Códigos estáveis, sem número |
| P4 | O `seif-cli` será público junto? | Decide o seed (4.4) |
| P5 | Remoto git para o nexus | Não; backup local e `journal verify` |
| P6 | Um nexus por cliente ou um comum | Um por cliente |
| P7 | Desenho A, B ou C | B |
| P8 | Fazer o passo 1 agora ou depois da S6d, S6e, S10.1 | Passo 1 em paralelo; publicar só depois |

## 8. Rodada 1 de respostas (2026-12-05)

| # | Resposta do dono | Consequência |
|---|---|---|
| P1 | Limpar o histórico deste git e manter o repositório | Reescrita no mesmo remoto, com registro privado antes (bundle e `langchain-seif-dev`) |
| P2 | Português primeiro | Contratos em inglês depois |
| P3 | Não respondido | Inclinação mantida (códigos estáveis); confirmar |
| P4 | `seif-cli` não será público (talvez só o binário) | Seed mínimo no público; catálogo gerado localmente |
| P5 | Não precisa de remoto | Backup local e `journal verify` |
| P6 | Não respondido | Inclinação mantida (um nexus por cliente); confirmar |
| P7 | Desenho B | Três pastas |
| P8 | Não respondido | Inclinação mantida: S13a em paralelo; S13c só depois de S6d, S6e e S10.1 |

Registrado na decisão 95 de `docs/06`.

**Rodada 2 (2026-12-05):** P3 aprovada (códigos estáveis); P6 segue a inclinação (um nexus por cliente); P8 concordada. Decisão 96.
