"""CLI tests for `langchain-seif template import` (F10-050)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from typer.testing import CliRunner

from langchain_seif.cli import app

runner = CliRunner()


def test_template_import_stdout_is_inert_candidate(tmp_path: Path) -> None:
    src = tmp_path / "tpl"
    src.mkdir()
    (src / "template.yaml").write_text("name: demo\n", encoding="utf-8")
    (src / "setup.sh").write_text("touch SHOULD_NOT_RUN\n", encoding="utf-8")

    result = runner.invoke(
        app,
        ["template", "import", str(src), "--source", "https://example.test/tpl", "--license", "MIT"],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["schema"] == "seif.template-import.candidate.v0"
    assert data["state"] == "candidate"
    assert data["source"] == "https://example.test/tpl"
    assert data["license"] == "MIT"
    assert data["execution"] == "never-on-import"
    assert data["activation"] == "requires-governed-review-and-label"
    script = next(item for item in data["files"] if item["path"] == "setup.sh")
    assert base64.b64decode(script["content_base64"]) == b"touch SHOULD_NOT_RUN\n"
    assert not (src / "SHOULD_NOT_RUN").exists()


def test_template_import_out_writes_exclusively_and_refuses_overwrite(tmp_path: Path) -> None:
    src = tmp_path / "tpl"
    src.mkdir()
    (src / "prompt.txt").write_text("Be concise.\n", encoding="utf-8")
    out = tmp_path / "out" / "candidate.json"

    first = runner.invoke(
        app,
        ["template", "import", str(src), "--source", "catalog:demo", "--license", "Apache-2.0", "--out", str(out)],
    )
    assert first.exit_code == 0, first.output
    summary = json.loads(first.stdout)
    assert summary["files"] == 1
    assert summary["state"] == "candidate"
    assert out.is_file()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["digest"] == summary["digest"]

    original = out.read_bytes()
    second = runner.invoke(
        app,
        ["template", "import", str(src), "--source", "catalog:demo", "--license", "Apache-2.0", "--out", str(out)],
    )
    assert second.exit_code == 1
    assert out.read_bytes() == original


def test_template_import_rejects_secret_and_symlink(tmp_path: Path) -> None:
    secret_dir = tmp_path / "secret-tpl"
    secret_dir.mkdir()
    (secret_dir / "cfg.txt").write_text("api_key=placeholder\n", encoding="utf-8")
    res_secret = runner.invoke(
        app,
        ["template", "import", str(secret_dir), "--source", "catalog:bad", "--license", "MIT"],
    )
    assert res_secret.exit_code != 0

    link_dir = tmp_path / "link-tpl"
    link_dir.mkdir()
    target = tmp_path / "outside.txt"
    target.write_text("outside\n", encoding="utf-8")
    (link_dir / "escape.txt").symlink_to(target)
    res_link = runner.invoke(
        app,
        ["template", "import", str(link_dir), "--source", "catalog:bad", "--license", "MIT"],
    )
    assert res_link.exit_code != 0

    clean_dir = tmp_path / "clean-tpl"
    clean_dir.mkdir()
    (clean_dir / "ok.txt").write_text("hello\n", encoding="utf-8")
    out_link = tmp_path / "out-link.json"
    out_link.symlink_to(target)
    res_out_link = runner.invoke(
        app,
        ["template", "import", str(clean_dir), "--source", "catalog:ok", "--license", "MIT", "--out", str(out_link)],
    )
    assert res_out_link.exit_code == 1
    assert target.read_text(encoding="utf-8") == "outside\n"
