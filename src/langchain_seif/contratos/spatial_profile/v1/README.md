# Candidate spatial-profile schemas

The [candidate registry](registry.json) lists the Draft 2020-12 schemas for the three formats in `seif-protocol/spec/core/spatial-profile.md`:

- `seif.spatial-profile.v1` (`spatial-profile-v1.schema.json`) describes an anchor, subtree scope, explicit grants, inventory, trust basis and unknowns.
- `seif.context-entry.v1` (`context-entry-v1.schema.json`) describes the governed entry envelope, its classification ceiling, K2 explanation chain, delivery digest and exclusions.
- `seif.session-lineage.v1` (`session-lineage-v1.schema.json`) describes parentage, child-anchor containment, handback and inferred sibling context-family measures.

`common.schema.json` contains closed definitions shared by the three roots. Schemas use `$id`-based references and are intended to be loaded as a registry, not fetched from the network.

The schemas enforce closed objects, the three anchor forms, subtree-only scopes, explicit grant fields, classification vocabulary, safe digest and timestamp shapes, `running` vocabulary, K2 stage fields and the `INFERRED` sunflower marker. `Id` uses the portable RE2 pattern `^[^/~\\][^\\]*$`: it rejects a leading slash or tilde and every backslash. Drive-letter forms and `..` path segments remain semantic S16 rules in the specification, because they are not expressible by this cross-runtime pattern. Cross-object rules remain semantic contract rules and are tested independently in corpus 062: anchor inclusion, no self-grants, classification filtering, `UNKNOWN` running state without observation, K2 monotonicity, child containment, exact sunflower calculation and the final no-path/no-secret scan.

These are candidate schemas. They do not authenticate a subject, create a filesystem permission, infer execution from declarations, or turn distance, coordinate, affinity, hull or sunflower measurements into authority.
