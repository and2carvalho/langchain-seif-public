# 18. Exemplos de pacote (`seif.package.v1`) e composição (`seif.composition.v1`)

Os dois documentos JSON abaixo têm campos `digest` de topo calculados por RFC 8785 JCS SHA-256 (digests aninhados de fixture como `origin.source.digest`, `project_ref.digest` e `composition_lock.digest` são placeholders hexadecimais sintéticos) e são validados por `tests/test_sdk_docs_l18.py` contra `validate_composition_v1(comp_doc, package_docs=[pkg_doc])`, `Composition.from_protocol_dict(comp_doc).to_protocol_dict()` e os JSON Schemas oficiais do `seif-protocol` quando disponíveis.

## Manifesto `seif.package.v1`

```json
{
  "schema": "seif.package.v1",
  "id": "demo.quickstart-widget",
  "version": "1.0.0",
  "scope": {
    "kind": "project",
    "id": "demo"
  },
  "origin": {
    "source": {
      "schema": "seif.object-ref.v1",
      "kind": "package-source",
      "id": "demo-catalog",
      "scope": {
        "kind": "project",
        "id": "demo"
      },
      "version": "1.0.0",
      "digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "license": "MIT"
  },
  "dependencies": [],
  "requirements": [],
  "capabilities_requested": [
    {
      "schema": "seif.object-ref.v1",
      "kind": "capability",
      "id": "workspace.read",
      "scope": {
        "kind": "project",
        "id": "demo"
      }
    }
  ],
  "content": [
    {
      "ref": {
        "schema": "seif.object-ref.v1",
        "kind": "package-content",
        "id": "demo.quickstart-widget.bundle",
        "scope": {
          "kind": "project",
          "id": "demo"
        }
      },
      "media_type": "application/json",
      "digest": "sha256:93ce046ff1f893b09cf9ec187e25f58cb895ffa6925d9e022f5392b7710d00f8",
      "size_bytes": 16
    }
  ],
  "composition_points": [
    {
      "id": "main-view",
      "kind": "visual-source",
      "ref": {
        "schema": "seif.object-ref.v1",
        "kind": "composition-point",
        "id": "view.source",
        "scope": {
          "kind": "project",
          "id": "demo"
        }
      },
      "cardinality": "one"
    }
  ],
  "digest": "sha256:9e09cb00bc9cdf5cf5af1fc16ab068a73e77dd687a53ca88d4d945b02aa2360a"
}
```

## Documento `seif.composition.v1`

```json
{
  "schema": "seif.composition.v1",
  "id": "demo.quickstart-release",
  "scope": {
    "kind": "project",
    "id": "demo"
  },
  "version": "1.0.0",
  "target_ref": {
    "schema": "seif.object-ref.v1",
    "kind": "workspace",
    "id": "demo.ws",
    "scope": {
      "kind": "project",
      "id": "demo"
    }
  },
  "project_ref": {
    "schema": "seif.object-ref.v1",
    "kind": "project",
    "id": "demo.project",
    "scope": {
      "kind": "project",
      "id": "demo"
    },
    "version": "1.0.0",
    "digest": "sha256:1111111111111111111111111111111111111111111111111111111111111111"
  },
  "composition_lock": {
    "schema": "seif.runtime.source-composition-lock.v1",
    "digest": "sha256:3333333333333333333333333333333333333333333333333333333333333333"
  },
  "build_profile_ref": null,
  "members": [
    {
      "package_ref": {
        "schema": "seif.object-ref.v1",
        "kind": "package",
        "id": "demo.quickstart-widget",
        "scope": {
          "kind": "project",
          "id": "demo"
        },
        "version": "1.0.0",
        "digest": "sha256:9e09cb00bc9cdf5cf5af1fc16ab068a73e77dd687a53ca88d4d945b02aa2360a"
      },
      "composition_point_id": "main-view",
      "target_ref": {
        "schema": "seif.object-ref.v1",
        "kind": "view-source",
        "id": "main",
        "scope": {
          "kind": "project",
          "id": "demo"
        }
      }
    }
  ],
  "digest": "sha256:78999af0b1162f88c2420ec5d7701c1ac8f5b658b6ed547843115bccf7a97718"
}
```
