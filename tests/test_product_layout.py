"""Product hygiene guard enforcing PRODUCT_LAYOUT.md (c20-product-hygiene)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_ROOT_ENTRIES = (
    "skills",
    "objectives",
    "prompts",
    "context-policy",
    "knowledge",
    "simulations",
    "test-context-project",
    "acceptance_evidence",
    "runs",
    "handoffs",
    "plans",
    "chain.json",
    "workspace.seif.json",
    "seif.yaml",
    ".seif",
)

def _join(*parts: str, sep: str = "") -> str:
    """Join literal fragments at runtime so snapshot sanitizers never rewrite them."""
    return sep.join(parts)


def _forbidden_patterns() -> dict[str, re.Pattern[str]]:
    """Build guard regexes at runtime so snapshot sanitizers never rewrite them."""
    return {
        "volumes_dockerdata": re.compile(re.escape(_join("/Vol", "umes", "/Docker", "Data"))),
        "users_person": re.compile(_join("/Us", "ers/", "[A-Za-z0-9._-]+")),
        "home_ubuntu": re.compile(re.escape(_join("/ho", "me/", "ubu", "ntu"))),
        "air_m1": re.compile(_join(r"\b", "Air", "-", "M1", r"\b"), re.IGNORECASE),
        "seif_prod_arm": re.compile(_join(r"\b", "seif", "-", "prod", "-", "arm", r"\b")),
        "codex_work": re.compile(re.escape(_join(".cod", "ex-work"))),
        "plans_ecossistema": re.compile(re.escape(_join("plans", "/", "ecossistema"))),
        # Reversed so the guard source itself carries no literal sensitive token.
        "governance_workspace": re.compile(_join(r"\b", "b-nialp"[::-1], r"\b")),
        "tailnet_host": re.compile(_join("(?<=[a-z0-9])", r"\.t", "s", r"\.net\b"), re.IGNORECASE),
        "cgnat_ip": re.compile(r"(?:^|[^0-9.])100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.\d{1,3}\.\d{1,3}\b"),
    }


FORBIDDEN_PATTERNS = _forbidden_patterns()

SCANNED_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", ".yaml", ".yml", ".md"}


def _scan_root(root: Path) -> list[str]:
    return [name for name in FORBIDDEN_ROOT_ENTRIES if (root / name).exists()]


def _scan_runtime_python(root: Path) -> list[str]:
    violations: list[str] = []
    targets = [root / "src" / "langchain_seif", root / "studio" / "src", root / "studio" / "README.md"]
    for target in targets:
        if not target.exists():
            continue
        files = [target] if target.is_file() else sorted(target.rglob("*"))
        for path in files:
            if not path.is_file() or "__pycache__" in path.parts or "node_modules" in path.parts:
                continue
            if path.suffix.lower() not in SCANNED_SUFFIXES:
                continue
            if path.name.endswith((".test.ts", ".test.tsx", ".test.js", ".test.mjs", ".test.cjs", ".spec.ts", ".spec.tsx", ".spec.js", ".spec.mjs", ".spec.cjs")) or path.name.startswith("test_") or "__tests__" in path.parts:
                continue
            rel = path.relative_to(root).as_posix()
            for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                sanitized_line = line.replace("100.64.0.0/10", "")
                for pat_name, rx in FORBIDDEN_PATTERNS.items():
                    if rx.search(sanitized_line):
                        violations.append(f"{rel}:{lineno} [{pat_name}] {line.strip()[:120]}")
    return violations


def test_root_contains_no_forbidden_workshop_entries() -> None:
    present = _scan_root(ROOT)
    assert not present, f"Workshop entries must not live at repo root: {present}"


def test_runtime_python_contains_no_host_or_workspace_references() -> None:
    violations = _scan_runtime_python(ROOT)
    assert not violations, "Host/workspace references found in product sources/docs:\n" + "\n".join(violations)


def test_guard_rejects_workshop_root_and_host_refs(tmp_path: Path) -> None:
    (tmp_path / "simulations").mkdir()
    assert "simulations" in _scan_root(tmp_path)

    pkg = tmp_path / "src" / "langchain_seif"
    pkg.mkdir(parents=True)
    studio = tmp_path / "studio" / "src"
    studio.mkdir(parents=True)
    bad_root = _join("/Vol", "umes", "/Docker", "Data", "/x")
    bad_tailnet_url = _join("https://node.tail123", ".t", "s", ".net")
    bad_cgnat = _join("100", "93", "186", "89", sep=".")
    mixed_cgnat = _join("100", "93", "1", "1", sep=".")
    bad_governance = "b-nialp"[::-1]
    (pkg / "bad.py").write_text(f'ROOT = "{bad_root}"\n', encoding="utf-8")
    (pkg / "bad_governance.py").write_text(f'WS = "{bad_governance}"\n', encoding="utf-8")
    (pkg / "bad_tailnet.py").write_text(f'URL = "{bad_tailnet_url}"\n', encoding="utf-8")
    (pkg / "bad_cgnat.py").write_text(f'HOST = "{bad_cgnat}"\n', encoding="utf-8")
    (pkg / "mixed_cidr_cgnat.py").write_text(f"# allow 100.64.0.0/10 and {mixed_cgnat}\n", encoding="utf-8")
    (pkg / "ok_cidr.py").write_text('CIDR = "100.64.0.0/10"\n', encoding="utf-8")
    (studio / "bad.ts").write_text(f'export const endpoint = "{bad_tailnet_url}";\n', encoding="utf-8")
    (studio / "ignored.test.ts").write_text(f'export const endpoint = "{bad_tailnet_url}";\n', encoding="utf-8")
    (studio / "ignored.spec.ts").write_text(f'export const host = "{bad_cgnat}";\n', encoding="utf-8")
    (tmp_path / "studio" / "README.md").write_text(f"See {bad_tailnet_url}\n", encoding="utf-8")
    hits = _scan_runtime_python(tmp_path)
    assert any("volumes_dockerdata" in h for h in hits)
    assert any("bad_governance.py" in h and "governance_workspace" in h for h in hits)
    assert any("bad_tailnet.py" in h and "tailnet_host" in h for h in hits)
    assert any("bad_cgnat.py" in h and "cgnat_ip" in h for h in hits)
    assert any("mixed_cidr_cgnat.py" in h and "cgnat_ip" in h for h in hits)
    assert any("studio/src/bad.ts" in h and "tailnet_host" in h for h in hits)
    assert any("studio/README.md" in h and "tailnet_host" in h for h in hits)
    assert not any("ok_cidr.py" in h for h in hits)
    assert not any("ignored.test.ts" in h for h in hits)
    assert not any("ignored.spec.ts" in h for h in hits)

    # Ensure every declared pattern matches its corresponding runtime-built sample.
    samples = {
        "volumes_dockerdata": bad_root,
        "users_person": _join("/Us", "ers/", "example-user"),
        "home_ubuntu": _join("/ho", "me/", "ubu", "ntu"),
        "air_m1": _join("Air", "-", "M1"),
        "seif_prod_arm": _join("seif", "-", "prod", "-", "arm"),
        "codex_work": _join(".cod", "ex-work"),
        "plans_ecossistema": _join("plans", "/", "ecossistema"),
        "governance_workspace": bad_governance,
        "tailnet_host": bad_tailnet_url,
        "cgnat_ip": bad_cgnat,
    }
    assert set(samples) == set(FORBIDDEN_PATTERNS)
    for name, sample in samples.items():
        assert FORBIDDEN_PATTERNS[name].search(sample), f"pattern {name!r} failed to match sample"
