"""Executable documentation and F10-049 verification tests for L18 SDK docs."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

from langchain_seif.framework_assets import (
    CandidatoInvalido,
    exportar_layer2_candidato,
    ler_candidato,
)
from langchain_seif.seif_editor import (
    COMPOSITION_SCHEMA_V1,
    LEGACY_COMPOSITION_SCHEMA_V1,
    Composition,
    MissingCliVerbError,
    Role,
    SeifEditorError,
    Team,
    validate_composition_v1,
)
from langchain_seif.seif_editor._cli import _FORBIDDEN_ENV_EXTRA

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = REPO_ROOT / "docs"
QUICKSTART_DOC = DOCS_DIR / "16-sdk-quickstart.md"
API_REF_DOC = DOCS_DIR / "17-sdk-api-reference.md"
PKG_EXAMPLES_DOC = DOCS_DIR / "18-sdk-package-examples.md"
DEPRECATION_DOC = DOCS_DIR / "19-deprecation-policy.md"
README_DOC = DOCS_DIR / "README.md"


def _extract_fenced_blocks(markdown: str, lang: str) -> list[str]:
    pattern = re.compile(rf"```{re.escape(lang)}\n(.*?)```", re.DOTALL)
    return pattern.findall(markdown)


def _protocol_schema_path(name: str) -> Path | None:
    env_dir = os.environ.get("SEIF_PROTOCOL_DIR")
    candidates = [
        *([Path(env_dir) / "spec/core/schemas" / name] if env_dir else []),
        REPO_ROOT.parent / "seif-protocol/spec/core/schemas" / name,
        Path("/workspace/.codex-work/c19-pe-contracts/seif-protocol/spec/core/schemas") / name,
        Path("/workspace/seif-protocol/spec/core/schemas") / name,
    ]
    return next((p for p in candidates if p.exists()), None)


def test_l18_docs_present_and_indexed_in_readme():
    readme = README_DOC.read_text(encoding="utf-8")
    for doc in (QUICKSTART_DOC, API_REF_DOC, PKG_EXAMPLES_DOC, DEPRECATION_DOC):
        assert doc.is_file(), f"missing doc: {doc}"
        assert doc.name in readme, f"{doc.name} not linked in docs/README.md"


def test_quickstart_python_block_executes_in_isolated_temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seif_home = fake_home / ".seif"
    seif_home.mkdir()
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("SEIF_HOME", str(seif_home))
    for key in (*_FORBIDDEN_ENV_EXTRA, "SEIF_ENGINE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(work_dir)

    blocks = _extract_fenced_blocks(QUICKSTART_DOC.read_text(encoding="utf-8"), "python")
    assert blocks, "expected executable python block in quickstart doc"
    namespace: dict[str, object] = {"__name__": "__quickstart__", "OUT_DIR": work_dir}
    exec(compile(blocks[0], str(QUICKSTART_DOC), "exec"), namespace)  # noqa: S102

    candidate_path = work_dir / "layer2-candidate.json"
    assert candidate_path.is_file()
    loaded = ler_candidato(candidate_path)
    assert loaded["schema"] == "seif.layer2.declaration.v0"
    assert loaded["status"] == "candidate"


def test_package_examples_validate_against_composition_v1_contract():
    blocks = _extract_fenced_blocks(PKG_EXAMPLES_DOC.read_text(encoding="utf-8"), "json")
    assert len(blocks) >= 2, "expected seif.package.v1 and seif.composition.v1 JSON examples"
    docs = [json.loads(block) for block in blocks]
    pkg_doc = next(d for d in docs if d.get("schema") == "seif.package.v1")
    comp_doc = next(d for d in docs if d.get("schema") == COMPOSITION_SCHEMA_V1)

    validate_composition_v1(comp_doc, package_docs=[pkg_doc])
    comp = Composition.from_protocol_dict(comp_doc)
    assert comp.to_protocol_dict() == comp_doc

    pkg_schema = _protocol_schema_path("seif.package.v1.schema.json")
    comp_schema = _protocol_schema_path("seif.composition.v1.schema.json")
    if pkg_schema is not None and comp_schema is not None:
        jsonschema = pytest.importorskip("jsonschema")
        jsonschema.Draft202012Validator(json.loads(pkg_schema.read_text(encoding="utf-8"))).validate(pkg_doc)
        jsonschema.Draft202012Validator(json.loads(comp_schema.read_text(encoding="utf-8"))).validate(comp_doc)


def test_f10_049_layer2_export_pins_prompt_and_refuses_non_production_and_confidential(tmp_path: Path):
    prompt = "Operate strictly within governed capabilities."
    prompt_digest = "sha256:" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    approved_skill = {"production_label": "production", "version_digest": prompt_digest}

    # Direct exporter and Team.to_layer2_candidate produce identical documents
    direct = exportar_layer2_candidato(
        team={"id": "product-core", "description": "Core team"},
        roles=[{"id": "implementer", "description": "Implements slices", "prompt_id": "impl-prompt", "skills": ["safe-skill"]}],
        prompts={"impl-prompt": prompt},
        skills={"safe-skill": approved_skill},
        source_revision="rev-f10-049",
    )
    via_team = Team(
        id="product-core",
        description="Core team",
        roles=(Role(id="implementer", description="Implements slices", prompt_id="impl-prompt", skills=("safe-skill",)),),
    ).to_layer2_candidate(
        prompts={"impl-prompt": prompt},
        skills={"safe-skill": approved_skill},
        source_revision="rev-f10-049",
    )
    assert via_team == direct
    assert direct["roles"][0]["prompt"] == {
        "id": "impl-prompt",
        "version": prompt_digest,
        "digest": prompt_digest,
    }

    schema_path = _protocol_schema_path("seif.layer2.declaration.v0.schema.json")
    if schema_path is not None:
        jsonschema = pytest.importorskip("jsonschema")
        jsonschema.Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(via_team)

    # Rejects non-production skill, missing version_digest on production skill, CONFIDENTIAL prompt, and .seif write
    with pytest.raises(CandidatoInvalido, match="label production"):
        Team(
            id="product-core",
            roles=(Role(id="implementer", prompt_id="impl-prompt", skills=("draft-skill",)),),
        ).to_layer2_candidate(
            prompts={"impl-prompt": prompt},
            skills={"draft-skill": {"production_label": "candidate", "version_digest": prompt_digest}},
            source_revision="rev-f10-049",
        )

    with pytest.raises(CandidatoInvalido, match="version_digest"):
        Team(
            id="product-core",
            roles=(Role(id="implementer", prompt_id="impl-prompt", skills=("unpinned-skill",)),),
        ).to_layer2_candidate(
            prompts={"impl-prompt": prompt},
            skills={"unpinned-skill": {"production_label": "production"}},
            source_revision="rev-f10-049",
        )

    with pytest.raises(CandidatoInvalido, match="confidencial"):
        exportar_layer2_candidato(
            team={"id": "product-core"},
            roles=[{"id": "implementer", "prompt_id": "impl-prompt", "skills": []}],
            prompts={"impl-prompt": prompt},
            prompt_classifications={"impl-prompt": "CONFIDENTIAL"},
            skills={},
            source_revision="rev-f10-049",
        )

    team = Team(
        id="product-core",
        roles=(Role(id="implementer", prompt_id="impl-prompt", skills=("safe-skill",)),),
    )
    seif_dir = tmp_path / ".seif"
    seif_dir.mkdir()
    with pytest.raises(SeifEditorError, match=r"\.seif"):
        team.write_layer2_candidate(
            seif_dir / "layer2.json",
            prompts={"impl-prompt": prompt},
            skills={"safe-skill": approved_skill},
            source_revision="rev-f10-049",
        )
    with pytest.raises(MissingCliVerbError):
        team.roles[0].apply()
    with pytest.raises(MissingCliVerbError):
        team.apply()


def test_deprecation_policy_documents_legacy_composition_schema():
    text = DEPRECATION_DOC.read_text(encoding="utf-8")
    assert LEGACY_COMPOSITION_SCHEMA_V1 in text
    assert COMPOSITION_SCHEMA_V1 in text
    assert "DeprecationWarning" in text
    assert "Surface.boot.save" in text
