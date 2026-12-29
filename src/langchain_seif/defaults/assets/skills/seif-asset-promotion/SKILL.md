---
name: seif-asset-promotion
description: Turn a governed asset (a skill, prompt or tool captured with seif gov absorb) into a production asset of the workspace. Draft the decision with its asset_activation amendments, hand ratification to the owner, then apply the labels with the bundled tool. Use when a new or changed skill, policy-bound tool or prompt must reach the entry envelope.
license: MIT
---

# Promoting a governed asset

An asset version becomes usable as an instruction only when it holds the `production` label in an environment. The label moves only through a decision that the owner ratified. The flow below has four steps, and the agent never ratifies.

## 1. Capture the version
`seif gov absorb <dir> --from agent-skills --cycle <open cycle> --source-location <repo>/<path>`

The directory follows the Agent Skills format: `SKILL.md` with `name` and `description`, plus optional `scripts/`, `references/` and `assets/`. Edit the source and absorb again; never edit an absorbed asset. Note the `version_digest` of the new version.

## 2. Draft the decision
- `seif gov decision create <slug> --title … --proposed-by <you> --rationale … --evidence-ref … --alternative "<option> — <why not>"`.
- One amendment per asset:
  ```
  seif gov amend .seif/modules/decisions/<decision>.seif --id amend-00N-asset-activation-<asset> \
    --entry '{"scope":"asset-activation","asset_activation":{"action":"promote","scope":{"asset_id":"<asset>","dependencies":[],"environment":"live","label":"production","version_digest":"<digest>","workspace_id":"<ws id>"}}}'
  ```
- Create a pending for the owner that names the decision and the command of step 4.
- If the assets change again before ratification, withdraw the draft (`seif gov decision withdraw <id> --author <you> --reason …`) and create a new one. Do not leave activations for versions nobody should use.

## 3. Ratification is the owner's
The owner runs `seif gov decision ratify <decision> --author <owner> --note …` in his own terminal, outside an agent session.

## 4. Apply the labels
```
python3 skills/seif-asset-promotion/scripts/promote-ratified-assets.py <decision> --dry-run
python3 skills/seif-asset-promotion/scripts/promote-ratified-assets.py <decision>
```
The tool reads the ratified decision and finds the revision in its content-addressed snapshot. For each activation the ratification covered, it computes `expected_revision`, the version that holds the label now and the `event_id`, then writes the `label_set` event through `seif gov amend`. It is idempotent, and it never moves a label back to an older version, so running it on an old decision is safe.

Then check `seif context entry --json`: the asset is in `governing.skills` with `inclusion_reason: production_label`. Consume the pending.
