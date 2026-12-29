# 17. Referência de API — `langchain_seif.seif_editor` e `framework_assets`

Toda operação de leitura/escrita sobre estado governado segue `INV-CLI-DISCIPLINE`: subprocessos usam `subprocess.run(..., shell=False)` através de `SeifRunner` e nunca escrevem diretamente em `.seif/`.

## 1. Projeto e Composição (`seif_editor.project`)

| Símbolo | Responsabilidade |
|---|---|
| `COMPOSITION_SCHEMA_V1` | Constante canônica `"seif.composition.v1"`. |
| `LEGACY_COMPOSITION_SCHEMA_V1` | Constante legada `"seif-composition.v1"` (aceita apenas na leitura, com aviso). |
| `composition_digest_v1(doc)` | Calcula o digest RFC 8785 JCS SHA-256 excluindo o campo `digest`. |
| `validate_composition_v1(doc, *, composition_lock_doc=None, package_docs=None)` | Validação estrita do documento `seif.composition.v1` (chaves fechadas, ordem canônica estrita, sem pins/pontos duplicados ou conflitantes); em `package_docs`, valida `schema`, `id`, `scope`, `version`, `digest` JCS e `composition_points` (não executa o schema JSON completo de `seif.package.v1`). |
| `parse_composition_v1(doc, ...)` | Lê `seif.composition.v1` ou normaliza `seif-composition.v1` (com `logger.warning` e `DeprecationWarning` no frame do chamador). |
| `Composition` | Dataclass umbrella (E37) com `to_dict()`, `from_dict()`, `to_protocol_dict()` (falha fechado sem fabricar `digest`/`lock`) e `from_protocol_dict()`. |
| `Project`, `discover_composition`, `open_workspace_by_id`, `list_workspace_resources` | `Project.open()` usa `seif workspace describe --json` e `ProjectResources.context_projects()` usa `seif workspace member list|get`; `discover_composition()` lê declarações locais read-only (`workspace.seif.json`, `seif-project.json`, `seif.yaml`, `.seif/identity`); `open_workspace_by_id()` tenta `Project.open()` e cai em `Project.open_instance()` (leitura JSON). |

## 2. Agentes, Equipes, Fluxos e Remotes (`seif_editor.agents`)

Modelos Pydantic imutáveis (`ConfigDict(extra="forbid", frozen=True)`):

| Símbolo | Responsabilidade |
|---|---|
| `Role` | Declara `id`, `description`, `prompt_id`, `skills`, `tools`, `capabilities_requested`, `onboarding_profile`. `validate_tools()` falha fechado com `UnknownToolError`. `governance_rules()` executa `seif role governance --json`. `apply()` levanta `MissingCliVerbError`. |
| `FlowBinding` | Vincula `id`, `role_id`, `action`, `input_ref`, `requires_approval` (default `True`). |
| `Team` | Compõe `roles`, `flows` (valida existência do papel e declaração da tool no papel) e `remotes` (apenas nomes). `validate_tools()` verifica roles e flows. `to_layer2_candidate()` e `write_layer2_candidate()` delegam a `exportar_layer2_candidato()`/`gravar_candidato()` com limites superiores do schema e recusa de `.seif/` (case-insensitive) e symlinks. `apply()` levanta `MissingCliVerbError`. |
| `Remote`, `RemoteEntry`, `RemoteResolution` | Encapsula `seif remote add|list|remove|rename|get-default|set-default --json` com tipagem JSON estrita. Rejeita credenciais embutidas na URL, prefixos conhecidos de segredo (`sk-`, `gh[pousr]_`, `AKIA`, `AIza`, headers PEM, `Bearer`), portas inválidas, `token_file` com espaços externos e `http://` sem `allow_http=True`. `get_default()` repassa `os.environ.get("SEIF_ENGINE_URL", "")`. |
| `UnknownToolError` | Exceção levantada quando uma tool declarada não está no conjunto autorizado. |

## 3. Boot e Ratificação (`seif_editor.boot`, `seif_editor.ratification`)

| Símbolo | Responsabilidade |
|---|---|
| `Boot`, `View`, `Studio`, `Workstation`, `AdapterConfig`, `ContextConfig`, `RoomConfig` | Validação `seif.boot.v1` e delegação para `seif boot plan|validate|apply`. `Studio` é a superfície única; `Workstation` é alias compatível depreciado, emite `DeprecationWarning` e será removido em 2027-01-31. Seus presets passam a emitir views `studio`. |
| `Asset`, `DesignMemo`, `RatificationCycle`, `MemoRatification`, `promote_asset` | Ciclo de proposta/emenda/apply via `seif gov`, mais `seif config admit-asset` (em `promote_asset` para `context-policy`/`extension-schema`) e `seif push` (em `RatificationCycle.promote()`). Sem `ratify()` no código do agente. |

## 4. Exportação Layer 2 e Candidatos Inertes (`framework_assets`)

| Função | Garantia principal |
|---|---|
| `exportar_layer2_candidato(...)` | Fixa `version` e `digest` (SHA-256) de cada prompt, recusa prompts `CONFIDENTIAL`, recusa skills sem `production_label == "production"` e `version_digest`, emite `seif.layer2.declaration.v0`. |
| `gravar_candidato(path, candidate)` / `ler_candidato(path)` | `gravar_candidato` aplica limite de 1 MiB e grava o JSON canônico fora de `.seif/`; `ler_candidato` verifica o digest e recusa chaves JSON duplicadas ou números inválidos. |
| `importar_template_candidato(root, *, source, license)` | Lê template como bytes inertes, recusa symlinks e marcadores de segredo, nunca executa scripts. |
| `selecionar_modelo_governanca(model, *, required_capabilities)` | Verifica compatibilidade declarada sem impor políticas externas. |
| `default_eligibility(asset)` | Exige `decision_id`, `decision_digest`, decisão `RATIFIED`, `production_label == "production"` e digests de versão/release/pacote. |
| `freshness(...)`, `suggestion(...)`, `proposal(...)`, `ui_fact(...)` | Mantêm frescor, origem (`deterministic` × `llm`), revisão e incógnitas explícitos. |
