# Associating a sovereign workspace with a project composition

A project composition can include a newly initialized sovereign workspace under
`dev-pod/workspaces/`. The directory name is a display label and location only.
The exact `workspace_id` comes from that workspace's `workspace.seif.json`
marker; discovery never creates an ID from the directory name.

## Initialize a separate workspace

From the project root, initialize the workspace at its intended composition
location:

```bash
mkdir -p dev-pod/workspaces
seif init dev-pod/workspaces/<label>
```

`seif init` creates a new `workspace.seif.json` and that workspace's own
`.seif/` Store. Do not copy the parent project's `.seif/` into it. The child
and parent stores remain separate, and this local composition relation does
not grant access to either Store or to an Engine workspace. Engine binding,
membership grants, and credential setup are separate operations.

## Verify the relation

Read the generated identity marker and inspect each workspace independently:

```bash
cat dev-pod/workspaces/<label>/workspace.seif.json
seif doctor --workspace dev-pod/workspaces/<label> --json
```

In Python, open the project and inspect `Project.composition().declared_workspaces`.
The relation should report the exact marker ID, `declared_in` as
`dev-pod/workspaces/`, and `binding_status="materialized"` only when the
workspace's own `.seif/` Store exists. The project root and child retain their
own workspace IDs and Store paths.

If the marker is missing or malformed, identity remains unresolved (`None`)
and status is `unavailable` or `unknown`. A symlink does not import an external
workspace's identity or Store. Duplicate workspace IDs are ambiguous and are
reported with `is_sovereign=False` and `binding_status="unknown"`. Do not
repair these states by inventing an ID from the path.

Moving a workspace outside `dev-pod/workspaces/` removes this project's
location relation on the next scan. It does not delete or rewrite the moved
workspace's marker or `.seif/` Store. Review the move separately before
changing either workspace's lifecycle.

This procedure documents a local composition relation only. It does not
replace the consumer-node consumer acceptance or prove Engine authorization.
