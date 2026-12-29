"""Exporta o JSON Schema language-neutral do ReleaseManifest."""

import json
from pathlib import Path

from langchain_seif.release import ReleaseManifest

OUT = Path("docs/ReleaseManifest.schema.json")


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(ReleaseManifest.model_json_schema(mode="validation"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
