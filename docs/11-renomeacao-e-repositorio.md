# 11. Renomeação para `langchain-seif`, framework × projeto e repositório

**Decisões do dono:** 57 (o projeto passa a ser `langchain-seif`, no repositório `https://github.com/and2carvalho/langchain-seif-public`) e 58 (framework e projetos são separados; o código antigo do repositório não é carregado).

## 1. Framework × projeto

| | **Framework** (`langchain-seif`) | **Projeto** (um por cliente) |
|---|---|---|
| O que é | A biblioteca, a CLI e a API que montam, governam e executam equipes | Uma pasta criada por `langchain-seif projeto novo` |
| Contém | `langchain_seif/` (núcleo, CLI, API, provedores de tool, policy, `Toolkit`, `carregar`, porta `integracao`), testes, docs, a semente do toolkit `seif` como dado do pacote | `projeto.yaml`, `fontes/`, `context/`, `releases/`, `.langchain-seif/` (bancos locais, ignorado pelo git) |
| Nunca contém | Dado, fonte ou contexto de cliente (decisão: nenhuma vertical entra) | Código do framework |
| Versionamento | Tags do repositório; o release registra as versões (`runtime`) | Seu próprio repositório, com o `formato_versao` do framework |
| Nexus de governança | `langchain-seif-nexus` (journal do desenvolvimento do framework) | Opcional, do cliente |

O repositório local que se chamava `oracle-course` é o **framework**: nele está todo o código e o histórico. O nome `oracle-course` fica livre para ser o **primeiro projeto** do dono (uso próprio e prova do fluxo), criado depois da S5.2a com `langchain-seif projeto novo ../oracle-course`, em repositório separado. *(Interpretação da sugestão do dono; confirmar.)*

## 2. Tabela de nomes

| Antes | Depois | Estado |
|---|---|---|
| Produto e `pyproject` `name` | `langchain-seif` | **feito** |
| Pacote `app/` / `oracle_course/` | `langchain_seif/` | **feito** |
| CLI `oracle-course` | `langchain-seif` | **feito** |
| Pasta interna do projeto `.oracle/` | `.langchain-seif/` | **feito** |
| Variável `ORACLE_PROJETO` | `LANGCHAIN_SEIF_PROJETO` | **feito** |
| Nexus `oracle-course-nexus` | `langchain-seif-nexus` | **feito** (journal verificado: 36 entradas OK; symlink de transição removido) |
| Pasta local `oracle-course` | `langchain-seif` | **feito** (`mv`; `.venv` recriado com `uv sync`) |
| `oracle-engine` | sem mudança (runtime do SEIF, não é o nosso projeto) | n/a |

## 3. O repositório `langchain-seif` existente

Verificado em leitura: privado, MIT, 1 commit (`433d034`), pacote `langchain_seif` com callback, guardrail e transportes (subprocesso e HTTP), testes offline, `langchain-core>=0.2`, README que declara "POC pausado".

**Decisão (58):** nada desse código é carregado, porque não se aplica ao desenho atual. Ele fica no histórico. Procedimento:
1. Tag `legado-poc-v0.1` apontando para `433d034`.
2. Merge com `--allow-unrelated-histories` e estratégia `ours` na branch `reestruturacao`: a árvore resultante é exatamente a nossa, e os dois históricos ficam ligados.
3. Único arquivo trazido do legado: `LICENSE` (MIT).
4. PR e merge (sem force push; `main` nunca é reescrita).

## 4. Estado

| Item | Estado |
|---|---|
| Pacote, CLI, `pyproject`, pasta interna, variáveis, testes | Renomeados; `ruff` limpo; 82 testes passam |
| Docs, ROADMAP, README, notepad | Atualizados |
| Nexus | Renomeado; `workspace.seif.json` com o novo `container.name`; `seif gov journal verify` OK |
| Remoto, tag, branch e PR | **Feitos** (seção 7) |
| Pasta local do repositório | **Feita** (seção 5) |

## 5. Passo manual (executado)

`mv oracle-course langchain-seif`, remoção do symlink `oracle-course-nexus` e `uv sync` com o `.venv` recriado. Verificado no novo caminho: `ruff` limpo, 82 testes passam, `seif gov journal verify` OK.

## 6. Execução no remoto

Registrada em `docs/06`, decisão 58, e no journal. Resultado final (hash do merge, link do PR) na seção 7.

## 7. Resultado

- O repositório remoto estava arquivado; o dono o desarquivou.
- Publicados: branch `reestruturacao` e tag `legado-poc-v0.1` (`433d034`, POC original).
- PR [#1](https://github.com/and2carvalho/langchain-seif-public/pull/1) mesclado com merge commit `185dfba`, sem force push; `main` local sincronizada por fast-forward.
- A árvore de `main` é a nova estrutura; nenhum arquivo do POC (callback, guardrail, transportes) está nela, e o histórico dele continua alcançável pela tag e pelo merge.
- A tag `seif-suite-2026-08-26`, que já existia no remoto, foi mantida.
