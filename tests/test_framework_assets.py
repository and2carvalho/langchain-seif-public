from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime

import pytest

from langchain_seif.framework_assets import (
    CandidatoInvalido,
    default_eligibility,
    exportar_layer2_candidato,
    freshness,
    gravar_candidato,
    importar_template_candidato,
    ler_candidato,
    proposal,
    selecionar_modelo_governanca,
    suggestion,
    ui_fact,
)


def test_layer2_candidate_pins_prompts_and_refuses_unlabelled_skills():
    prompt = "Use somente a ferramenta autorizada."
    digest = "sha256:" + hashlib.sha256(prompt.encode()).hexdigest()
    candidate = exportar_layer2_candidato(
        team={"id": "product", "description": "Product"},
        roles=[{"id": "editor", "prompt_id": "editor-system", "skills": ["approved"]}],
        prompts={"editor-system": prompt},
        skills={"approved": {"production_label": "production", "version_digest": digest}},
        source_revision="rev-a",
    )
    assert candidate["schema"] == "seif.layer2.declaration.v0"
    assert candidate["status"] == "candidate"
    assert candidate["roles"][0]["prompt"]["digest"] == digest
    assert candidate["roles"][0]["prompt"]["version"] == digest
    assert candidate["prompts"][0]["content"] == prompt
    assert candidate["roles"][0]["skills"][0]["production_label"] == "production"

    with pytest.raises(CandidatoInvalido, match="label production"):
        exportar_layer2_candidato(
            team={"id": "product"}, roles=[{"id": "editor", "prompt_id": "p", "skills": ["draft"]}],
            prompts={"p": "Prompt"}, skills={"draft": {"production_label": "candidate"}},
            source_revision="rev-a",
        )


def test_candidate_writer_reader_round_trip_verifies_digest(tmp_path):
    candidate = exportar_layer2_candidato(
        team={"id": "foundation"}, roles=[{"id": "executor", "prompt_id": "p"}],
        prompts={"p": "Do work carefully."}, skills={}, source_revision="rev-b",
    )
    path = tmp_path / "candidate.json"
    gravar_candidato(path, candidate)
    assert ler_candidato(path) == candidate
    path.write_text(path.read_text().replace("Do work carefully.", "Do anything."))
    with pytest.raises(CandidatoInvalido, match="digest"):
        ler_candidato(path)


def test_layer2_candidate_enforces_prompt_bytes_unique_roles_and_protocol_schema(tmp_path):
    with pytest.raises(CandidatoInvalido, match="262144"):
        exportar_layer2_candidato(
            team={"id": "product"},
            roles=[{"id": "editor", "prompt_id": "p"}],
            prompts={"p": "a" * 262_145},
            skills={},
            source_revision="rev-c",
        )

    with pytest.raises(CandidatoInvalido, match="duplicado"):
        exportar_layer2_candidato(
            team={"id": "product"},
            roles=[{"id": "editor", "prompt_id": "p"}, {"id": "editor", "prompt_id": "p"}],
            prompts={"p": "Prompt ok."},
            skills={},
            source_revision="rev-c",
        )

    import json
    from pathlib import Path

    schema_candidates = (
        Path("/workspace/seif-protocol/spec/core/schemas/seif.layer2.declaration.v0.schema.json"),
        Path("/workspace/.codex-work/c17-contracts-acceptance/protocol-43/spec/core/schemas/seif.layer2.declaration.v0.schema.json"),
    )
    schema_path = next((p for p in schema_candidates if p.exists()), None)
    if schema_path is not None:
        jsonschema = pytest.importorskip("jsonschema")
        prompt = "Use only governed read tools."
        pin = "sha256:" + hashlib.sha256(prompt.encode()).hexdigest()
        candidate = exportar_layer2_candidato(
            team={"id": "product", "description": "Product"},
            roles=[{"id": "editor", "description": "Editor", "prompt_id": "editor-system", "skills": ["approved"]}],
            prompts={"editor-system": prompt},
            skills={"approved": {"production_label": "production", "version_digest": pin}},
            source_revision="rev-c",
        )
        out_path = tmp_path / "layer2.json"
        gravar_candidato(out_path, candidate)
        loaded = ler_candidato(out_path)
        jsonschema.Draft202012Validator(json.loads(schema_path.read_text())).validate(loaded)


def test_external_template_import_is_data_with_provenance_and_never_executes(tmp_path):
    (tmp_path / "template.yaml").write_text("name: example\n")
    (tmp_path / "install.sh").write_text("touch SHOULD_NOT_EXIST\n")
    candidate = importar_template_candidato(tmp_path, source="https://example.test/template", license="MIT")
    assert candidate["state"] == "candidate"
    assert candidate["source"] == "https://example.test/template"
    assert candidate["license"] == "MIT"
    assert candidate["execution"] == "never-on-import"
    script = next(item for item in candidate["files"] if item["path"] == "install.sh")
    assert base64.b64decode(script["content_base64"]) == b"touch SHOULD_NOT_EXIST\n"
    assert not (tmp_path / "SHOULD_NOT_EXIST").exists()


def test_external_template_import_rejects_secret_marker(tmp_path):
    (tmp_path / "config.txt").write_text("api_key=not-a-real-secret")
    with pytest.raises(CandidatoInvalido, match="segredo"):
        importar_template_candidato(tmp_path, source="catalogue", license="MIT")


def test_external_template_import_rejects_symlinks(tmp_path):
    outside = tmp_path / "target.yaml"
    outside.write_text("name: external\n")
    (tmp_path / "link.yaml").symlink_to(outside)
    with pytest.raises(CandidatoInvalido, match="symlinks"):
        importar_template_candidato(tmp_path, source="catalogue", license="MIT")


def test_governance_model_is_only_selected_as_compatible_proposal():
    result = selecionar_modelo_governanca(
        {"id": "light", "capabilities": ["review", "labels"]},
        required_capabilities={"review"},
    )
    assert result == {"id": "light", "compatible": True, "missing": [], "selection": "proposal"}
    with pytest.raises(CandidatoInvalido, match="incompatível"):
        selecionar_modelo_governanca({"id": "light", "capabilities": []}, required_capabilities={"review"})


def test_defaults_require_ratification_label_release_and_package():
    complete = {
        "decision_id": "decision-1", "decision_digest": "sha256:" + "1" * 64,
        "version_digest": "sha256:" + "2" * 64, "release_digest": "sha256:" + "3" * 64,
        "package_digest": "sha256:" + "4" * 64, "decision_status": "RATIFIED",
        "production_label": "production",
    }
    assert default_eligibility(complete)["eligible"] is True
    assert default_eligibility({**complete, "decision_status": "PENDING"})["eligible"] is False
    assert default_eligibility({key: value for key, value in complete.items() if key != "package_digest"})["eligible"] is False


def test_freshness_suggestions_proposals_and_ui_unknowns_are_explicit():
    now = datetime(2026, 12, 14, tzinfo=UTC)
    assert freshness("2026-12-13T00:00:00Z", max_age_seconds=3600, now=now) == "stale"
    assert freshness(None, max_age_seconds=3600, now=now) == "unknown"
    assert freshness("bad", max_age_seconds=3600, now=now) == "unknown"
    deterministic = suggestion("deterministic", text="Revisar dependência vencida", reasons=["age_limit"])
    llm = suggestion("llm", text="Rever o plano", reasons=["model_output"])
    assert deterministic["kind"] != llm["kind"]
    pending = proposal(deterministic, backend_revision="r42")
    assert pending["state"] == "review-required" and pending["applied"] is False
    assert ui_fact(None, present=False) == {"state": "unknown", "value": None}
    assert ui_fact("active", present=True) == {"state": "known", "value": "active"}
