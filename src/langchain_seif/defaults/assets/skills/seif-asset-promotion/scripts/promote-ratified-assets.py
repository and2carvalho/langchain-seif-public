#!/usr/bin/env python3
"""Apply the asset activations of a ratified decision (skill seif-asset-promotion).

Usage (from the workspace root, or anywhere inside it):
  python3 skills/seif-asset-promotion/scripts/promote-ratified-assets.py <decision-id> [--dry-run]

After the owner ratifies a decision with `seif gov decision ratify`, this tool
writes one `label_set` event per `asset_activation` amendment that the
ratification covered, through `seif gov amend` (never by editing the store).
It derives everything the hand-written promote-*.sh scripts carried:
  - the decision revision that `ratify` printed: the store's snapshot
    .seif/assets/decisions/<sha256>.seif when one exists, otherwise the sha256
    of the decision file as ratified;
  - expected_revision: the number of events on the asset item;
  - old_version_digest: the version that holds the label in that environment now;
  - event_id: promote-<asset>-<environment>-<n>, n = label moves in that environment + 1.
It is idempotent: an activation whose version already holds the label is skipped,
and it never moves a label back to a version older than the one holding it.
Reads .seif/ only; every write goes through `seif gov amend`.
"""
import hashlib
import json
import os
import pathlib
import subprocess
import sys

def workspace_root():
    """The nearest directory, from the current one upwards, with .seif/ and workspace.seif.json."""
    here = pathlib.Path.cwd().resolve()
    for d in [here, *here.parents]:
        if (d / ".seif").is_dir() and (d / "workspace.seif.json").is_file():
            return d
    print("promote-ratified-assets: run it inside a SEIF workspace", file=sys.stderr)
    sys.exit(1)


ROOT = workspace_root()
SEIF = ROOT / ".seif"


def fail(msg):
    print(f"promote-ratified-assets: {msg}", file=sys.stderr)
    sys.exit(1)


def frontmatter(path):
    fm, lines = {}, path.read_text().splitlines()
    if not lines or lines[0] != "---":
        return fm
    for line in lines[1:]:
        if line == "---":
            break
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip()
    return fm


def json_body(path):
    text = path.read_text()
    end = text.find("\n---", 4) if text.startswith("---") else -1
    body = text[end + 4:] if end >= 0 else text
    start = body.find("{")
    return json.loads(body[start:]) if start >= 0 else {}


def decision_revision(decision_id, dpath):
    """The revision the ratification printed: sha256 of the decision file as ratified.

    The asset store keeps a copy under .seif/assets/decisions/<sha256>.seif, but only
    after the first label_set that cites it. Before that, the revision is the digest of
    the decision file itself, which is unchanged since ratification unless someone
    amended it afterwards (the store then refuses the label, which is correct)."""
    for snap in sorted((SEIF / "assets" / "decisions").glob("*.seif")):
        if frontmatter(snap).get("module_id") != decision_id:
            continue
        digest = hashlib.sha256(snap.read_bytes()).hexdigest()
        if digest != snap.stem:
            fail(f"snapshot {snap.name} does not match its content digest")
        return "sha256:" + digest
    return "sha256:" + hashlib.sha256(dpath.read_bytes()).hexdigest()


def main():
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    dry = "--dry-run" in sys.argv[1:]
    if len(args) != 1:
        fail(__doc__.strip().splitlines()[2].strip())
    decision_id = args[0]
    dpath = SEIF / "modules" / "decisions" / f"{decision_id}.seif"
    if not dpath.is_file():
        fail(f"decision not found: {dpath}")
    fm = frontmatter(dpath)
    if fm.get("status") != "RATIFIED":
        fail(f"{decision_id} is {fm.get('status') or 'unknown'}, not RATIFIED")
    covered = {a["id"] for a in json.loads(fm.get("ratified_amendments", "[]"))}
    revision = decision_revision(decision_id, dpath)

    for amend in json_body(dpath).get("_amendments", []):
        act = amend.get("asset_activation")
        if not act or amend.get("id") not in covered:
            continue
        if act.get("action") != "promote":
            print(f"skip {amend['id']}: action {act.get('action')} is not handled")
            continue
        scope = act["scope"]
        name, env, label, digest = scope["asset_id"], scope["environment"], scope["label"], scope["version_digest"]
        item = SEIF / "assets" / "items" / f"{name}.seif"
        events = json_body(item).get("_amendments", [])
        versions = {e.get("version_digest") for e in events if e.get("event") == "imported"}
        if digest not in versions:
            fail(f"{name}: version {digest} was never imported")
        moves = [e for e in events if e.get("event") == "label_set"
                 and e.get("environment", "live") == env and e.get("label") == label]
        current = moves[-1]["new_version_digest"] if moves else None
        if current == digest:
            print(f"already {label}: {name} ({env}) {digest[:19]}")
            continue
        order = [e.get("version_digest") for e in events if e.get("event") == "imported"]
        if current in order and order.index(digest) < order.index(current):
            # Never move a label back: a later decision already promoted a newer version.
            print(f"superseded: {name} ({env}) holds newer {current[:19]}; not moving back to {digest[:19]}")
            continue
        entry = {
            "event": "label_set",
            "event_id": f"promote-{name}-{env}-{len(moves) + 1}",
            "expected_revision": len(events),
            "environment": env,
            "label": label,
            "old_version_digest": current,
            "new_version_digest": digest,
            "decision_ref": decision_id,
            "decision_revision": revision,
        }
        if dry:
            print("would amend", item.relative_to(ROOT), json.dumps(entry))
            continue
        subprocess.run(["seif", "gov", "amend", str(item), "--entry", json.dumps(entry)],
                       check=True, cwd=ROOT, stdout=subprocess.DEVNULL,
                       env={**os.environ, "SEIF_SESSION_ID": os.environ.get("SEIF_SESSION_ID", "asset-promotion")})
        print(f"{label}: {name} ({env}) {digest[:19]}")


if __name__ == "__main__":
    main()
