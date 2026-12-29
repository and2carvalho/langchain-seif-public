from __future__ import annotations

import subprocess

from langchain_seif.adaptadores import seif_ctx


def test_task_guidance_uses_compass_for_recognized_context_project(tmp_path, monkeypatch):
    (tmp_path / "seif.yaml").write_text("schema: seif.context.v1\n")
    calls = []
    monkeypatch.setattr(seif_ctx, "rodar_ctx", lambda verb, args, cwd=None: calls.append((verb, args, cwd)) or {"facts": []})
    result = seif_ctx.orientar_tarefa("next step", workspace=tmp_path)
    assert result == {"compass_available": True, "source": "seif ctx compass", "result": {"facts": []}}
    assert calls == [(("compass",), ["next step"], tmp_path.resolve())]


def test_common_workspace_uses_governance_search_and_reports_compass_unavailable(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(seif_ctx, "_binario", lambda: "seif")

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout='{"matches":[]}', stderr="")

    monkeypatch.setattr(seif_ctx.subprocess, "run", run)
    result = seif_ctx.orientar_tarefa("framework assets", workspace=tmp_path)
    assert result["compass_available"] is False
    assert result["selection"]["state"] == "unknown"
    assert calls == [["seif", "gov", "search", "framework assets", "--workspace", str(tmp_path), "--json"]]


def test_common_workspace_selects_only_with_explicit_governance_context(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(seif_ctx, "_binario", lambda: "seif")

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout='{"selected":true}', stderr="")

    monkeypatch.setattr(seif_ctx.subprocess, "run", run)
    result = seif_ctx.orientar_tarefa(
        "review this task", workspace=tmp_path, policy="policy.json", profile="reviewer", verb="review",
    )
    assert result["selection"] == {"selected": True}
    assert calls[1] == ["seif", "ctx", "select", "review this task", "--policy", "policy.json",
                        "--profile", "reviewer", "--verb", "review", "--json"]
