"""Testes unitários, com ``seif`` falso no PATH e de integração opcional para ``seif_editor``."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import ClassVar

import pytest

from langchain_seif.config import get_settings
from langchain_seif.seif_editor import (
    Asset,
    AssetPromotionRequest,
    AssetPromotionResult,
    Boot,
    BootPreset,
    BootValidationError,
    DesignMemo,
    MemoRatification,
    MissingCliVerbError,
    Project,
    RatificationCycle,
    SeifCommandError,
    Studio,
    View,
    Workstation,
    promote_asset,
)

_FAKE_SEIF_SCRIPT = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
log_path = os.environ.get("FAKE_SEIF_LOG")
state = {}
if log_path:
    with Path(log_path).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args}) + "\\n")
    state_file = Path(log_path).with_suffix(".state.json")
    if state_file.is_file():
        state = json.loads(state_file.read_text(encoding="utf-8"))

def opt(flag, default=None):
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            return args[idx + 1]
    return default

def positional(flags_with_value):
    out = []
    skip = False
    for tok in args:
        if skip:
            skip = False
        elif tok in flags_with_value:
            skip = True
        elif not tok.startswith("-"):
            out.append(tok)
    return out

if args[:2] == ["workspace", "describe"]:
    pos = positional({"--workspace"})
    target = pos[2] if len(pos) > 2 else os.getcwd()
    root = str(Path(target).resolve()) if not str(target).startswith("ws_") else str(Path(os.environ.get("FAKE_WS_ROOT", os.getcwd())).resolve())
    print(json.dumps({
        "name": Path(root).name,
        "workspace_id": target if str(target).startswith("ws_") else "ws_fake1234567890",
        "root": root,
        "store": str(Path(root) / ".seif"),
        "current": False,
        "binding": "local-registry",
        "currentness": "KNOWN",
    }))
    raise SystemExit(0)

if args[:2] == ["boot", "plan"]:
    ws = opt("--workspace", "ws_fake1234567890")
    print(json.dumps({
        "schema": "seif.boot-plan.v1",
        "workspace": ws,
        "adapter": {"id": "opencode", "model_env": "OPENCODE_MODEL"},
        "context": {"source": "seif.agent-context.v1", "bootstrap_profile": "standard", "role": "executor"},
        "room": {"enabled": True, "scope": "workspace-only"},
        "views": [
            {"surface": "workstation", "view_id": "mundo", "skill": "seif-workstation-explore", "context_profile": "minimal"},
        ],
        "files": ["opencode.json", "AGENTS.md"],
        "required_env": ["OPENCODE_MODEL"],
        "missing_env": [],
    }))
    raise SystemExit(0)

if args[:2] == ["boot", "validate"]:
    if state.get("boot_validate_fail"):
        sys.stderr.write(json.dumps({
            "diagnostics": ["views[0].prompt: caminho inválido ou arquivo ausente"]
        }))
        raise SystemExit(2)
    if state.get("boot_validate_exit0_diagnostics"):
        print(json.dumps({"ok": True, "diagnostics": ["views[0].skill: skill não encontrada"]}))
        raise SystemExit(0)
    print(json.dumps({"ok": True}))
    raise SystemExit(0)

if args[:2] == ["boot", "apply"]:
    out_dir = opt("--out-dir", "/tmp/fake-boot-out")
    print(str(Path(out_dir) / "opencode.json"))
    raise SystemExit(0)

if args[:2] == ["gov", "absorb"]:
    src = Path(args[2])
    item = opt("--item") or src.name
    print(json.dumps({
        "action": "import",
        "item": item,
        "item_path": f".seif/assets/items/{item}.seif",
        "version_digest": "sha256:" + ("a" * 64),
        "capture_digest": "sha256:" + ("b" * 64),
        "workspace_id": "ws_fake1234567890",
    }))
    raise SystemExit(0)

if args[:3] == ["gov", "decision", "create"]:
    ws = opt("--workspace", os.getcwd())
    slug = "from-memo" if "--from-memo" in args else (positional({"--title", "--rationale", "--proposed-by", "--classification", "--alternatives-none", "--alternative", "--evidence-ref", "--workspace", "--from-memo"})[3] if len(positional({"--title", "--rationale", "--proposed-by", "--classification", "--alternatives-none", "--alternative", "--evidence-ref", "--workspace", "--from-memo"})) > 3 else "dec")
    dec_id = f"decision-2026-12-07-{slug}"
    title = opt("--title") or f"Decision for {slug}"
    print(json.dumps({
        "module_id": dec_id,
        "title": title,
        "status": "DRAFT",
        "path": str(Path(ws) / ".seif" / "modules" / "decisions" / f"{dec_id}.seif"),
    }))
    raise SystemExit(0)

if args[:2] == ["gov", "amend"]:
    print(json.dumps({
        "id": opt("--id", "amend-001-grant"),
        "file": args[2],
        "appended_by": "agy-fake",
    }))
    raise SystemExit(0)

if args[:3] == ["gov", "decision", "status"]:
    dec_id = args[3]
    status = state.get("decision_status", "DRAFT")
    print(json.dumps({
        "decision_id": dec_id,
        "status": status,
        "approval_assurance": state.get("approval_assurance", ""),
        "ready_to_apply": status == "RATIFIED",
        "grants": state.get("grants", []),
    }))
    raise SystemExit(0)

if args[:2] == ["config", "admit-asset"]:
    promoted = "--promote" in args
    print(json.dumps({
        "kind": opt("--kind", "context-policy"),
        "id": opt("--id", "demo/base"),
        "version": opt("--version", "1.0.0"),
        "digest": "sha256:" + ("e" * 64),
        "promoted": promoted,
        "promotion": {"decision_id": opt("--decision"), "environment": opt("--environment", "live")} if promoted else None,
    }))
    raise SystemExit(0)

if args[:3] == ["gov", "decision", "apply"]:
    dec_id = args[3]
    status = state.get("decision_status", "DRAFT")
    if status != "RATIFIED":
        sys.stderr.write(f'decision_unverified: decision {dec_id}: status is "{status}", not RATIFIED\\n')
        raise SystemExit(1)
    print(json.dumps({"ok": True, "status": "RATIFIED", "decision_id": dec_id, "dry_run": "--dry-run" in args}))
    raise SystemExit(0)

if args[:3] == ["gov", "memo", "new"]:
    ws = opt("--workspace", os.getcwd())
    slug = args[3]
    memo_name = f"DESIGN-MEMO-2026-12-07-{slug}.md"
    print(json.dumps({
        "memo": memo_name,
        "file": str(Path(ws) / ".seif" / "memos" / memo_name),
        "constrained_by": opt("--constrained-by", "").split(","),
        "graph_node_index": 1,
    }))
    raise SystemExit(0)

if args[:3] == ["gov", "memo", "classify"]:
    print(json.dumps({
        "memo_name": args[3],
        "load_bearing": False,
        "decision_required": False,
    }))
    raise SystemExit(1)

if args[:1] == ["push"]:
    print(json.dumps({"ok": True, "head": "sha256:" + ("c" * 64)}))
    raise SystemExit(0)

print(json.dumps({"ok": True, "args": args}))
"""


@pytest.fixture
def fake_seif_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list]:
    """Coloca um binário falso ``seif`` no PATH e retorna ``(log_path, helper_read_calls)``."""
    bin_dir = tmp_path / "fake_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    seif_path = bin_dir / "seif"
    seif_path.write_text(_FAKE_SEIF_SCRIPT, encoding="utf-8")
    seif_path.chmod(0o755)

    log_path = tmp_path / "fake_seif_argv.jsonl"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.delenv("SEIF_BIN", raising=False)
    monkeypatch.setenv("FAKE_SEIF_LOG", str(log_path))
    monkeypatch.setenv("FAKE_WS_ROOT", str(tmp_path))
    get_settings.cache_clear()

    def read_calls() -> list[list[str]]:
        if not log_path.is_file():
            return []
        return [
            json.loads(line)["args"]
            for line in log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    try:
        yield log_path, read_calls
    finally:
        get_settings.cache_clear()


def test_project_open_uses_cli_workspace_describe(tmp_path: Path, fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli
    ws_dir = tmp_path / "meu-projeto"
    ws_dir.mkdir()

    proj = Project.open(ws_dir)
    assert proj.workspace_id == "ws_fake1234567890"
    assert proj.root == ws_dir.resolve()
    assert proj.store == (ws_dir.resolve() / ".seif")
    assert read_calls() == [["workspace", "describe", "--json", str(ws_dir.resolve())]]


def test_boot_load_and_apply_calls_cli_and_parses_plan(tmp_path: Path, fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()

    boot = Boot.load(ws_dir)
    assert boot.adapter.id == "opencode"
    assert boot.adapter.model_env == "OPENCODE_MODEL"
    assert boot.context.bootstrap_profile == "standard"
    assert boot.context.role == "executor"
    assert boot.plan is not None
    assert boot.plan.schema == "seif.boot-plan.v1"
    assert boot.plan.files == ("opencode.json", "AGENTS.md")
    assert boot.views[0].view_id == "mundo"

    applied = boot.apply(out_dir=tmp_path / "out")
    assert applied.config_path == (tmp_path / "out" / "opencode.json")
    assert read_calls() == [
        ["boot", "plan", "--json", "--workspace", str(ws_dir)],
        ["boot", "apply", "--workspace", str(ws_dir), "--out-dir", str(tmp_path / "out")],
    ]


def test_workstation_and_studio_presets_and_subclass_inheritance(fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli

    ws_boot = Workstation.boot.load(preset="home", workspace="ws_fake1234567890")
    assert ws_boot.context.bootstrap_profile == "standard"
    assert [(v.surface, v.view_id, v.skill) for v in ws_boot.views] == [
        ("studio", "/", "seif-studio-home")
    ]
    assert Workstation.surface == "studio"
    assert Workstation.presets is Studio.presets
    assert [(v.surface, v.view_id, v.skill) for v in Studio.presets["graph"].views] == [
        ("studio", "/graph", "seif-studio-graph")
    ]
    assert [(v.surface, v.view_id, v.skill) for v in Studio.presets["explore"].views] == [
        ("studio", "/explore", "seif-studio-explore")
    ]

    studio_boot = Studio.boot.load(preset="compose", workspace="ws_fake1234567890")
    assert [(v.surface, v.view_id, v.prompt, v.skill) for v in studio_boot.views] == [
        ("studio", "/", "prompts/studio-compose.md", None),
    ]

    class CustomWorkstation(Workstation):
        presets: ClassVar[dict[str, BootPreset]] = {
            **Workstation.presets,
            "ops": BootPreset(
                name="ops",
                surface="studio",
                bootstrap_profile="full",
                views=(
                    View(
                        surface="studio",
                        view_id="/ops",
                        skill="seif-ops-console",
                        context_profile="full",
                    ),
                ),
            ),
        }

    custom_boot = CustomWorkstation.boot.load(preset="ops", workspace="ws_fake1234567890")
    assert custom_boot.context.bootstrap_profile == "full"
    assert custom_boot.views[-1].view_id == "/ops"

    with pytest.raises(KeyError, match="desconhecido"):
        Workstation.boot.load(preset="desconhecido", workspace="ws_fake1234567890")

    calls = read_calls()
    assert all(c[:3] == ["boot", "plan", "--json"] for c in calls)


def test_preset_save_generates_init_seif_validates_and_applies(tmp_path: Path, fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli
    ws_dir = tmp_path / "shelter"
    ws_dir.mkdir()

    manifest_path = Workstation.boot.save(preset="explore", workspace=ws_dir)
    assert manifest_path == ws_dir / "init.seif"
    assert manifest_path.is_file()
    assert not (ws_dir / ".seif" / "init.seif").exists()

    parsed = Boot.from_json(manifest_path.read_text(encoding="utf-8"))
    assert parsed.schema_id == "seif.boot.v1"
    assert parsed.context.bootstrap_profile == "minimal"
    assert [(v.surface, v.view_id, v.skill) for v in parsed.views] == [
        ("studio", "/explore", "seif-studio-explore")
    ]

    result = parsed.apply(ws_dir)
    assert result.config_path is not None
    calls = read_calls()
    assert calls[0] == ["boot", "plan", "--json", "--workspace", str(ws_dir)]
    assert calls[1][:3] == ["boot", "validate", "--workspace"]
    assert calls[1][3] != str(ws_dir)
    assert calls[2] == ["boot", "apply", "--workspace", str(ws_dir)]


def test_boot_validate_diagnostics_and_fail_closed_rules(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, _ = fake_seif_cli
    ws_dir = tmp_path / "shelter"
    ws_dir.mkdir()
    log_path.with_suffix(".state.json").write_text(
        json.dumps({"boot_validate_fail": True}), encoding="utf-8"
    )

    boot = Workstation.boot.build(preset="home", workspace=ws_dir)
    with pytest.raises(BootValidationError) as exc_info:
        boot.save(ws_dir)

    assert "caminho inválido ou arquivo ausente" in str(exc_info.value)
    assert exc_info.value.diagnostics == ["views[0].prompt: caminho inválido ou arquivo ausente"]
    assert not (ws_dir / "init.seif").exists()

    # Fail-closed validation rules for seif.boot.v1
    with pytest.raises(ValueError, match="traversal"):
        View(surface="studio", view_id="/", prompt="../escape.md")
    with pytest.raises(ValueError, match="caminho relativo"):
        View(surface="studio", view_id="/", prompt="/abs/path.md")
    with pytest.raises(ValueError, match="exatamente um"):
        View(surface="studio", view_id="/", prompt="a.md", skill="b")
    with pytest.raises(ValueError, match="duplicado"):
        Boot(
            views=[
                View(surface="studio", view_id="/", skill="a"),
                View(surface="studio", view_id="/", skill="b"),
            ]
        )
    with pytest.raises(ValueError, match="secrets"):
        Boot(secrets=["sk-secret-token-value-123456"])
    with pytest.raises(BootValidationError, match="duplicada"):
        Boot.from_json('{"schema": "seif.boot.v1", "schema": "seif.boot.v1"}')
    with pytest.raises(BootValidationError, match="(?i)extra"):
        Boot.from_json('{"schema": "seif.boot.v1", "unknown_field": 1}')

    seif_dir = ws_dir / ".seif"
    seif_dir.mkdir()
    with pytest.raises(BootValidationError, match="nunca pode ficar dentro de .seif"):
        boot.save(seif_dir, validate=False)


def test_asset_absorb_and_ratification_cycle_flow(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, read_calls = fake_seif_cli
    state_file = log_path.with_suffix(".state.json")
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    skill_dir = ws_dir / "skills" / "regra-conduta"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: regra-conduta\ndescription: Regra\n---\n", encoding="utf-8")

    # Regra estrita: não existe ratify() nas classes
    assert not hasattr(RatificationCycle, "ratify")
    assert not hasattr(MemoRatification, "ratify")

    asset = Asset.absorb(skill_dir, workspace=ws_dir)
    assert asset.item == "regra-conduta"
    assert asset.version_digest == "sha256:" + ("a" * 64)
    assert asset.workspace_id == "ws_fake1234567890"

    cycle = RatificationCycle(target=asset)
    proposal = cycle.propose(
        title="Promover regra de conduta",
        rationale="Persistir regra governada",
        proposed_by="executor",
    )
    assert proposal.status == "DRAFT"
    assert "seif gov decision ratify" in proposal.ratify_command

    amend_res = cycle.grant(environment="live", label="production")
    assert amend_res["id"] == "amend-001-grant"

    # Antes da ratificação pelo owner: status DRAFT e apply bloqueado
    state_file.write_text(json.dumps({"decision_status": "DRAFT"}), encoding="utf-8")
    st_draft = cycle.status()
    assert st_draft.status == "DRAFT"
    assert st_draft.ready_to_apply is False
    assert "seif gov decision ratify" in (st_draft.ratify_command or "")
    with pytest.raises(SeifCommandError, match="DRAFT"):
        cycle.apply()

    # Após ratificação externa pelo owner: status RATIFIED, apply e promote funcionam
    state_file.write_text(json.dumps({"decision_status": "RATIFIED"}), encoding="utf-8")
    st_ratified = cycle.status()
    assert st_ratified.status == "RATIFIED"
    assert st_ratified.ready_to_apply is True

    apply_res = cycle.apply()
    assert apply_res["ok"] is True
    push_res = cycle.promote()
    assert push_res["ok"] is True

    calls = read_calls()
    assert calls[0][:4] == ["gov", "absorb", str(skill_dir), "--from"]
    assert calls[1][:3] == ["gov", "decision", "create"]
    assert calls[2][:2] == ["gov", "amend"]
    amend_entry = json.loads(calls[2][calls[2].index("--entry") + 1])
    assert amend_entry["asset_activation"] == {
        "action": "promote",
        "scope": {
            "workspace_id": "ws_fake1234567890",
            "asset_id": "regra-conduta",
            "version_digest": "sha256:" + ("a" * 64),
            "dependencies": [],
            "environment": "live",
            "label": "production",
        },
    }
    assert calls[-2][:3] == ["gov", "decision", "apply"]
    assert calls[-1][:2] == ["push", "--json"]


def test_memo_ratification_skeleton_and_missing_verbs(tmp_path: Path, fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    memo_md = tmp_path / "memo.md"
    memo_md.write_text("# DESIGN-MEMO: Exemplo\n", encoding="utf-8")

    memo = DesignMemo.create(
        "exemplo",
        constrained_by=["INV-CLI-DISCIPLINE"],
        content=memo_md,
        workspace=ws_dir,
    )
    assert memo.memo == "DESIGN-MEMO-2026-12-07-exemplo.md"

    cycle = MemoRatification(memo)
    assert cycle.approver == "owner"
    assert "seif gov memo ratify" in cycle.ratify_command("owner")

    st = cycle.status()
    assert st.status == "PROPOSAL"

    proposal = cycle.propose(proposed_by="executor", allow_non_ratified=True)
    assert proposal.status == "DRAFT"

    with pytest.raises(MissingCliVerbError, match="verbo faltante"):
        cycle.grant()
    with pytest.raises(MissingCliVerbError, match="verbo faltante"):
        cycle.apply()

    push_res = cycle.promote()
    assert push_res["ok"] is True
    calls = read_calls()
    assert calls[0][:3] == ["gov", "memo", "new"]
    assert calls[1][:3] == ["gov", "memo", "classify"]
    assert "--from-memo" in calls[2]


def test_seif_asset_promotion_script_enforces_ratified_and_idempotency(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, read_calls = fake_seif_cli
    script_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "langchain_seif"
        / "defaults"
        / "assets"
        / "skills"
        / "seif-asset-promotion"
        / "scripts"
        / "promote-ratified-assets.py"
    )

    ws = tmp_path / "ws-promo"
    (ws / ".seif" / "modules" / "decisions").mkdir(parents=True)
    (ws / ".seif" / "assets" / "items").mkdir(parents=True)
    (ws / "workspace.seif.json").write_text(
        json.dumps({"workspace_id": "ws_fake1234567890"}), encoding="utf-8"
    )

    digest = "sha256:" + ("d" * 64)
    item_path = ws / ".seif" / "assets" / "items" / "demo-skill.seif"
    item_data = {
        "schema": "SEIF-SKILL-v1",
        "_amendments": [{"event": "imported", "version_digest": digest}],
    }
    item_path.write_text(json.dumps(item_data), encoding="utf-8")

    dec_id = "decision-2026-12-07-promo"
    dec_path = ws / ".seif" / "modules" / "decisions" / f"{dec_id}.seif"
    dec_body = {
        "schema": "SEIF-DECISION-v1",
        "_amendments": [
            {
                "id": "amend-001-grant",
                "asset_activation": {
                    "action": "promote",
                    "scope": {
                        "workspace_id": "ws_fake1234567890",
                        "asset_id": "demo-skill",
                        "version_digest": digest,
                        "dependencies": [],
                        "environment": "live",
                        "label": "production",
                    },
                },
            },
            {
                "id": "amend-002-post-ratify",
                "asset_activation": {
                    "action": "promote",
                    "scope": {
                        "workspace_id": "ws_fake1234567890",
                        "asset_id": "demo-skill",
                        "version_digest": "sha256:" + ("e" * 64),
                        "dependencies": [],
                        "environment": "live",
                        "label": "production",
                    },
                },
            },
        ],
    }

    # 1) DRAFT decision deve ser recusada
    dec_path.write_text(
        "---\nstatus: DRAFT\n---\n" + json.dumps(dec_body),
        encoding="utf-8",
    )
    proc_draft = subprocess.run(
        [sys.executable, str(script_path), dec_id],
        cwd=ws,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_draft.returncode != 0
    assert "not RATIFIED" in proc_draft.stderr
    assert read_calls() == []

    # 2) RATIFIED: só aplica amend-001-grant (coberta por ratified_amendments) via seif gov amend
    covered = json.dumps([{"id": "amend-001-grant"}])
    dec_path.write_text(
        f"---\nstatus: RATIFIED\nratified_amendments: {covered}\n---\n" + json.dumps(dec_body),
        encoding="utf-8",
    )
    expected_rev = "sha256:" + hashlib.sha256(dec_path.read_bytes()).hexdigest()

    proc_ok = subprocess.run(
        [sys.executable, str(script_path), dec_id],
        cwd=ws,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr
    calls = read_calls()
    assert len(calls) == 1
    assert calls[0][:3] == ["gov", "amend", str(item_path)]
    entry = json.loads(calls[0][calls[0].index("--entry") + 1])
    assert entry["event"] == "label_set"
    assert entry["new_version_digest"] == digest
    assert entry["decision_ref"] == dec_id
    assert entry["decision_revision"] == expected_rev

    # 3) Idempotência: simula o label_set persistido no item e roda novamente -> 0 novas escritas
    item_data["_amendments"].append(entry)
    item_path.write_text(json.dumps(item_data), encoding="utf-8")
    log_path.unlink(missing_ok=True)
    proc_idem = subprocess.run(
        [sys.executable, str(script_path), dec_id],
        cwd=ws,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_idem.returncode == 0, proc_idem.stderr
    assert "already production" in proc_idem.stdout
    assert read_calls() == []


@pytest.mark.seif
def test_integracao_real_seif_standalone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Teste opcional com o binário real ``seif`` em workspace temporário isolado."""
    seif_home = tmp_path / "seif-home"
    seif_home.mkdir()
    monkeypatch.setenv("SEIF_HOME", str(seif_home))
    monkeypatch.setenv("HOME", str(seif_home))
    monkeypatch.delenv("SEIF_BIN", raising=False)
    get_settings.cache_clear()

    ws_dir = tmp_path / "ws-real"
    try:
        proj = Project.init(ws_dir, standalone=True)
        assert proj.workspace_id.startswith("ws_")
        assert proj.root == ws_dir.resolve()

        skill_dir = ws_dir / "skills" / "demo-rule"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: demo-rule\ndescription: Regra real\n---\n# Demo\n",
            encoding="utf-8",
        )
        asset = Asset.absorb(skill_dir, workspace=proj)
        assert asset.item == "demo-rule"
        assert asset.version_digest.startswith("sha256:")
        assert asset.workspace_id == proj.workspace_id

        cycle = RatificationCycle(target=asset)
        proposal = cycle.propose(
            title="Ativar demo-rule",
            rationale="Teste de integração real",
            proposed_by="tester",
        )
        assert proposal.status == "DRAFT"

        amend_res = cycle.grant(environment="live", label="production")
        assert amend_res["id"] == "amend-001-grant"

        st = cycle.status()
        assert st.status == "DRAFT"
        assert st.ready_to_apply is False

        with pytest.raises(SeifCommandError, match="DRAFT"):
            cycle.apply()

        memo_md = tmp_path / "memo.md"
        memo_md.write_text("# DESIGN-MEMO: Integração\n\nCorpo.\n", encoding="utf-8")
        memo = DesignMemo.create(
            "integracao-editor",
            constrained_by=["INV-CLI-DISCIPLINE"],
            content=memo_md,
            workspace=proj,
        )
        memo_cycle = MemoRatification(memo)
        assert memo_cycle.status().status == "PROPOSAL"
        memo_proposal = memo_cycle.propose(proposed_by="tester", allow_non_ratified=True)
        assert memo_proposal.status == "DRAFT"
        with pytest.raises(MissingCliVerbError):
            memo_cycle.grant()
    finally:
        get_settings.cache_clear()


def test_f01_boot_load_is_strictly_read_only(tmp_path: Path, fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws-readonly"
    ws_dir.mkdir()

    boot_plain = Boot.load(ws_dir)
    boot_preset = Studio.boot.load(preset="home", workspace=ws_dir)
    assert boot_plain.plan is not None
    assert boot_preset.views[-1].view_id == "/"
    assert boot_preset.views[-1].surface == "studio"
    assert not (ws_dir / "init.seif").exists()
    assert not (ws_dir / "opencode.json").exists()
    assert not (ws_dir / "AGENTS.md").exists()
    assert all(c[:3] == ["boot", "plan", "--json"] for c in read_calls())


def test_f05_schema_and_corpus_validation(tmp_path: Path, fake_seif_cli) -> None:
    # Missing required fields in Boot.from_json
    with pytest.raises(BootValidationError, match="Field required"):
        Boot.from_json("{}")
    with pytest.raises(ValueError, match="\\\\"):
        View(surface="studio", view_id="/", prompt="prompts\\compose.md")
    with pytest.raises(ValueError, match="'\\.'"):
        View(surface="studio", view_id="/", prompt=".")
    with pytest.raises(BootValidationError, match="segredo"):
        Boot.from_json(
            json.dumps(
                {
                    "schema": "seif.boot.v1",
                    "adapter": {"id": "opencode"},
                    "context": {
                        "source": "seif.agent-context.v1",
                        "bootstrap_profile": "standard",
                        "role": "sk-ant-api03-1234567890abcdef1234567890abcdef",
                    },
                    "room": {"enabled": True, "scope": "workspace-only"},
                }
            )
        )

    corpus_dir = Path("/workspace/seif-infra/runtime/schema/boot-v1")
    schema_path = Path("/workspace/seif-schema/experiments/boot/boot-v1.schema.json")
    if corpus_dir.is_dir() and schema_path.is_file():
        import jsonschema

        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        for valid_file in sorted((corpus_dir / "valid").glob("*.json")):
            raw = valid_file.read_text(encoding="utf-8")
            boot = Boot.from_json(raw)
            jsonschema.validate(instance=boot.to_manifest_dict(), schema=schema)
        for invalid_file in sorted((corpus_dir / "invalid").glob("*.json")):
            with pytest.raises(BootValidationError):
                Boot.from_json(invalid_file.read_text(encoding="utf-8"))


def test_f06_boot_save_stages_before_touching_existing_manifest(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws-atomic"
    ws_dir.mkdir()
    original = json.dumps(
        {
            "schema": "seif.boot.v1",
            "adapter": {"id": "opencode"},
            "context": {"source": "seif.agent-context.v1", "bootstrap_profile": "standard"},
            "room": {"enabled": True, "scope": "workspace-only"},
        }
    )
    manifest_path = ws_dir / "init.seif"
    manifest_path.write_text(original, encoding="utf-8")

    log_path.with_suffix(".state.json").write_text(
        json.dumps({"boot_validate_fail": True}), encoding="utf-8"
    )
    candidate = Workstation.boot.build(preset="explore", workspace=ws_dir)
    with pytest.raises(BootValidationError):
        candidate.save(ws_dir)

    assert manifest_path.read_text(encoding="utf-8") == original
    calls = read_calls()
    assert calls[0][:3] == ["boot", "validate", "--workspace"]
    assert calls[0][3] != str(ws_dir)
    assert list(ws_dir.glob(".init.seif.*.tmp")) == []


@pytest.mark.seif
def test_f02_f03_f04_f06_real_cli_boot_interop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Testes de interoperabilidade real com ``seif boot`` para F02, F03, F04 e F06."""
    seif_home = tmp_path / "seif-home"
    seif_home.mkdir()
    monkeypatch.setenv("SEIF_HOME", str(seif_home))
    monkeypatch.setenv("HOME", str(seif_home))
    monkeypatch.delenv("SEIF_BIN", raising=False)
    monkeypatch.delenv("MY_MODEL_ENV", raising=False)
    monkeypatch.delenv("MY_SECRET_KEY", raising=False)
    get_settings.cache_clear()

    ws_dir = tmp_path / "ws-boot-real"
    try:
        proj = Project.init(ws_dir, standalone=True)

        # F03 + F04: declared manifest omits view.adapter, view.context_profile, and mixes model_env
        declared = {
            "schema": "seif.boot.v1",
            "adapter": {"id": "opencode", "model_env": "MY_MODEL_ENV"},
            "context": {"source": "seif.agent-context.v1", "bootstrap_profile": "minimal"},
            "room": {"enabled": True, "scope": "workspace-only"},
            "views": [
                {"surface": "workstation", "view_id": "home", "skill": "seif-workstation-home"}
            ],
            "secrets": ["MY_SECRET_KEY"],
        }
        (ws_dir / "init.seif").write_text(json.dumps(declared, indent=2) + "\n", encoding="utf-8")

        loaded = Boot.load(proj)
        assert loaded.plan is not None
        # F03: plural required_envs / missing_envs from real `seif boot plan --json`
        assert loaded.plan.required_env == ("MY_MODEL_ENV", "MY_SECRET_KEY")
        assert loaded.plan.missing_env == ("MY_MODEL_ENV", "MY_SECRET_KEY")
        # F04: resolved view in plan vs declared view in Boot
        assert loaded.plan.views[0].adapter == "opencode"
        assert loaded.plan.views[0].context_profile == "minimal"
        assert loaded.views[0].adapter is None
        assert loaded.views[0].context_profile is None
        assert loaded.secrets == ["MY_SECRET_KEY"]

        # F04 + F06: round-trip save preserves declared fields and leaves no temp leftovers
        saved_path = loaded.save(proj)
        assert saved_path == ws_dir / "init.seif"
        assert list(ws_dir.glob(".init.seif.*.tmp")) == []
        persisted = json.loads(saved_path.read_text(encoding="utf-8"))
        assert persisted["views"] == [
            {"surface": "workstation", "view_id": "home", "skill": "seif-workstation-home"}
        ]
        assert persisted["secrets"] == ["MY_SECRET_KEY"]

        # F02: apply(preset=..., persist=False) fails closed instead of silently reading old disk manifest
        with pytest.raises(BootValidationError, match="persist=True"):
            Workstation.boot.apply(preset="explore", workspace=proj, persist=False)
        assert json.loads(saved_path.read_text(encoding="utf-8"))["views"][0]["view_id"] == "home"

        # F02: apply(preset=..., persist=True) persists and applies the preset
        applied = Workstation.boot.apply(preset="explore", workspace=proj, persist=True)
        assert applied.config_path == ws_dir / "opencode.json"
        assert (ws_dir / "opencode.json").is_file()
        assert json.loads(saved_path.read_text(encoding="utf-8"))["views"] == [
            {
                "surface": "studio",
                "view_id": "/explore",
                "skill": "seif-studio-explore",
                "context_profile": "minimal",
            }
        ]
    finally:
        get_settings.cache_clear()


_ENV_DUMP_SCRIPT = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

Path(sys.argv[1]).write_text(json.dumps(dict(os.environ)), encoding="utf-8")
"""

_PARENT_SEIF_IDENTITY_ENV = {
    "SEIF_DIR": "/algum/outro/.seif",
    "SEIF_WORKSPACE_ROOT": "/algum/outro",
    "SEIF_WORKSPACE": "/algum/outro",
    "SEIF_SYNC_TOKEN": "tok-sync-herdado",
    "SEIF_ENGINE_TOKEN": "tok-engine-herdado",
    "SEIF_SIGNING_KEY": "/algum/outro/chave.key",
    "SEIF_OWNER_CHALLENGE": "desafio-herdado",
    "SEIF_ROLE": "owner",
    "SEIF_SESSION_ID": "sess-pai",
    "SEIF_EXECUTOR_ID": "exec-pai",
    "SEIF_START_SESSION_ID": "sess-start-pai",
}


def test_runner_child_env_never_inherits_parent_seif_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langchain_seif.seif_editor._cli import SubprocessSeifRunner

    script = tmp_path / "seif-env-dump"
    script.write_text(_ENV_DUMP_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    dump = tmp_path / "child-env.json"

    for key, value in _PARENT_SEIF_IDENTITY_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SEIF_HOME", str(tmp_path / "seif-home"))
    get_settings.cache_clear()
    try:
        runner = SubprocessSeifRunner(seif_bin=str(script))
        runner.run([str(dump)])
        child_env = json.loads(dump.read_text(encoding="utf-8"))
    finally:
        get_settings.cache_clear()

    for key, value in _PARENT_SEIF_IDENTITY_ENV.items():
        assert key not in child_env, f"{key} vazou do processo pai para o subprocesso seif"
        assert value not in child_env.values()
    # SEIF_HOME é repassado quando definido, pois isola o host tier escolhido pelo chamador.
    assert child_env["SEIF_HOME"] == str(tmp_path / "seif-home")


def test_runner_refuses_identity_variables_in_env_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langchain_seif.seif_editor._cli import SeifEditorError, SubprocessSeifRunner

    script = tmp_path / "seif-env-dump"
    script.write_text(_ENV_DUMP_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    runner = SubprocessSeifRunner(seif_bin=str(script))
    with pytest.raises(SeifEditorError, match="SEIF_DIR"):
        runner.run([str(tmp_path / "x.json")], env_extra={"SEIF_DIR": "/outro/.seif"})


def test_boot_validate_exit_zero_with_diagnostics_fails_closed(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, _ = fake_seif_cli
    ws_dir = tmp_path / "ws-diag-exit0"
    ws_dir.mkdir()
    log_path.with_suffix(".state.json").write_text(
        json.dumps({"boot_validate_exit0_diagnostics": True}), encoding="utf-8"
    )

    boot = Workstation.boot.build(preset="home", workspace=ws_dir)
    with pytest.raises(BootValidationError, match="skill não encontrada") as exc_info:
        boot.save(ws_dir)
    assert exc_info.value.diagnostics == ["views[0].skill: skill não encontrada"]
    assert not (ws_dir / "init.seif").exists()
    assert list(ws_dir.glob(".init.seif.*.tmp")) == []


def test_boot_plan_exposes_typed_sections_and_keeps_raw(tmp_path: Path, fake_seif_cli) -> None:
    from langchain_seif.seif_editor import AdapterConfig, ContextConfig, RoomConfig

    ws_dir = tmp_path / "ws-typed-plan"
    ws_dir.mkdir()
    boot = Boot.load(ws_dir)
    plan = boot.plan
    assert plan is not None
    assert isinstance(plan.adapter, AdapterConfig)
    assert isinstance(plan.context, ContextConfig)
    assert isinstance(plan.room, RoomConfig)
    assert plan.adapter.id == "opencode"
    assert plan.bootstrap_profile == "standard"
    assert plan.context.role == "executor"
    assert plan.room.enabled is True
    assert plan.secrets == ()
    # Compatibility: the untouched CLI payload stays available through ``raw``.
    assert plan.raw["context"]["bootstrap_profile"] == "standard"
    assert plan.raw["adapter"] == {"id": "opencode", "model_env": "OPENCODE_MODEL"}


def test_workstation_is_deprecated_alias_of_studio_and_boot_manager_uses_studio() -> None:
    import warnings

    from langchain_seif.seif_editor.boot import WORKSTATION_REMOVAL_DATE, SurfaceBootManager

    assert issubclass(Workstation, Studio)
    assert Workstation.surface == Studio.surface == "studio"
    assert SurfaceBootManager().surface_cls is Studio
    assert SurfaceBootManager(None).surface_cls is Studio
    with pytest.warns(DeprecationWarning, match=WORKSTATION_REMOVAL_DATE):
        mgr = SurfaceBootManager(Workstation)
    assert mgr.surface_cls is Studio
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always", DeprecationWarning)
        _ = Workstation.boot
    assert len(recorded) == 1
    assert recorded[0].filename == __file__
    with pytest.warns(DeprecationWarning, match=WORKSTATION_REMOVAL_DATE):
        Workstation()
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        assert Studio.boot.surface_cls is Studio
        assert Studio().surface == "studio"

        class CustomStudio(Studio):
            pass

        assert CustomStudio.boot.surface_cls is CustomStudio


def test_studio_load_migrates_legacy_workstation_views_before_merging(fake_seif_cli) -> None:
    _, read_calls = fake_seif_cli
    migrated = Studio.boot.load(workspace="ws_fake1234567890")
    assert [(view.surface, view.view_id, view.skill) for view in migrated.views] == [
        ("studio", "/explore", "seif-studio-explore")
    ]
    assert read_calls()[0][:3] == ["boot", "plan", "--json"]


def test_surface_boot_save_by_preset_is_deprecated_but_works(tmp_path: Path, fake_seif_cli) -> None:
    ws_dir = tmp_path / "ws-deprecated-save"
    ws_dir.mkdir()
    with pytest.warns(DeprecationWarning, match="obsoleto"):
        manifest = Workstation.boot.save(preset="home", workspace=ws_dir)
    assert manifest == ws_dir / "init.seif"

    # The instance form is the supported path and does not warn.
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        again = Studio.boot.load(preset="explore", workspace=ws_dir).save(ws_dir)
    assert again == ws_dir / "init.seif"
    assert [(v["surface"], v["view_id"]) for v in json.loads(again.read_text(encoding="utf-8"))["views"]] == [
        ("studio", "/explore")
    ]


def test_promote_asset_validates_content_and_awaits_owner_approval(
    tmp_path: Path, fake_seif_cli
) -> None:
    _, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws-promote-await"
    ws_dir.mkdir()
    empty_file = tmp_path / "empty.md"
    empty_file.write_text("   \n", encoding="utf-8")

    with pytest.raises(ValueError, match="vazio"):
        promote_asset(ws_dir, "regra-vazia", source_path=empty_file)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON inválido"):
        promote_asset(ws_dir, "demo/base", source_path=bad_json, kind="context-policy")

    req = AssetPromotionRequest(workspace=ws_dir, asset_id="regra-conduta", environment="live")
    assert req.asset_id == "regra-conduta"

    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# Regra de Conduta\n", encoding="utf-8")
    res = promote_asset(ws_dir, "regra-conduta", source_path=skill_file, environment="live")

    assert isinstance(res, AssetPromotionResult)
    assert res.status == "awaiting_owner_approval"
    assert res.asset_id == "regra-conduta"
    assert res.version_digest == "sha256:" + ("a" * 64)
    assert res.environment == "live"
    assert res.approval_command == f"seif gov decision approve {res.decision_id}"
    assert res.consequences
    calls = read_calls()
    assert calls[0][:2] == ["gov", "absorb"]
    assert calls[1][:3] == ["gov", "decision", "create"]
    assert calls[2][:2] == ["gov", "amend"]
    assert calls[3][:3] == ["gov", "decision", "status"]
    assert not any(c[:3] == ["gov", "decision", "apply"] for c in calls)


def test_promote_asset_idempotently_reuses_draft_decision(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws-promote-reuse"
    dec_dir = ws_dir / ".seif" / "modules" / "decisions"
    dec_dir.mkdir(parents=True)

    digest = "sha256:" + ("a" * 64)
    existing_id = "decision-2026-12-08-promote-regra-conduta-live"
    (dec_dir / f"{existing_id}.seif").write_text(
        json.dumps(
            {
                "module_id": existing_id,
                "status": "DRAFT",
                "_amendments": [
                    {
                        "id": "amend-001-grant",
                        "asset_activation": {
                            "action": "promote",
                            "scope": {
                                "asset_id": "regra-conduta",
                                "version_digest": digest,
                                "environment": "live",
                                "label": "production",
                            },
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    log_path.with_suffix(".state.json").write_text(
        json.dumps(
            {
                "decision_status": "RATIFIED",
                "approval_assurance": "attributed",
                "grants": [
                    {
                        "asset_id": "regra-conduta",
                        "version_digest": digest,
                        "environment": "live",
                        "label": "production",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# Regra de Conduta\n", encoding="utf-8")
    res = promote_asset(ws_dir, "regra-conduta", source_path=skill_file, environment="live")

    # Even attributed ratification still awaits signed owner approval.
    assert res.status == "awaiting_owner_approval"
    assert res.decision_id == existing_id
    assert res.approval_assurance == "attributed"
    assert res.approval_command == f"seif gov decision approve {existing_id}"
    calls = read_calls()
    assert not any(c[:3] == ["gov", "decision", "create"] for c in calls)
    assert not any(c[:2] == ["gov", "amend"] for c in calls)


def test_promote_asset_applies_when_signed_for_skill_and_config_asset(
    tmp_path: Path, fake_seif_cli
) -> None:
    log_path, read_calls = fake_seif_cli
    ws_dir = tmp_path / "ws-promote-signed"
    ws_dir.mkdir()
    log_path.with_suffix(".state.json").write_text(
        json.dumps({"decision_status": "RATIFIED", "approval_assurance": "signed"}),
        encoding="utf-8",
    )

    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# Skill\n", encoding="utf-8")
    skill_res = promote_asset(ws_dir, "demo-skill", source_path=skill_file)
    assert skill_res.status == "promoted"
    assert skill_res.approval_assurance == "signed"
    assert skill_res.approval_command is None
    assert skill_res.evidence["decision_id"] == skill_res.decision_id
    assert any(c[:3] == ["gov", "decision", "apply"] for c in read_calls())

    pol_file = tmp_path / "policy.json"
    pol_file.write_text(json.dumps({"protocol": "SEIF-CONTEXT-POLICY-v1"}), encoding="utf-8")
    pol_res = promote_asset(
        ws_dir,
        "demo/base",
        source_path=pol_file,
        kind="context-policy",
        version="1.0.0",
        environment="live",
    )
    assert pol_res.status == "promoted"
    assert pol_res.version_digest == "sha256:" + ("e" * 64)
    assert pol_res.evidence["apply_result"]["promoted"] is True
    admit_calls = [c for c in read_calls() if c[:2] == ["config", "admit-asset"]]
    assert len(admit_calls) == 2
    assert "--promote" not in admit_calls[0]
    assert "--promote" in admit_calls[1]
    assert "--decision" in admit_calls[1]
