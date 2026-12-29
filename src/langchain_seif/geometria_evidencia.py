"""Read and write schema-checked geometry preregistrations and observations.

These records describe measurements only. They are not consumed by authorization,
policy, grant, eligibility, or access decisions.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

_SCHEMA_PATH = (
    Path(__file__).parent
    / "contratos"
    / "spatial_profile"
    / "v1"
    / "geometry-evidence-v1.schema.json"
)


class GeometryEvidenceError(ValueError):
    """Raised when a geometry record is invalid or cannot be read."""


def _validator() -> Draft202012Validator:
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_geometry_record(record: dict[str, Any]) -> None:
    """Validate a preregistration or observation without assigning authority."""
    errors = sorted(_validator().iter_errors(record), key=lambda error: list(error.path))
    if errors:
        raise GeometryEvidenceError("; ".join(error.message for error in errors))


def write_geometry_record(path: str | Path, record: dict[str, Any]) -> None:
    """Validate then write a UTF-8 JSON record using the production writer."""
    validate_geometry_record(record)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def read_geometry_record(path: str | Path) -> dict[str, Any]:
    """Read and validate a geometry record written by this module."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GeometryEvidenceError("geometry record unreadable") from exc
    if not isinstance(record, dict):
        raise GeometryEvidenceError("geometry record must be an object")
    validate_geometry_record(record)
    return record
