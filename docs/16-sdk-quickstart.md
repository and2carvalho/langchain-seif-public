# 16. SDK Quickstart (executável)

Este guia demonstra o fluxo programático principal de `langchain_seif.seif_editor` e `langchain_seif.framework_assets` sem gravar diretamente em `.seif/` e sem expor credenciais.

O primeiro bloco Python abaixo é executado automaticamente por `tests/test_sdk_docs_l18.py` em um diretório temporário isolado (`HOME`, `SEIF_HOME` e `cwd` próprios).

```python
import hashlib
from pathlib import Path

from langchain_seif.framework_assets import ler_candidato
from langchain_seif.seif_editor import (
    COMPOSITION_SCHEMA_V1,
    FlowBinding,
    Role,
    Team,
    UnknownToolError,
)

# 1. Definir papel, fluxo e equipe com validação fail-closed
prompt = "Execute somente operações autorizadas."
prompt_digest = "sha256:" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()

planner = Role(
    id="editor-planner",
    description="Planeja fatias pequenas dentro do escopo autorizado.",
    prompt_id="planner-prompt",
    skills=("approved-skill",),
    tools=("tool:ctx.read",),
    onboarding_profile="standard",
)
team = Team(
    id="editor-quickstart",
    description="Equipe mínima do quickstart.",
    roles=(planner,),
    flows=(
        FlowBinding(
            id="step-plan",
            role_id="editor-planner",
            action="tool:ctx.read",
            requires_approval=True,
        ),
    ),
    remotes=("origin",),
)

# 2. Verificar bloqueio de tools desconhecidas
team.validate_tools({"tool:ctx.read"})
try:
    team.validate_tools(set())
except UnknownToolError:
    pass
else:
    raise AssertionError("tool não autorizada deveria falhar fechado")

# 3. Exportar candidato Layer 2 fora de .seif/ (prompts fixados por digest e skill production)
out_dir = Path(globals().get("OUT_DIR", "."))
candidate_path = out_dir / "layer2-candidate.json"
written = team.write_layer2_candidate(
    candidate_path,
    prompts={"planner-prompt": prompt},
    skills={"approved-skill": {"production_label": "production", "version_digest": prompt_digest}},
    source_revision="quickstart-rev-1",
)
assert ler_candidato(candidate_path) == written
assert COMPOSITION_SCHEMA_V1 == "seif.composition.v1"
```

## Operações com o CLI oficial

Para inspecionar ou gerenciar endpoints de Engine (`remotes`), use `Remote` sempre com `HOME`/`SEIF_HOME` apropriados (nunca grave credenciais na URL; use `token_file`):

- `Remote.list()` → `seif remote list --json`
- `Remote.get_default()` → `seif remote get-default --json` (preserva `SEIF_ENGINE_URL` explícito do chamador sem mascarar remotes configurados com o default em cache de `ambiente_seif()`)
- `Role.governance_rules()` → `seif role governance --json`

## Limites explícitos

- `Role.apply()` e `Team.apply()` levantam `MissingCliVerbError` porque o `seif-cli` ainda não expõe verbo para persistir papéis/equipes diretamente.
- Escrever em `.seif/` (ou `.SEIF/` em filesystems case-insensitive) ou em um destino final symlink via `Team.write_layer2_candidate()` é recusado.
- Consulte [17-sdk-api-reference.md](17-sdk-api-reference.md), [18-sdk-package-examples.md](18-sdk-package-examples.md) e [19-deprecation-policy.md](19-deprecation-policy.md).
