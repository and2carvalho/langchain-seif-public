# Relatório de Funcionalidades do CLI `seif` (seif-cli)


> **Baseline vigente (2026-12-03):** inventário conferido contra `seif-cli` ac77c34 (#540). A árvore Cobra registra 390 entradas. `seif mcp serve` expõe 56 tools e `seif ctx mcp` expõe 8. O grafo mantém 13 categorias CLI e 7 MCP para compatibilidade.

**Fonte:** ground truth do código-fonte em `internal/cli/` e `cmd/` do repositório
`/home/user/Documents/seif-cli` (referenciado como `../../seif-cli`).

**Metodologia:** todas as funcionalidades abaixo foram extraídas da leitura direta
dos arquivos-fonte (definições de comandos Cobra, flags, `RunE`, comentários de
design anexos ao código). **Não** se baseou em documentação, README ou materiais
de marketing.

---

## 1. Identidade, Configuração e Autenticação

| Comando | Subcomandos / flags | O que faz (pelo código) |
|---------|---------------------|-------------------------|
| `seif init [path]` | `--force`, `--lite`, `--standalone`, `--workspace` | Scaffolds um workspace `SEIF-WORKSPACE-v2` (workspace.seif.json, .seif/{memory,modules,cycles,seeds}, .seif/config.json). Dentro de um contêiner v2 existente grava `.seif-pointer.json`. `--lite` cria layout mínimo sem loja de objetos nem assinatura. |
| `seif setup <adapter>` | claude-code, cursor, gemini, grok, generic, git-hooks; `--force`, `--json`, `status` | Instala hooks, skills, symlinks de memória e config para clientes de IA. `setup status` (também `--json`, consumido por seif-desktop) é um relatório read-only por adaptador. |
| `seif config <get\|set\|list>` | chaves com notação pontuada (ex: `engine.url`), env overrides `SEIF_...` | Lê/escreve `~/.seif/config.json`. |
| `seif config portable <init\|validate\|explain\|resolve\|plan\|show\|create-workspace>` | | Gerencia configuração portável desejada (`seif.config.jsonc`) sem mintar identidade de workspace. |
| `seif login` | `--port`, `--timeout`, `--no-browser`, `--engine-url` | GitHub OAuth contra o engine, captura token de sessão em `localhost`, grava `~/.seif/session_token` (0600). |
| `seif logout` | | Remove `~/.seif/session_token` e `~/.seif/api_key`. |
| `seif key <generate\|show>` | `--force`, `--output`, `--json` | Gera/exibe chave de assinatura Ed25519 em `~/.seif/keys/` (host tier, nunca dentro de `.seif/`). |
| `seif installation` | | Credencial de instalação durável confiável + renovação de sessão (c415). |

---

## 2. Assinatura e Proveniência de Artefatos

| Comando | Subcomandos / flags | O que faz (pelo código) |
|---------|---------------------|-------------------------|
| `seif sign <file>` | `--key-file`, `--kind`, `--content-type`, `--classification`, `--workspace-id`, `--metadata-file`, `--output` | Lê arquivo (ou stdin `-`), constrói SEIF Evidence per spec §8.1, computa `canonical_hash`, assina hash bruto de 32 bytes com chave Ed25519 do workspace, emite frame JSON. Encoding auto (utf-8 ou base64 para binário). |
| `seif publish <file>` | idênticas a `sign` + engine token/url/workspace-id, `--quiet` | Assina LOCALMENTE (como `seif sign`), registra chave pública no engine, submete frame a `POST /v1/evidence`, que vincula ao log de transparência e retorna URL pública de verificação + id da entrada de log. |
| `seif verify [frame-file\|url\|evidence-id]` | `--quiet`, `--url`, `--engine-url`, `--log-id`, `--log-url`, `--stamp`, `--stamp-source`, `--stamp-json`, `--calendar` | Recomputa `canonical_hash`, checa assinatura Ed25519 contra chave pública registrada, re-deriva `evidence_id`. Com `--url` busca prova pública do engine e verifica independentemente (não confia na flag "verified" do engine). `--stamp` verifica prova OpenTimestamps offline contra esplora. |
| `seif stamp <file>` | `--json` | **Deferido (Phase B).** Fila submissão OpenTimestamps via endpoint `/v1/ots/submit` do engine — endpoint não implementado. Sai com erro não-zero propositalmente (não engole o pedido silenciosamente). |
| `seif watermark` | [PAID] token, engine-url, workspace-id, classificação, session, parâmetros DSP | Envia envelope de proveniência (input/output sha256 + parâmetros DSP) a `POST /v1/watermark/envelope` (§11.2). O DSP real (FFT) roda localmente (planejado); nesta wave só o cliente de wire do envelope é entregue — áudio deve ser preparado fora de banda. |
| `seif autosign <run <path>\|status>` | engine-url, token, key-file, `--force` | "Proveniência por construção": hooks disparam `seif autosign run <path>` detached. Re-elegibilidade, dedup por conteúdo-hash, roundtrip sign+publish, sidecar de evidência. Deny rules built-in + config (never store internos, lockfiles, build output, binários). |
| `seif secret-scan` | | Escaneia VALORES secretos (pre-commit + guard de escrita de artefato). |
| `seif artifact format <file>` | `--json` | Canonicaliza envelope .seif (corpo JSON ordenado, ordem padrão de frontmatter). |

---

## 3. Distribuição, Sincronização e Espelhamento

| Comando | Subcomandos / flags | O que faz (pelo código) |
|---------|---------------------|-------------------------|
| `seif push` | [PAID] token, engine-url, remote, workspace-id, session, root, `--dry-run`, `--no-bundle`, workers, `--json` | Leva objeto-modelo do `.seif/` para espelho do engine via `/v1/sync` (v0.5). Escaneia nativamente, computa escopo (fail-closed por share-allowlist), lê HEAD do engine, submete manifest `entries[]` + `nucleus{parent}`, faz upload de blobs, engine reconstrói merkle + gate G0-G5 + assina nucleus + avança HEAD. |
| `seif pull` | [PAID] token, engine-url, remote, workspace-id, root, `--dry-run`, `--prune-absent`, `--json`, `--from-inbox` | Lê HEAD remoto (`GET /v1/sync/head`), manifest (`GET /v1/sync/manifest/{root}`), blobs (`GET /v1/sync/blob/{sha}`), verifica sha, grava no `.seif/` local. Remove arquivos locais previamente sincronizados ausentes do HEAD (propaga deletes remotos). Genesis = no-op. |
| `seif clone` | (definido em `pull.go`) `--force` | Materializa `.seif/` em destino (sobrescreve se `--force`). |
| `seif sync` | | Sincronização local de store (self-healing, dry-run por padrão). |
| `seif remote <add\|list\|remove\|rename\|get-default\|set-default>` | `--global`, `--workspace`, `--json`, `--allow-http` | Gerencia endpoints multi-remote do engine (dois stores: global `~/.seif/remotes.json` e workspace `.seif/remotes.json`). Resolução: `$SEIF_ENGINE_URL` > named "default" > primeira entrada > fallback built-in `https://api.seifprotocol.com`. |
| `seif distribution qualify` | `--input` (JSON file, obrigatório) | Qualifica matriz explícita de artefatos multi-plataforma source-bound. Lê JSON de entrada, chama `application.QualifyDistributionMatrix`. |

---

## 4. Workspace e Contêiner

| Comando | Subcomandos / flags | O que faz (pelo código) |
|---------|---------------------|-------------------------|
| `seif workspace <list\|current\|select\|describe>` | | Lista workspaces locais conhecidos, mostra seleção atual, seleciona workspace para o consumer local, descreve workspace. |
| `seif workspace config <show\|validate\|init>` | | Lê/valida/cria `workspace-config.json` na raiz do contêiner. |
| `seif workspace profile apply <name>` | | Aplica um profile de `profiles/`. |
| `seif workspace remote-config` | | Mostra config do workspace na engine (tipo, store_profile, visibility, ceiling — D6). |
| `seif workspace set-type <umbrella\|standalone\|container>` | (D1) | Define `workspace_type` do engine. |
| `seif workspace set-store-profile <full\|compose-image>` | | Define `store_profile`. |
| `seif workspace set-visibility <private\|public>` | (D5) | Define visibilidade. |
| `seif workspace set-classification-ceiling <PUBLIC\|INTERNAL\|CONFIDENTIAL>` | | Define ceiling de classificação do workspace. |
| `seif workspace bind <workspace>` | | Vincula workspace local a um workspace de engine existente. |
| `seif workspace authority-bind <workspace>` / `authority-unbind` | | Vincula/remove resolutor de autoridade verificado. |
| `seif workspace member <add\|remove\|list\|sync-pointers>` | | Declara/listar/remover membros de `workspace.seif.json` (incluindo repos irmãos); `sync-pointers` grava `.seif-pointer.json` em cada membro. |
| `seif workspace pins <verify\|repin>` | | Compara HEAD do membro vs `pin_commit`; re-pina membros (grava `container-dirty.seif`). |
| `seif workspace ref <add\|list>` | | Registra/listar registros de relacionamento tipado entre workspaces. |
| `seif workspace open [container-root]` | | Gera e abre workspace multi-raiz do VS Code para o contêiner SEIF. |
| `seif workspace engine-list` | | Lista workspaces da engine para o usuário logado. |
| `seif workspace create <slug>` | | Cria workspace na engine. |
| `seif workspace delete <workspace_id\|slug>` | `--yes` | Soft-delete de workspace na engine (cascade-detach de pods). |
| `seif workspace register-existing <ws_id>` | | Registra um WorkspaceID soberano existente na engine. |
| `seif workspace repair` | | Repara marker do contêiner + `.seif/config.json` com defaults de protocolo [free]. |
| `seif workspace binding` | | Mostra bindings vivos do consumer de produto. |
| `seif container bootstrap` | `--target` (obrigatório), `--legacy` | Scaffolds contêiner SEIF nativo de envelope (sem Python): cria `.seif/{memory,memos,seeds,modules,cycles,coherence}`. Cópia de legacy não automatizada. |

---

## 5. Governança de Artefatos (`gov`)

Todos os comandos `gov` são **locais e gratuitos** (somente o próprio `.seif/`), sem chamadas ao engine.

| Comando | Subcomandos | O que faz (pelo código) |
|---------|-------------|-------------------------|
| `seif gov cycle <open\|close\|list>` | | Abre/fecha/lista ciclos + executa close-ritual completo localmente. |
| `seif gov cycle reconcile-files` | | Normaliza nomes de arquivos de ciclo PARKED com dry-run e trilha de auditoria. |
| `seif gov cycle decision-add <cycle-slug> <decision-id\|path>` | | Vincula decisão a ciclo: `cycle.decisions[] += id` + `decision.cycle_ref` (D8). |
| `seif gov cycle link <kind> <path-or-id>` | | Registra referência de artefato explícita, verificada por digest, em ciclo ABERTO. |
| `seif gov cycle readiness --transition <...>` | | Reporta prontidão de autorização de ciclo para transição específica. |
| `seif gov cycle enforce` | | (enforce de ciclo — ver `gov_cycle_enforce.go`) |
| `seif gov decision <create\|promote-retroactive\|ratify\|withdraw>` | | Cria/gerencia módulos `SEIF-DECISION-v1`. `create [<slug>]` cria esqueleto. `promote-retroative` deriva decisões retroativamente de backlog top-N de memos (D4). `ratify <id>` grava ratificação atribuída por owner. `withdraw <id>` retira decisão não aprovada preservando histórico. |
| `seif gov memo <new\|update>` | `--slug` | Autorar design memos + nó de grafo de coerência — local, free tier. |
| `seif gov memo classify <memo-name>` | | Classifica memo como load-bearing ou não (gate que exige decisão). |
| `seif gov memo import-historical` | | Importa memo histórico identificado sem alterar a prosa. |
| `seif gov memo publish <memo-file.md>` | | Registra memo local na loja de governança da engine (sign local + `POST /v1/memos`). |
| `seif gov memo ratify <memo-name>` | | Ratifica memo: status → RATIFIED + deriva decisão [free]. |
| `seif gov pending <create\|register\|list\|consume\|consume-path\|quarantine>` | | Cria/registra/lista/consumo/quarentena módulos pendentes — local, free tier. |
| `seif gov pending migrate-legacy <module-file>` | | Regenera um Pending raw antigo como envelope atual [governado]. |
| `seif gov session <list\|show\|contribute\|log\|create\|close>` | | Contrato de sessão (v1): leituras + gravação de payload de conversa (`SEIF-CONVERSATION-v1`). |
| `seif gov session seal [session-N]` | | Sela sessão ACTIVE/CLOSED → SEALED (diferente de close; espelha `--session-seal`) [free]. |
| `seif gov memory <add\|update\|audit\|remove>` | | CRUD de memória cross-AI — local, free tier. |
| `seif gov memory delete <name>` / `purge <name>` | | Hard-delete com confirmação de par conjugado; purge irreversível com fila de arrefecimento [gated]. |
| `seif gov memory flag <name>` / `audit-lifecycle` | | Flag para decaimento acelerado [architect]; reporta operações de lifecycle do log de auditoria. |
| `seif gov seed <create\|list\|consume\|audit>` | | Gerencia e audita seeds (local, free; emenda via `gov amend`). `audit [seed]` verifica se seed resolve handoff completo de sessão fria [free, read-only]. |
| `seif gov amend <file>` | | Adiciona entrada `_amendments[]` a artefato JSON SEIF (append-only, sem re-assinar) [free]. |
| `seif gov invariant <add <INV-ID>>` | | Adiciona invariante ao Registro de Invariantes do Produto (PIR) [free]. |
| `seif gov journal <append\|list\|verify>` | | Mantém logbook operacional append-only do orquestrador (`.seif/audit/orchestrator-journal.jsonl`). |
| `seif gov links <infer>` | | Integridade de arestas de governança (spine links); `infer` deduz arestas faltantes ciclo↔sessão / fulfills (c759, dry-run). |
| `seif gov mapper <prune-ghosts>` | | Manutenção do mapper governado de `.seif/`; arquiva/remove entradas cujo artefato local está ausente. |
| `seif gov graph <neighbours\|chain>` | | Lê relações direcionadas de governança e cadeias de supersessão. `neighbours <id>` lista vizinhos de 1 salto. `chain <id>` resolve cadeia de supersedes. |
| `seif gov orchestration <init>` | | Registro de papéis (`.seif/orchestration.json`) — maestro + fila de dispatch [free]. |
| `seif gov project <retire <slug>>` | | Gerencia módulos de contexto de projeto na loja local; `retire` arquiva diretório de módulo de projeto e remove entradas ativas do mapper. |
| `seif gov search "<consulta>"` | | Busca artefatos da loja governada elegíveis com engine lexical embarcado. |

---

## 6. Conhecimento e Contexto

| Comando | Subcomandos / flags | O que faz (pelo código) |
|---------|---------------------|-------------------------|
| `seif ingest <source>` | `--name`, `--image`, `--project`, `--author`, `--via`, `--input-kind`, `--root`, `--force` | Anexa prosa externa (arquivo, string bruta, stdin `-`) em unidade `SEIF-KNOWLEDGE-v1` em `.seif/knowledge/<slug>.seif` como versão hash-chained (auto-bootstrapa se ausente). Gate de qualidade nativo (6/9 stance + 3/9 coherence). Conteúdo fraco contribui com aviso, nunca bloqueia. `project.seif` é single-writer (refrescado apenas por `seif context sync`). |
| `seif compress <path>` | `--name`, `--author`, `--via`, `--force`, `--max-files`, `--classification`, `--root`, `--image` | Scanea projeto fonte, extrai topologia semântica (imports, funções, tipos, rotas, classificação) e grava módulo `SEIF-ENVELOPE-v1` `code_topology` em `.seif/projects/<slug>/code.seif`. input_kind = code_topology (gate de qualidade pulado). Slug consciente de git-root. Recusa worktrees Git vinculados. Parsers: Go + python (regex) + genérico (Rust/Java/Kotlin/outros). JS/Dart e Python AST não portados ainda. |
| `seif extract <path>` | `--name`, `--classification`, `--input-kind`, `--no-recursive`, `--force`, `--root`, `--image` | Scanea arquivo/diretório, extrai texto/estrutura JSON/assinaturas de código, classifica, grava unidade `SEIF-KNOWLEDGE-v1` em `.seif/knowledge/<slug>.seif`, registrada no mapper. input_kind resolvido automaticamente (prose → gate roda; code → code_sketch, gate pulado). PDF não suportado. |
| `seif classify <file>` | `--json` | Lê arquivo (ou stdin `-`), escaneia marcadores e palavras-chave sensíveis, reporta nível (PUBLIC/INTERNAL/CONFIDENTIAL). PUBLIC nunca é auto-atribuído (requer asserção explícita do usuário). `--json` emite registro completo de raciocínio. |
| `seif context ...` | (muitos subcomandos em `context*.go`) | Comparação, continuação, entrada, ciclo de vida, projeto, recuperação, worktrees do contexto. |
| `seif memory surface` | `--max-chars`, `--days`, `--format`, `--workspace`, `--include-deprecated` | Emite superfície bootstrap de memória cross-AI com orçamento (capped) a partir de `.seif/memory/MEMORY.md`. Implementação Go nativa do `seif-dev --memory-surface` (paridade INV-THIN-CLIENT, sem Python). Saída text ou json. |

---

## 7. Auditoria e Conformidade

| Comando | O que faz (pelo código) |
|---------|-------------------------|
| `seif audit-coherence` | Reporta coerência do workspace (local, free). `--signed` = envelope pago mediado por engine. |
| `seif audit-cross-refs` | Audita integridade de arestas decisão↔ciclo (c260 D8): `cycle_ref` ↔ `cycle.decisions[]`. |
| `seif audit-discipline` | Reporta Write/Edit observado em subdiretórios reservados de `.seif/` (log de auditoria s83 t3). |
| `seif audit-layout` | Audita layout de filesystem canônico por papel para este host (M10 c273 Wave 10). |
| `seif audit-host` | (audit de host — `audit_host.go`) |
| `seif gate <check>` | Gates de disciplina IA: detecção de escrita shell + escaneamento de classificação. Porta do `seif.plugins.core.enforcement` do Python (mesmos regexes, mensagens de remediação, contrato de exit code). Saída `--json`. Destinado a CI e hooks bash (PreToolUse). |
| `seif tier` | `INV-VERIFICATION-DEPTH`: classifica artefato em 4 profundidades de verificação. Exit 0 = profundidade máxima verificada; exit 1 = qualquer FAILED; exit 2 = artefato malformado. |

---

## 8. Modelo de Objeto e Armazenamento

| Comando | Subcomandos | O que faz (pelo código) |
|---------|-------------|-------------------------|
| `seif objectmodel <build\|verify\|preflight>` | `--workspace`, `--shadow`, `--json`, `--force`, `--gates`, `--strict` | Build/verify/preflight do objeto-modelo (Go-native, INV-THIN-CLIENT). Espelha entry points Python legacy (`seif-dev --build-object-model`, `--verify-object-model`, `--run-pipeline`). Engine permanece autoritativo para regeneração de nucleus G4 + assinatura de manifest G5. |
| `seif object-model <repair\|gc\|farm-gc>` | `--verify`, `--history-depth`, `--orphaned-only` | Manutenção do object-store: `repair` scan do delta-log para corrupção (C1-C5) + quarentena revs quebrados; `gc` poda delta-log, drop de revs órfãos/blobs órfãos; `farm-gc` remove hardlink farms estais cujo owner pid morreu. FS-local, sem engine. |
| `seif store hygiene` | `--apply`, `--keep-convert-store`, `--check-only`, `--json`, `--output` | Retention sweeper da STORE-v2 (c277 Wave 2). Fecha IMPL-9 do memo de schema de artefato de decisão + tabela de retenção §3 do memo de layout-retention. |
| `seif show <workspace@<rev>[:<path>]>` | | Emite UM blob histórico (bytes brutos para stdout) ou lista árvore reconstruída (`path<TAB>hash<TAB>size`). Binary blobs emitem bytes brutos. Sem envelope JSON. |
| `seif reconstruct <workspace@<rev>>` | | Materializa árvore histórica como hardlink farm em `.seif-object-store/reconstruct/<rev-id>-<pid>/` e imprime o caminho da farm. Hardlinks apenas, subdir por pid, FS-local. |

---

## 9. Runtime, Daemon e Operações

| Comando | Subcomandos | O que faz (pelo código) |
|---------|-------------|-------------------------|
| `seif runtime` | | Runtime do SEIF. |
| `seif daemon` | | `seif-daemon`: toggle por-pod por-capabilidade + esqueleto de socket unix (R0). Toda capacidade re-hospedada PAUSADA (não muda comportamento até opt-in). Sem lógica de sync, sem push em tempo real (R1/R2). |
| `seif execution` | | Contexto de execução (projeção de orientação padrão sem arqueologia) — c451. |
| `seif node <init>` | | Cria identidade Node tipada do host uma única vez. Observa Node tipado e topologia limitada. |
| `seif topology resolve` | | Resolve topologia de configuração read-only ao vivo. |
| `seif locus` | | (comando `locus`) |
| `seif orchestrate status` | | Mostra resumo de `orchestration.json` (topologia híbrida de sync). |
| `seif link <export-list>` | | Federação inter-workspace (`SEIF-LINK-v1`). Lista exports configurados de SEIF-LINK. |

---

## 10. Renderização e Integração com Clientes de IA

| Comando | Subcomandos | O que faz (pelo código) |
|---------|-------------|-------------------------|
| `seif render <cursor-rules\|pointers>` | | Regenera alvos de render do workspace. `cursor-rules` refresca `.cursor/rules/*.mdc` a partir da loja SEIF ativa (one-way). |
| `seif render-pointers` | | back-compat top-level para render de pointers. |
| `seif mcp serve` | `--engine-url`, `--log-url`, `--http` | Servidor MCP (Model Context Protocol) deste único binário. Expõe ferramentas de proveniência + classificação (locais, free) e engine-mediated (quality-gate, watermark, sync, log — token-gatadas) para clientes MCP (Cursor, Claude Code, Claude Desktop). Serve sobre stdio ou Streamable HTTP (`--http`). |
| `seif open [path]` | | Resolve estrito + lança/foca SEIF Desktop (`seif open`). |
| `seif setup` | (ver seção 1) | Instala runtime integration para clientes de IA. |

---

## 11. Relatórios e Visibilidade

| Comando | O que faz (pelo código) |
|---------|-------------------------|
| `seif report` | Snapshot estruturado do workspace: identidade, pendentes, ciclos, memória, auditoria, contadores pagos (seção opcional, soft-skip sem credenciais engine). Público vs auditor, shapes de contagem vs seções. |
| `seif recap` | Narrativa time-windowed ("o que eu e minha IA fizemos desde X") a partir de registros já capturados (ciclos abertos/selados, sessões, decisões). Vira standup, relatório de gerente ou changelog. |
| `seif status` | Probe de runtime (contagens, estado). |
| `seif log <list\|get\|verify\|ping>` | Log: list/get/verify/ping. Modo workspace + modo artifact-local (Phase B-early). |
| `seif diff <ref1> <ref2>` | Compara dois refs de artefato SEIF (modo artifact-local, free). Refs: `cycle:<id>`, `pending:<id>`, `decision:<slug>`, `memo:<name>` (deferido). Saídas: unified, structural-json, `--json`. |
| `seif inbox` | Configuração de receptor passivo (c273 Wave 10): declarações de receptor (lado recebedor de distribuição assimétrica). Engine status round-trip (`GET /v1/inbox/<workspace_id>`). |
| `seif how "<intent>"` | Encontra os verbos SEIF mais relevantes para uma intenção em linguagem natural [free, local]. |
| `seif orient` | Orientação convention-first do workspace — sem IDs requeridos. |

---

## 12. Manutenção e Utilitários

| Comando | O que faz (pelo código) |
|---------|-------------------------|
| `seif update` | Auto-atualização Tier 3: resolve última release do GitHub, verifica sha256, swap atômico do binário rodando. Free, sem engine, sem auth. |
| `seif rebuild-registry` | Reconstrói registry (flags validadas em `validateRebuildRegistryFlags`). |
| `seif doctor` | Doctor / diagnóstico. |
| `seif gc` | Garbage collection. |
| `seif repair` | Repair warnings. |
| `seif confirm-action <action>` | Gate humano pré-ação para clientes de IA sem hooks (exit 0/1/2) [free, local]. |
| `seif buildinfo` | Informações de build. |
| `seif version` | Versão. |

---

## 13. Comandos Residuais / Esqueletos (não implementados ou com funcionalidade nula)

| Comando | Estado no código |
|---------|------------------|
| `seif stamp` | Deferido (Phase B): não faz nada útil, sai com erro. |
| `seif daemon` | Esqueleto R0: todas as capacidades PAUSADAS. |
| `seif watermark` | Somente cliente de wire do envelope; DSP real é follow-up. |
| `seif container bootstrap` | Cópia de legacy não automatizada (avisa para rodar `convert-store` do dev-tool). |

---

# Relatório Final: Funcionalidades Desnecessárias / Over-Engineered

A seguir, funcionalidades que, pela leitura direta do código-fonte, considero **desnecessárias, sobre-engendradas ou de valor duvidoso**, com os motivos e as evidências no código.

## 1. `seif stamp` — funcionalidade entregue como "não implementada"

**Por que é desnecessária neste estágio:** O próprio arquivo `stamp.go` declara que o endpoint `/v1/ots/submit` do engine não está implementado (Phase B) e que o comando deve sair com erro não-zero para "não engolir silenciosamente o request". Em outras palavras, o CLI expõe um verbo que não faz nada útil para o usuário final hoje.

**Evidência no código:** `stamp.go` — comentário de cabeçalho: *"The engine endpoint is not yet implemented (Phase B)... this command surfaces a deferral message and exits non-zero"*.

**Conclusão:** Deveria ser removido ou mantido apenas como placeholder interno, não como comando de CLI exposto ao usuário.

---

## 2. `seif daemon` — esqueleto R0 sem capacidade ativa

**Por que é over-engineered:** `daemon.go` declara explicitamente: *"R0 ships the config + toggle + skeleton ONLY — every capability is re-homed PAUSED so re-integration changes no behavior until the operator opts in. No sync-leg logic, no real-time push (those are R1/R2)."* O CLI expõe um comando `daemon` que apenas gerencia configuração/toggle de algo que não faz nada.

**Evidência no código:** `daemon.go` — comentário de cabeçalho e descrição do R0.

**Conclusão:** Sobre-engenharia: expor surface de CLI para um subsistema que está intencionalmente inativo. Adiciona complexidade de cobra, flags, rendering JSON, testes e documentação para zero comportamento observável hoje.

---

## 3. `seif watermark` — cliente de wire de uma feature paga que não existe localmente

**Por que é over-engineered:** `watermark.go` declara: *"In Wave 5b this PR ships ONLY the envelope wire client. The Go DSP port is a follow-up... until then operators must prepare the watermarked audio out-of-band."* O comando expõe parâmetros de DSP (símbolos, reps, duração, amplitude, biblioteca) que o cliente não pode usar, pois o DSP real não foi portado.

**Evidência no código:** `watermark.go` — flags `wmSymbols`, `wmReps`, `wmDurationMS`, `wmAmplitudeDB`, `wmLibrary` documentadas como planejadas, não implementadas.

**Conclusão:** Surface de CLI exposta para parâmetros de um algoritmo que não roda no cliente. É over-engineering expor uma API de parâmetros DSP para uma operação que o usuário deve fazer fora da ferramenta.

---

## 4. `seif report` vs `seif recap` vs `seif status` — sobreposição de propósito

**Por que é desnecessária (pelo menos parcialmente):** Três comandos com proposta de "relatório/visão do workspace":
- `report`: "current-state snapshot" (identidade, pendentes, ciclos, memória, auditoria, contadores pagos).
- `recap`: "time-windowed narrative" a partir de registros já capturados.
- `status`: "runtime probe".

O próprio `report.go` justifica por que não fundiu `report` em `status` (público diferido: operador vs auditor; shape diferido: counts vs sections). Apesar da justificativa, há sobreposição conceitual entre `status`, `report` e `recap`, todos agregando dados já capturados pelo workspace.

**Evidência no código:** `report.go` (Q-REPORT-1 surface) e `recap.go` (sister to `seif report`).

**Conclusão:** Três pontos de entrada para relatórios de workspace aumentam a carga cognitiva do usuário e a superfície de manutenção. `report` e `status` poderiam ser unificados, e `recap` poderia ser uma flag (`--since/--until`) de `report`.

---

## 5. `seif objectmodel` vs `seif object-model` — nomenclatura confusa e surface duplicada

**Por que é over-engineered:** Dois comandos quase idênticos no nome (`objectmodel` e `object-model`) que tratam do mesmo domínio (objeto-modelo do workspace), mas com verbos diferentes:
- `objectmodel`: `build`, `verify`, `preflight`.
- `object-model`: `repair`, `gc`, `farm-gc`.

São duas árvores de comando separadas para o mesmo objeto de domínio, o que é confuso para o usuário (`seif objectmodel ...` vs `seif object-model ...`).

**Evidência no código:** `objectmodel.go` e `object_model.go` — ambos registrados em `root.go` (linhas 93-94), comentários destacam a "clean break" e migração de action-flags.

**Conclusão:** Deveriam ser um único comando `seif object-model <build\|verify\|preflight\|repair\|gc\|farm-gc>`. A separação em dois comandos com nomes quase iguais é over-engineering de namespace.

---

## 6. `seif session` — grupo de descoberta vazio que apenas aponta para `gov session`

**Por que é desnecessário:** `session.go` é um grupo top-level cujo `RunE` apenas chama `cmd.Help()`. Seu `Long` diz: *"session groups optional session helpers and points to governance session verbs... Contract CRUD (create/contribute/close/list/show) lives under: seif gov session"*. Ou seja, `seif session` não faz nada além de redirecionar para `seif gov session`.

**Evidência no código:** `session.go` — `RunE: func(...) { return cmd.Help() }`.

**Conclusão:** Comando de nível superior que é apenas um ponteiro para outro comando. Adiciona surface de CLI sem comportamento próprio.

---

## 7. `seif memory` vs `seif gov memory` — domínio de memória dividido em dois comandos

**Por que é over-engineered:** `memoryCmd` (top-level, `memory_surface.go`) expõe `surface` — emissão de superfície de memória cross-AI com orçamento. `gov memory` expõe CRUD + audit + delete/purge/flag. O próprio código admite: *"The `gov memory` group hosts the integrity audit + the free-tier add/update/remove writers (until full unification in a later wave)."* Ou seja, há planejamento explícito de unificação que ainda não aconteceu.

**Evidência no código:** `memory_surface.go` — comentário de cabeçalho de `memoryCmd`.

**Conclusão:** Duas entradas de CLI para o mesmo domínio (memória cross-AI) com divisão arbitrária entre "surface" e "CRUD/audit". Deveriam ser unificadas em um único `seif memory`.

---

## 8. `seif distribution` — wrapper fino com um único subcomando

**Por que é desnecessária:** `distribution.go` expõe apenas `qualify`, que lê um arquivo JSON de entrada (`--input`, obrigatório) e chama `application.QualifyDistributionMatrix`. Não há lógica de CLI própria além de ler o arquivo e escrever JSON de saída. É basicamente um exposto de uma função da biblioteca `application`.

**Evidência no código:** `distribution.go` — `distributionQualifyCmd` lê `distributionInput`, `json.Unmarshal`, `application.QualifyDistributionMatrix(input)`, `writeJSON`.

**Conclusão:** Poderia ser uma função interna ou parte de outro comando; expor como top-level `seif distribution qualify` é sobre-exposição de uma utilidade de biblioteca.

---

## 9. `seif how` e `seif orient` — utilitários de descoberta que duplicam `--help`

**Por que é desnecessário:** `how` ("Find the most relevant SEIF verbs for a natural-language intent") e `orient` ("Convention-first workspace orientation — no IDs required") são basicamente camadas de descoberta sobre comandos que já existem. Em um CLI com ~70 comandos top-level, adicionar dois comandos de "como fazer" aumenta superfície sem entregar capacidade nova.

**Evidência no código:** `how.go`, `orient.go` — descritores de propósito geral.

**Conclusão:** Sobre-engenharia de UX: em vez de simplificar o `--help` ou organizar melhor os comandos, adiciona comandos separados para descobrir comandos.

---

## 10. `seif confirm-action` — gate humano de uso extremamente restrito

**Por que é desnecessário:** Exit code 0/1/2 para "pre-action human gate for hookless AI clients". É uma utilidade de shell muito específica que não se justifica como comando top-level de CLI.

**Evidência no código:** `confirm.go` — `confirmActionCmd`, Short: "Pre-action human gate for hookless AI clients (exit 0/1/2) [free, local]".

**Conclusão:** Poderia ser um script shell de uma linha ou uma flag de outro comando. Expor como comando top-level é over-engineering.

---

## 14. Tools do Servidor MCP (`seif mcp serve`)

O servidor MCP é exposto pelo único binário Go (`seif mcp serve`, stdio ou Streamable HTTP via `--http`). As tools são registradas em `internal/mcp/server.go` (`BuildServer`) e seu catálogo/metadado em `internal/mcp/catalog.go` (`toolDocMeta`). Cada tool tem um **tier** (`local` = grátis, sem rede; `engine` = mediado pelo SEIF engine, token-gated, paga) e um mapeamento opcional para um comando CLI equivalente (`MapsTo`).

### 14.1. Runtime, identidade e autoridade (server-owned / local)

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `runtime_identity` | local | `runtimeIdentity` → `application.ObserveSelfRuntimeLeg` | — (server-owned; build provenance, role, capabilities do próprio processo MCP) |
| `runtime_observation` | local | `runtimeObservation` → `appruntime.ObserveHost` + `application.ObserveRuntimeTopology` | — (observação point-in-time do runtime e host local) |
| `runtime_proposal` | local | `runtimeProposal` → `application.ProposeRuntimeInterpretation` | — (interpreta observação em transições candidatas, read-only) |
| `governed_runtime_execution` | local | `cfg.governedRuntimeExecution` → `application.RequestGovernedRuntimeExecution` | `seif runtime request-execution` (progressão governada ENSURE_ENGINE_RUNTIME_ACTIVE; não executa efeito) |
| `product_operation` | local | `cfg.productOperation` → `productoperation.NewOracleSurface` (discover/qualify/invoke) | `seif runtime operation` (MATERIALIZE_ENVIRONMENT_RUNTIME_ON_NODE, ENSURE_ENGINE_RUNTIME_ACTIVE, MATERIALIZE_WORKSPACE_RESOURCE) |
| `authority_control_discovery` | local | `cfg.authorityControlDiscovery` → `productoperation.DiscoverAuthorityControl` | `seif runtime authority-control` |
| `authority_control_bind` | engine | `cfg.authorityControlBind` → `productoperation.BindWorkspaceResourceSubject` | `seif runtime authority-control bind` |
| `authority_control_grant` | engine | `cfg.authorityControlGrant` → `productoperation.CreateWorkspaceResourceGrant` | `seif runtime authority-control grant` |
| `authority_control_revoke` | engine | `cfg.authorityControlRevoke` → `productoperation.RevokeExactGrant` | `seif runtime authority-control revoke` |
| `authority_control_admit` | engine | `cfg.authorityControlAdmit` → `productoperation.AdmitWorkspaceResourceRequest` | `seif runtime authority-control admit` |
| `authority_control_observe` | engine | `cfg.authorityControlObserve` → `productoperation.ObserveClaim` | `seif runtime authority-control observe` |
| `authority_control_abandon` | engine | `cfg.authorityControlAbandon` → `productoperation.AbandonUnusedClaim` | `seif runtime authority-control abandon` |

### 14.2. Proveniência e artefatos (local)

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `provenance_sign` | local | `cfg.provenanceSign` → `protocol.BuildFrame` | `seif sign` (assinatura Ed25519 local, grava frame em `.seif/evidence/`) |
| `provenance_verify` | local | `provenanceVerify` → `protocol.VerifyFrame` | `seif verify` (recomputa hash, checa assinatura, re-deriva evidence_id) |
| `artifact_read` | local | `artifactRead` → `protocol.ParseEnvelopeFile` | — (leitura de envelope `.seif`: frontmatter + body) |
| `artifact_validate` | local | `artifactValidate` → `protocol.ParseEnvelopeFile` / `pendingwrite.ValidatePending` / `protocol.ValidateRegisteredEnvelope` | — (validação estrutural de artefato `.seif`) |

### 14.3. Conhecimento, contexto e memória

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `classification_check` | local | `classificationCheck` → `protocol.Classify` | `seif classify` |
| `context_query` | local | `cfg.contextQuery` → `chunk.QueryWithCorpus` | `seif context query` (pré-filtro léxico sobre chunks, refs não resolvidos) |
| `context_retrieve` | engine | `cfg.contextRetrieve` → `retriever` (slices resolvidos pelo engine) | `seif context retrieve` (slices reais após refs; fail-soft se engine inalcançável) |
| `context_project` | local | `cfg.contextProject` (application context projection) | `seif context project` |
| `memory_surface` | engine | `cfg.memorySurface` → leitura de `.seif/memory/MEMORY.md` | `seif memory surface` (capped cross-AI memory bootstrap) |
| `memory_query` | local | `cfg.memoryQuery` → `memory/recall` (ranked hits + Ollama semantic blend) | `seif memory query` |
| `how` | local | `cfg.howTool` (ranked verb-docs do capability catalog) | `seif how` (encontra verbo SEIF para intenção em linguagem natural) |

### 14.4. Sincronização, log de transparência e watermark (engine, token-gated)

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `sync` | engine | `cfg.syncTool` → `engine.RunSync` | `seif push` (push `.seif/` para espelho do engine + transparency log) |
| `log_get` | engine | `cfg.logGet` → `translog.Fetch` + `translog.Verify` | transparency log read (verificação RFC-6962 + STH independente) |
| `log_append` | engine | `cfg.logAppend` → `translog.Append` | transparency log append (submete attestation) |
| `watermark_embed` | engine | `cfg.watermarkEmbed` → `engine.WatermarkEnvelope` (operation "embed") | `seif watermark embed` (envelope de áudio; paga) |
| `watermark_extract` | engine | `cfg.watermarkExtract` → `engine.WatermarkEnvelope` (operation "extract") | `seif watermark extract` (paga) |

### 14.5. Orientação, nó, topologia e perspectiva (local)

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `session_orient` | engine | `cfg.sessionOrient` (snapshot workspace + task context + memory) | on-demand workspace context/memory snapshot |
| `product_motor` | local | `cfg.productMotor` → `productmotor.Resolve` | `seif go` (perspective + offline Suite topology + next transitions) |
| `node_perspective` | local | `cfg.nodePerspective` (host Node registry) | `seif node-perspective` (descoberta de workspaces locais sem CWD) |
| `configuration_topology` | local | `cfg.configurationTopology` (typed read-only topology) | `seif topology resolve` |
| `open_perspective` | local | `cfg.openPerspective` (one-hop grounded Product relation traversal) | `seif open-perspective` |
| `expand_source` | local | `cfg.expandSource` (bounded read-only material observations) | source/material inspection (read-only) |
| `execution_trace` | local | `cfg.executionTrace` (composição de trace de execução/observação/evidência) | `seif execution-trace` (read-only) |

### 14.6. Relay (handoff entre agentes, local)

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `relay_assignments` | local | `cfg.relayAssignments` | `seif relay assignments` (lista handoffs ativos) |
| `relay_poll` | local | `cfg.relayPoll` | `seif relay poll` (poll filtrado de progresso de peer) |
| `relay_claim` | local | `cfg.relayClaim` | `seif relay claim` (assume propriedade de um slug) |
| `relay_next` | local | `cfg.relayNext` | `seif relay next` (reivindica brief mais antigo da fila) |
| `relay_release` | local | `cfg.relayRelease` | `seif relay release` (devolve claim à fila) |
| `relay_close` | local | `cfg.relayClose` | `seif relay close` (finaliza atribuição terminalmente) |
| `relay_cancel` | local | `cfg.relayCancel` | `seif relay cancel` (retira brief nunca-claimado) |
| `relay_inbox_send` | local | `cfg.relayInboxSend` | `seif relay inbox send` (deixa PEER-NOTE durável) |
| `relay_inbox_mine` | local | `cfg.relayInboxMine` | `seif relay inbox mine` (lê PEER-NOTEs endereçados a si) |
| `relay_notify` | local | `cfg.relayNotifyTool` | `seif relay notify` (escreve PEER-NOTE + publica pointer no bus) |
| `relay_peers` | local | `cfg.relayPeers` | `seif relay peers` (roster de SEIF_EXECUTOR_IDs ativos) |

### 14.7. Fleet / tenant proxy (engine HTTP, token-gated — c706 TRACK A)

| Tool MCP | Tier | Função Go que invoca (handler) | Equivalente CLI / processo |
|----------|------|-------------------------------|----------------------------|
| `list_pods` | engine | `cfg.listPods` (GET engine pods) | `seif pod list` |
| `get_pod` | engine | `cfg.getPod` (GET engine pod por namespace id) | `seif pod show` |
| `get_workspace_summary` | engine | `cfg.getWorkspaceSummary` (GET enriched workspace summary) | engine workspace summary |
| `get_hygiene_status` | engine | `cfg.getHygieneStatus` (STORE-v2 hygiene status) | store-v2 hygiene status |
| `get_members_status` | engine | `cfg.getMembersStatus` (members snapshot status) | members snapshot status |
| `submit_local_snapshot` | engine | `cfg.submitLocalSnapshot` (submite snapshot local ao engine) | `seif … --push-snapshot` |

**Contagem total de tools MCP:** 63 (sendo 22 engine/token-gated e 41 local/free).

**Observação de design:** o MCP espelha diretamente a superfície do CLI — quase toda tool tem um `MapsTo` para um comando `seif` existente. Isso reforça o problema de duplicação de superfície identificado na seção de over-engineering: o mesmo comportamento (ex: `provenance_sign` ≈ `seif sign`, `sync` ≈ `seif push`, `memory_surface` ≈ `seif memory surface`) está acessível por **dois** pontos de entrada (CLI e MCP), duplicando a manutenção de flags, parsing e rendering.

---

## Relatório Final: Funcionalidades Desnecessárias / Over-Engineered

A seguir, funcionalidades que, pela leitura direta do código-fonte (CLI + servidor MCP), considero **desnecessárias, sobre-engendradas ou de valor duvidoso**, com os motivos e as evidências no código.

### 1. `seif stamp` — funcionalidade entregue como "não implementada"

**Por que é desnecessária neste estágio:** O próprio arquivo `stamp.go` declara que o endpoint `/v1/ots/submit` do engine não está implementado (Phase B) e que o comando deve sair com erro não-zero para "não engolir silenciosamente o request". Em outras palavras, o CLI expõe um verbo que não faz nada útil para o usuário final hoje.

**Evidência no código:** `stamp.go` — comentário de cabeçalho: *"The engine endpoint is not yet implemented (Phase B)... this command surfaces a deferral message and exits non-zero"*.

**Conclusão:** Deveria ser removido ou mantido apenas como placeholder interno, não como comando de CLI exposto ao usuário.

### 2. `seif daemon` — esqueleto R0 sem capacidade ativa

**Por que é over-engineered:** `daemon.go` declara explicitamente: *"R0 ships the config + toggle + skeleton ONLY — every capability is re-homed PAUSED so re-integration changes no behavior until the operator opts in. No sync-leg logic, no real-time push (those are R1/R2)."* O CLI expõe um comando `daemon` que apenas gerencia configuração/toggle de algo que não faz nada.

**Evidência no código:** `daemon.go` — comentário de cabeçalho e descrição do R0.

**Conclusão:** Sobre-engenharia: expor surface de CLI para um subsistema que está intencionalmente inativo. Adiciona complexidade de cobra, flags, rendering JSON, testes e documentação para zero comportamento observável hoje.

### 3. `seif watermark` (CLI e MCP `watermark_embed`/`watermark_extract`) — cliente de wire de uma feature paga que não existe localmente

**Por que é over-engineered:** `watermark.go` declara: *"In Wave 5b this PR ships ONLY the envelope wire client. The Go DSP port is a follow-up... until then operators must prepare the watermarked audio out-of-band."* O comando expõe parâmetros de DSP (símbolos, reps, duração, amplitude, biblioteca) que o cliente não pode usar, pois o DSP real não foi portado. O mesmo vale para as tools MCP `watermark_embed` / `watermark_extract`, que encaminham esses parâmetros ao engine sem realizar qualquer DSP local.

**Evidência no código:** `watermark.go` — flags `wmSymbols`, `wmReps`, `wmDurationMS`, `wmAmplitudeDB`, `wmLibrary` documentadas como planejadas, não implementadas. `server.go` — `watermarkEmbed`/`watermarkExtract` apenas hasheiam arquivos e POST para `engine.WatermarkEnvelope`.

**Conclusão:** Surface de CLI e MCP exposta para parâmetros de um algoritmo que não roda localmente. É over-engineering expor uma API de parâmetros DSP para uma operação que o usuário deve fazer fora da ferramenta.

### 4. `seif report` vs `seif recap` vs `seif status` vs MCP `session_orient` — sobreposição de propósito

**Por que é desnecessária (pelo menos parcialmente):** Quatro pontos de entrada com proposta de "relatório/visão do workspace":
- `report`: current-state snapshot (identidade, pendentes, ciclos, memória, auditoria, contadores pagos).
- `recap`: time-windowed narrativa a partir de registros já capturados.
- `status`: runtime probe.
- `session_orient` (MCP): snapshot on-demand de workspace state, task context e memory.

O próprio `report.go` justifica por que não fundiu `report` em `status` (público diferido: operador vs auditor; shape diferido: counts vs sections). Apesar da justificativa, há sobreposição conceitual entre todos eles, todos agregando dados já capturados pelo workspace.

**Evidência no código:** `report.go` (Q-REPORT-1 surface), `recap.go` (sister to `seif report`), `server.go` — `session_orient`.

**Conclusão:** Quatro pontos de entrada para relatórios de workspace aumentam a carga cognitiva do usuário e a superfície de manutenção. `report` e `status` poderiam ser unificados, e `recap`/`session_orient` poderiam ser flags (`--since/--until`) de `report`.

### 5. `seif objectmodel` vs `seif object-model` — nomenclatura confusa e surface duplicada

**Por que é over-engineered:** Dois comandos quase idênticos no nome (`objectmodel` e `object-model`) que tratam do mesmo domínio (objeto-modelo do workspace), mas com verbos diferentes:
- `objectmodel`: `build`, `verify`, `preflight`.
- `object-model`: `repair`, `gc`, `farm-gc`.

São duas árvores de comando separadas para o mesmo objeto de domínio, o que é confuso para o usuário (`seif objectmodel ...` vs `seif object-model ...`).

**Evidência no código:** `objectmodel.go` e `object_model.go` — ambos registrados em `root.go` (linhas 93-94), comentários destacam a "clean break" e migração de action-flags.

**Conclusão:** Deveriam ser um único comando `seif object-model <build\|verify\|preflight\|repair\|gc\|farm-gc>`. A separação em dois comandos com nomes quase iguais é over-engineering de namespace.

### 6. `seif session` — grupo de descoberta vazio que apenas aponta para `gov session`

**Por que é desnecessário:** `session.go` é um grupo top-level cujo `RunE` apenas chama `cmd.Help()`. Seu `Long` diz: *"session groups optional session helpers and points to governance session verbs... Contract CRUD (create/contribute/close/list/show) lives under: seif gov session"*. Ou seja, `seif session` não faz nada além de redirecionar para `seif gov session`.

**Evidência no código:** `session.go` — `RunE: func(...) { return cmd.Help() }`.

**Conclusão:** Comando de nível superior que é apenas um ponteiro para outro comando. Adiciona surface de CLI sem comportamento próprio.

### 7. `seif memory` vs `seif gov memory` vs MCP `memory_surface`/`memory_query` — domínio de memória dividido em múltiplos pontos

**Por que é over-engineered:** `memoryCmd` (top-level, `memory_surface.go`) expõe `surface`. `gov memory` expõe CRUD + audit + delete/purge/flag. O MCP expõe `memory_surface` (engine) e `memory_query` (local). O próprio código admite: *"The `gov memory` group hosts the integrity audit + the free-tier add/update/remove writers (until full unification in a later wave)."* Ou seja, há planejamento explícito de unificação que ainda não aconteceu, e o MCP adiciona ainda mais entradas para o mesmo domínio.

**Evidência no código:** `memory_surface.go` — comentário de cabeçalho de `memoryCmd`. `server.go` — `memory_surface` e `memory_query`.

**Conclusão:** Três entradas de CLI/MCP para o mesmo domínio (memória cross-AI) com divisão arbitrária entre "surface", "CRUD/audit" e "query". Deveriam ser unificadas em um único `seif memory` (CLI) com uma única tool MCP correspondente.

### 8. `seif distribution` — wrapper fino com um único subcomando

**Por que é desnecessária:** `distribution.go` expõe apenas `qualify`, que lê um arquivo JSON de entrada (`--input`, obrigatório) e chama `application.QualifyDistributionMatrix`. Não há lógica de CLI própria além de ler o arquivo e escrever JSON de saída. É basicamente um exposto de uma função da biblioteca `application`.

**Evidência no código:** `distribution.go` — `distributionQualifyCmd` lê `distributionInput`, `json.Unmarshal`, `application.QualifyDistributionMatrix(input)`, `writeJSON`.

**Conclusão:** Poderia ser uma função interna ou parte de outro comando; expor como top-level `seif distribution qualify` é sobre-exposição de uma utilidade de biblioteca.

### 9. `seif how` e `seif orient` vs MCP `how` — utilitários de descoberta que duplicam `--help`

**Por que é desnecessário:** `how` ("Find the most relevant SEIF verbs for a natural-language intent") e `orient` ("Convention-first workspace orientation — no IDs required") são basicamente camadas de descoberta sobre comandos que já existem. O MCP expõe `how` com a mesma proposta. Em um CLI com ~70 comandos top-level mais 56 tools MCP, adicionar comandos/tools de "como fazer" aumenta superfície sem entregar capacidade nova.

**Evidência no código:** `how.go`, `orient.go`, `server.go` — `howTool`.

**Conclusão:** Sobre-engenharia de UX: em vez de simplificar o `--help` ou organizar melhor os comandos, adiciona comandos e tools separados para descobrir comandos.

### 10. `seif confirm-action` — gate humano de uso extremamente restrito

**Por que é desnecessário:** Exit code 0/1/2 para "pre-action human gate for hookless AI clients". É uma utilidade de shell muito específica que não se justifica como comando top-level de CLI.

**Evidência no código:** `confirm.go` — `confirmActionCmd`, Short: "Pre-action human gate for hookless AI clients (exit 0/1/2) [free, local]".

**Conclusão:** Poderia ser um script shell de uma linha ou uma flag de outro comando. Expor como comando top-level é over-engineering.

---

### Resumo Executivo Atualizado

| Categoria | Quantidade | Observação principal |
|-----------|-----------|---------------------|
| Comandos CLI com comportamento útil implementado | ~55 | Core de assinatura, verificação, governança, workspace, conhecimento, auditoria, runtime, MCP, relatórios |
| Tools MCP | 63 | 41 local/free + 22 engine/token-gated; espelham diretamente o CLI (duplicação de superfície) |
| Comandos esqueletos / não implementados | ~4 | `stamp`, `daemon`, `watermark` (parcial), `container bootstrap` (parcial) |
| Comandos/tools redundantes / sobrepostos | ~8 | `report`/`recap`/`status`/`session_orient`, `objectmodel`/`object-model`, `memory`/`gov memory`/`memory_surface`/`memory_query`, `session` (ponteiro), `how`/`orient`/`how`(MCP) |
| Comandos de valor duvidoso / finos | ~4 | `distribution`, `confirm-action`, `watermark` (DSP ausente), `stamp` (não implementado) |

**Recomendação geral:** O CLI `seif` sofre de "feature bloat" impulsionado por memos de design e waves de entrega (Wave 2, 7, 8, 10, 11, 13 etc.) que expõem cada superfície de biblioteca como um comando top-level Cobra **e** como uma tool MCP. O servidor MCP duplica quase 1:1 a superfície do CLI (56 tools espelhando ~70 comandos), o que dobra a manutenção de flags, parsing e rendering sem adicionar capacidade funcional nova. Muitos comandos são esqueletos intencionais (stamp, daemon) ou wrappers finos sobre funções internas (distribution, confirm-action). A unificação de `objectmodel`+`object-model`, `memory`+`gov memory`, `report`+`status`+`recap`, a remoção de `session`, `stamp` e `confirm-action`, e a revisão crítica de quais tools MCP realmente justificam existência separada do CLI, reduziriam significativamente a superfície de manutenção sem perder capacidade funcional para o usuário.

---

*Relatório gerado a partir da leitura direta do código-fonte de `/home/user/Documents/seif-cli` (ground truth), em 02/12/2026.*

## Recursos C3 e famílias Cobra confirmadas em ac77c34

O CLI passou a compilar o store governado como projeto de contexto (`seif ctx compile-store`), selecionar (`seif ctx select`) e expandir referências (`seif ctx expand`) respeitando política, fronteira, frescor e orçamento. `seif gov context-policy set` instala política por perfil; `seif task context` trata o contexto da tarefa. A seleção e a expansão persistem estado operacional fora da raiz governada.

A superfície Cobra também inclui famílias `claim`, `pod`, `resource`, `room`, `relay`, `daemon`, `node`, `schema`, `stream`, `worktree`, `context`, `store`, `gov invariant`, `gov mapper`, `gov orchestration`, `gov pending`, `gov seed`, `gov session`, além de `start`, `debate`, `heal` e `reflog`. Consulte [`docs/reference/commands.md`](../../seif-cli/docs/reference/commands.md) na revisão ac77c34 para a lista gerada e descrições dos subcomandos. A contagem de 390 é de entradas registradas Cobra, não de nós agregados visualmente neste grafo.

O MCP principal inclui também `context_select`, `context_expand`, `ollama_chat` e `seif_invoke`, completando 56 tools; o servidor contextual mantém 8 tools próprias.

## Perímetro do ecossistema após C3

O manifesto retém oito membros: `seif-cli`, `seif-engine`, `seif-log`, `seif-protocol`, `seif-schema`, `seif-protocol-contract`, `seif-core` e `seif-application` (release candidato 0.7.0-rc.0). Foram arquivados como privados `seif-projection`, `seif-observability`, `seif-agent-runtime` e `seif-llm-core`; projeção e wire de observação agora pertencem ao `seif-application`. A camada 4 (`coord-ai-workstation` e `seif-context-workstation`) está desligada do protocolo; menções nesses documentos descrevem contexto histórico e não alvos ativos. Issues #537, #538 e #539 e PR #540 documentam o risco histórico de `ctx init`, paridade CLI/MCP e alinhamento do catálogo.
