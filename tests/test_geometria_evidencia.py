from __future__ import annotations

import pytest

from langchain_seif.geometria_evidencia import (
    GeometryEvidenceError,
    read_geometry_record,
    validate_geometry_record,
    write_geometry_record,
)


def _observation() -> dict:
    return {
        "schema": "seif.geometry-evidence.v1",
        "kind": "observation",
        "epistemic_class": "experimental_observation",
        "claim": "fixture-only paired observation",
        "preregistration_digest": "sha256:" + "c" * 64,
        "metric": "fidelity",
        "variant": "candidate",
        "result": {
            "kind": "estimated",
            "value": 0.5,
            "unit": "score",
            "method": {"name": "synthetic-method", "version": "1"},
            "normalization": "none",
            "input_transformation": "identity",
            "sampling": {
                "sample_count": 100,
                "seed": 7,
                "standard_error": 0.01,
                "work_limit": "100 draws",
            },
        },
        "inputs": [{"name": "synthetic-fixture", "digest": "sha256:" + "a" * 64, "fixture": True}],
    }


def _preregistration() -> dict:
    return {
        "schema": "seif.geometry-evidence.v1",
        "kind": "preregistration",
        "workload": "synthetic fixture only; no product default decision",
        "comparison": {
            "paired": True,
            "baseline": "baseline-v1",
            "candidate": "candidate-v1",
            "same_inputs": True,
        },
        "metrics": {
            "fidelity": [{"name": "coverage", "unit": "fraction", "direction": "higher_is_better"}],
            "quality": [{"name": "relevance", "unit": "fraction", "direction": "higher_is_better"}],
            "cost": [{"name": "cpu_time", "unit": "ms", "direction": "lower_is_better"}],
        },
        "snapshots": [{"name": "fixture", "digest": "sha256:" + "b" * 64, "fixture": True}],
        "default_policy": "no_default_without_observed_acceptance",
    }


@pytest.mark.parametrize("record", [_observation(), _preregistration()])
def test_geometry_record_round_trip_uses_production_writer_and_reader(tmp_path, record):
    target = tmp_path / "geometry.json"
    write_geometry_record(target, record)
    assert read_geometry_record(target) == record


def test_estimate_requires_sampling_metadata():
    record = _observation()
    del record["result"]["sampling"]
    with pytest.raises(GeometryEvidenceError):
        validate_geometry_record(record)


def test_geometry_record_cannot_carry_authority_fields():
    record = _observation()
    record["grant"] = {"allow": True}
    with pytest.raises(GeometryEvidenceError):
        validate_geometry_record(record)


def test_preregistration_requires_paired_same_input_comparison():
    record = _preregistration()
    record["comparison"]["same_inputs"] = False
    with pytest.raises(GeometryEvidenceError):
        validate_geometry_record(record)


def test_unknown_epistemic_class_is_rejected():
    record = _observation()
    record["epistemic_class"] = "product_fact"
    with pytest.raises(GeometryEvidenceError):
        validate_geometry_record(record)
