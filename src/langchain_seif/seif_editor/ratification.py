"""``Asset``, ``DesignMemo``, ``RatificationCycle``, and ``MemoRatification`` models."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from langchain_seif.seif_editor._cli import (
    MissingCliVerbError,
    SeifCommandError,
    SeifRunner,
    extract_diagnostics,
    get_runner,
    resolve_workspace_arg,
    resolve_workspace_dir,
)

_STATUS_IN_ERROR_RE = re.compile(r'status is "([A-Z_]+)"')


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:48] or "decision"


def _parse_decision_create_output(stdout: str, *, fallback_slug: str, fallback_title: str) -> dict[str, Any]:
    text = stdout.strip()
    if text.startswith("{"):
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise SeifCommandError("seif gov decision create devolveu JSON não-objeto", stdout=stdout)
        return payload

    parsed: dict[str, Any] = {}
    for line in stdout.splitlines():
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        clean_key = key.strip().lower().replace(" ", "_")
        clean_val = val.strip()
        if clean_key in {"module_id", "title", "classification", "status", "proposed_by", "recorded_by", "path", "ratifies_memo", "memo_status"}:
            parsed[clean_key] = clean_val
    if "module_id" not in parsed:
        for line in stdout.splitlines():
            m = re.search(r"\[(decision-create|decision-from-memo)\]\s+(\S+)", line)
            if m and not m.group(2).startswith("warning:"):
                parsed["module_id"] = m.group(2)
                break
    parsed.setdefault("module_id", fallback_slug)
    parsed.setdefault("title", fallback_title)
    parsed.setdefault("status", "DRAFT")
    return parsed


@dataclass(frozen=True)
class Asset:
    """Governed asset version captured via ``seif gov absorb``."""

    item: str
    version_digest: str
    workspace_id: str | None = None
    item_path: str | None = None
    capture_digest: str | None = None
    source_path: Path | None = None
    workspace: Any = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def asset_id(self) -> str:
        """Logical asset identifier (same as ``item``)."""
        return self.item

    @classmethod
    def absorb(
        cls,
        path: str | Path,
        *,
        from_source: str = "agent-skills",
        workspace: Any = None,
        item: str | None = None,
        cycle: str | None = None,
        source_location: str | None = None,
        dry_run: bool = False,
        runner: SeifRunner | None = None,
    ) -> Asset:
        """Capture an asset via ``seif gov absorb <path> --from <source> --json``."""
        cli = get_runner(runner)
        target = Path(path)
        args = ["gov", "absorb", str(target), "--from", from_source, "--json"]
        ws_arg = resolve_workspace_arg(workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        if item is not None:
            args.extend(["--item", item])
        if cycle is not None:
            args.extend(["--cycle", cycle])
        if source_location is not None:
            args.extend(["--source-location", source_location])
        if dry_run:
            args.append("--dry-run")

        result = cli.run(args)
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif gov absorb devolveu resposta não-objeto",
                argv=result.argv,
                stdout=result.stdout,
            )
        item_name = payload.get("item") or payload.get("asset_id")
        digest = payload.get("version_digest")
        if not isinstance(item_name, str) or not item_name.strip():
            raise SeifCommandError(
                "seif gov absorb não retornou 'item'",
                argv=result.argv,
                stdout=result.stdout,
            )
        if not isinstance(digest, str) or not digest.strip():
            raise SeifCommandError(
                "seif gov absorb não retornou 'version_digest'",
                argv=result.argv,
                stdout=result.stdout,
            )
        return cls(
            item=item_name.strip(),
            version_digest=digest.strip(),
            workspace_id=payload.get("workspace_id"),
            item_path=payload.get("item_path"),
            capture_digest=payload.get("capture_digest"),
            source_path=target,
            workspace=workspace,
            raw=dict(payload),
        )


@dataclass(frozen=True)
class DesignMemo:
    """Governed design memo managed via ``seif gov memo``."""

    memo: str
    file: Path | None = None
    constrained_by: tuple[str, ...] = ()
    graph_node_index: int | None = None
    workspace: Any = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    _runner: SeifRunner | None = field(default=None, repr=False, compare=False)

    @classmethod
    def create(
        cls,
        slug: str,
        *,
        constrained_by: str | list[str] | tuple[str, ...],
        content: str | Path,
        depends_on: list[str] | None = None,
        note: str | None = None,
        status: str | None = None,
        supersedes: list[str] | None = None,
        workspace: Any = None,
        runner: SeifRunner | None = None,
    ) -> DesignMemo:
        """Write a new design memo and coherence node via ``seif gov memo new``."""
        cli = get_runner(runner)
        constraints = (
            constrained_by
            if isinstance(constrained_by, str)
            else ",".join(constrained_by)
        )
        args = [
            "gov",
            "memo",
            "new",
            slug,
            "--constrained-by",
            constraints,
            "--content",
            str(content),
            "--json",
        ]
        if depends_on:
            args.extend(["--depends-on", ",".join(depends_on)])
        if note is not None:
            args.extend(["--note", note])
        if status is not None:
            args.extend(["--status", status])
        if supersedes:
            args.extend(["--supersedes", ",".join(supersedes)])
        ws_arg = resolve_workspace_arg(workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])

        result = cli.run(args)
        payload = result.json()
        if not isinstance(payload, dict) or not payload.get("memo"):
            raise SeifCommandError(
                "seif gov memo new não retornou identificador 'memo'",
                argv=result.argv,
                stdout=result.stdout,
            )
        file_raw = payload.get("file")
        return cls(
            memo=str(payload["memo"]),
            file=Path(file_raw) if isinstance(file_raw, str) and file_raw else None,
            constrained_by=tuple(str(c) for c in (payload.get("constrained_by") or ())),
            graph_node_index=payload.get("graph_node_index"),
            workspace=workspace,
            raw=dict(payload),
            _runner=cli,
        )

    def classify(self, *, runner: SeifRunner | None = None) -> dict[str, Any]:
        """Run ``seif gov memo classify <memo> --format json``."""
        cli = get_runner(runner or self._runner)
        args = ["gov", "memo", "classify", self.memo, "--format", "json"]
        ws_arg = resolve_workspace_arg(self.workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        result = cli.run(args, check=False)
        text = result.stdout.strip()
        if text.startswith("{"):
            try:
                payload = json.loads(text)
                if isinstance(payload, dict):
                    return payload
            except ValueError:
                pass
        diags = extract_diagnostics(result.stdout, result.stderr)
        raise SeifCommandError(
            f"seif gov memo classify falhou ({result.returncode}): {'; '.join(diags)}",
            argv=result.argv,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            diagnostics=diags,
        )


@dataclass(frozen=True)
class DecisionProposal:
    """Result of ``RatificationCycle.propose()``."""

    decision_id: str
    title: str
    status: str
    path: Path | None
    ratify_command: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class DecisionStatus:
    """Observed decision status from CLI."""

    decision_id: str
    status: str
    ready_to_apply: bool
    ratify_command: str | None = None
    detail: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


class RatificationCycle:
    """Governed asset ratification lifecycle backed by ``seif`` CLI verbs.

    Notice: ``ratify()`` is intentionally absent. Owner ratification must happen
    outside any agent session; call ``ratify_command()`` to display the command.
    """

    target: Any = Asset
    approver: str = "owner"

    def __init__(
        self,
        target: Any | None = None,
        *,
        workspace: Any = None,
        workspace_id: str | None = None,
        decision_id: str | None = None,
        decision_path: str | Path | None = None,
        approver: str | None = None,
        runner: SeifRunner | None = None,
    ) -> None:
        resolved_target = target if target is not None else type(self).target
        self.target = resolved_target
        if workspace is None and hasattr(resolved_target, "workspace"):
            workspace = resolved_target.workspace
        if workspace_id is None and hasattr(resolved_target, "workspace_id"):
            workspace_id = resolved_target.workspace_id
        if workspace_id is None and hasattr(workspace, "workspace_id"):
            workspace_id = workspace.workspace_id
        self.workspace = workspace
        self.workspace_id = workspace_id
        self.decision_id = decision_id
        self.decision_path = Path(decision_path) if decision_path is not None else None
        self.approver = approver or type(self).approver
        self.runner = runner

    def ratify_command(self, author: str | None = None) -> str:
        """Return the owner-only terminal command to ratify the pending decision."""
        dec = self.decision_id or "<decision-id>"
        owner = author or f"<{self.approver}>"
        parts = ["seif", "gov", "decision", "ratify", dec, "--author", owner]
        ws_arg = resolve_workspace_arg(self.workspace)
        if ws_arg is not None:
            parts.extend(["--workspace", ws_arg])
        return " ".join(parts)

    def _resolve_asset(self, asset: Asset | None) -> Asset:
        candidate = asset if asset is not None else self.target
        if isinstance(candidate, Asset):
            return candidate
        raise ValueError(
            "RatificationCycle.grant exige uma instância de Asset (retornada por Asset.absorb)"
        )

    def _resolve_workspace_id(self, asset: Asset, explicit_ws_id: str | None) -> str:
        for candidate in (explicit_ws_id, self.workspace_id, asset.workspace_id):
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        ws_dir = resolve_workspace_dir(self.workspace)
        if ws_dir is not None:
            from langchain_seif.seif_editor.project import Project

            return Project.open(ws_dir, runner=self.runner).workspace_id
        raise ValueError("workspace_id não resolvido para asset_activation")

    def _resolve_decision_target(self, decision_path: str | Path | None) -> str:
        if decision_path is not None:
            return str(decision_path)
        if self.decision_path is not None:
            return str(self.decision_path)
        if self.decision_id:
            ws_dir = resolve_workspace_dir(self.workspace)
            if ws_dir is not None:
                return str(ws_dir / ".seif" / "modules" / "decisions" / f"{self.decision_id}.seif")
            return self.decision_id
        raise ValueError("Nenhuma decisão proposta ou associada a este RatificationCycle")

    def propose(
        self,
        title: str,
        rationale: str,
        proposed_by: str,
        *,
        slug: str | None = None,
        alternative: str | list[str] | None = None,
        alternatives_none: str | None = None,
        evidence_ref: str | list[str] | None = None,
        classification: str = "INTERNAL",
        dry_run: bool = False,
    ) -> DecisionProposal:
        """Create a ``SEIF-DECISION-v1`` DRAFT via ``seif gov decision create``."""
        cli = get_runner(self.runner)
        dec_slug = slug or _slugify(title)
        args = [
            "gov",
            "decision",
            "create",
            dec_slug,
            "--title",
            title,
            "--rationale",
            rationale,
            "--proposed-by",
            proposed_by,
            "--classification",
            classification,
        ]
        if alternative is not None:
            alts = [alternative] if isinstance(alternative, str) else list(alternative)
            for alt in alts:
                args.extend(["--alternative", alt])
        else:
            args.extend(
                [
                    "--alternatives-none",
                    alternatives_none or "Nenhuma alternativa alternativa declarada",
                ]
            )
        if evidence_ref is not None:
            refs = [evidence_ref] if isinstance(evidence_ref, str) else list(evidence_ref)
        elif isinstance(self.target, Asset):
            refs = [f"doc:{self.target.item}"]
        else:
            refs = ["doc:proposal"]
        for ref in refs:
            args.extend(["--evidence-ref", ref])

        ws_arg = resolve_workspace_arg(self.workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        if dry_run:
            args.append("--dry-run")

        result = cli.run(args)
        parsed = _parse_decision_create_output(
            result.stdout, fallback_slug=dec_slug, fallback_title=title
        )
        decision_id = str(parsed.get("module_id") or parsed.get("decision_id") or dec_slug)
        raw_path = parsed.get("path")
        path = Path(raw_path) if isinstance(raw_path, str) and raw_path else None
        if not dry_run:
            self.decision_id = decision_id
            self.decision_path = path
        return DecisionProposal(
            decision_id=decision_id,
            title=str(parsed.get("title") or title),
            status=str(parsed.get("status") or "DRAFT"),
            path=path,
            ratify_command=self.ratify_command(),
            raw=parsed,
        )

    def grant(
        self,
        environment: str = "live",
        label: str = "production",
        *,
        action: str = "promote",
        amendment_id: str = "amend-001-grant",
        dependencies: list[dict[str, Any]] | None = None,
        asset: Asset | None = None,
        workspace_id: str | None = None,
        decision_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Append an ``asset_activation`` amendment via ``seif gov amend``."""
        cli = get_runner(self.runner)
        target_asset = self._resolve_asset(asset)
        ws_id = self._resolve_workspace_id(target_asset, workspace_id)
        target_file = self._resolve_decision_target(decision_path)
        entry = {
            "asset_activation": {
                "action": action,
                "scope": {
                    "workspace_id": ws_id,
                    "asset_id": target_asset.item,
                    "version_digest": target_asset.version_digest,
                    "dependencies": list(dependencies or []),
                    "environment": environment,
                    "label": label,
                },
            }
        }
        # ``seif gov amend`` rejects ``--workspace`` ("unknown flag"); the target
        # path is already absolute inside the workspace's .seif/, so it is the scope.
        result = cli.run(
            [
                "gov",
                "amend",
                target_file,
                "--id",
                amendment_id,
                "--entry",
                json.dumps(entry, ensure_ascii=False),
                "--json",
            ]
        )
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif gov amend devolveu resposta não-objeto",
                argv=result.argv,
                stdout=result.stdout,
            )
        return payload

    def status(self) -> DecisionStatus:
        """Inspect decision status via ``seif gov decision apply --dry-run --json``."""
        if not self.decision_id:
            raise ValueError("Nenhuma decisão proposta ou associada a este RatificationCycle")
        cli = get_runner(self.runner)
        args = ["gov", "decision", "apply", self.decision_id, "--dry-run", "--json"]
        ws_arg = resolve_workspace_arg(self.workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        result = cli.run(args, check=False)
        if result.returncode == 0:
            payload: dict[str, Any] = {}
            text = result.stdout.strip()
            if text.startswith("{"):
                loaded = json.loads(text)
                if isinstance(loaded, dict):
                    payload = loaded
            dec_status = str(payload.get("status") or "RATIFIED")
            ready = dec_status == "RATIFIED"
            return DecisionStatus(
                decision_id=self.decision_id,
                status=dec_status,
                ready_to_apply=ready,
                ratify_command=None if ready else self.ratify_command(),
                raw=payload,
            )

        combined = "\n".join(part for part in (result.stderr, result.stdout) if part).strip()
        match = _STATUS_IN_ERROR_RE.search(combined)
        if match:
            found_status = match.group(1)
            return DecisionStatus(
                decision_id=self.decision_id,
                status=found_status,
                ready_to_apply=False,
                ratify_command=self.ratify_command(),
                detail=combined,
            )

        diags = extract_diagnostics(result.stdout, result.stderr)
        detail = "; ".join(diags) if diags else f"exit code {result.returncode}"
        raise SeifCommandError(
            f"Falha ao consultar status de '{self.decision_id}': {detail}",
            argv=result.argv,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            diagnostics=diags,
        )

    def apply(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Apply ratified asset activations via ``seif gov decision apply``."""
        if not self.decision_id:
            raise ValueError("Nenhuma decisão proposta ou associada a este RatificationCycle")
        cli = get_runner(self.runner)
        args = ["gov", "decision", "apply", self.decision_id, "--json"]
        if dry_run:
            args.append("--dry-run")
        ws_arg = resolve_workspace_arg(self.workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        result = cli.run(args)
        text = result.stdout.strip()
        if text.startswith("{"):
            payload = result.json()
            if isinstance(payload, dict):
                return payload
        return {"ok": True, "decision_id": self.decision_id, "stdout": text}

    def promote(
        self,
        *,
        dry_run: bool = False,
        remote: str | None = None,
        engine_url: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Promote workspace store state to the engine via ``seif push``."""
        cli = get_runner(self.runner)
        args = ["push", "--json"]
        ws_dir = resolve_workspace_dir(self.workspace)
        if ws_dir is not None:
            args.extend(["--root", str(ws_dir)])
        ws_id = workspace_id or self.workspace_id
        if ws_id:
            args.extend(["--workspace-id", ws_id])
        if remote is not None:
            args.extend(["--remote", remote])
        if engine_url is not None:
            args.extend(["--engine-url", engine_url])
        if dry_run:
            args.append("--dry-run")
        result = cli.run(args)
        text = result.stdout.strip()
        if text.startswith("{"):
            payload = result.json()
            if isinstance(payload, dict):
                return payload
        return {"ok": True, "stdout": text}


class MemoRatification(RatificationCycle):
    """Example subclass retargeting ``RatificationCycle`` to ``DesignMemo`` (memo §4).

    Uses ``seif gov decision create --from-memo`` where the CLI already supports
    memos, and raises ``MissingCliVerbError`` without workarounds where CLI verbs
    (such as memo ``grant`` or memo ``apply``) are still absent (memo §6).
    """

    target: Any = DesignMemo
    approver: str = "owner"

    def _resolve_memo(self, memo: DesignMemo | None = None) -> DesignMemo:
        candidate = memo if memo is not None else self.target
        if isinstance(candidate, DesignMemo):
            return candidate
        raise ValueError(
            "MemoRatification exige uma instância de DesignMemo (ex.: DesignMemo.create(...))"
        )

    def ratify_command(self, author: str | None = None) -> str:
        """Return the owner-only terminal command to ratify the target memo."""
        if isinstance(self.target, DesignMemo):
            owner = author or f"<{self.approver}>"
            parts = [
                "seif",
                "gov",
                "memo",
                "ratify",
                self.target.memo,
                "--proposed-by",
                owner,
            ]
            ws_arg = resolve_workspace_arg(self.workspace)
            if ws_arg is not None:
                parts.extend(["--workspace", ws_arg])
            return " ".join(parts)
        return super().ratify_command(author=author)

    def propose(
        self,
        title: str = "",
        rationale: str = "",
        proposed_by: str = "",
        *,
        slug: str | None = None,
        alternative: str | list[str] | None = None,
        alternatives_none: str | None = None,
        evidence_ref: str | list[str] | None = None,
        classification: str = "INTERNAL",
        dry_run: bool = False,
        allow_non_ratified: bool = False,
        memo: DesignMemo | None = None,
    ) -> DecisionProposal:
        """Derive a decision from a ``DesignMemo`` via ``seif gov decision create --from-memo``."""
        if not proposed_by.strip():
            raise ValueError("proposed_by é obrigatório para derivar decisão de memo")
        cli = get_runner(self.runner)
        target_memo = self._resolve_memo(memo)
        memo_ref = str(target_memo.file) if target_memo.file is not None else target_memo.memo
        args = [
            "gov",
            "decision",
            "create",
            "--from-memo",
            memo_ref,
            "--proposed-by",
            proposed_by,
            "--classification",
            classification,
        ]
        if rationale:
            args.extend(["--rationale", rationale])
        if alternative is not None:
            alts = [alternative] if isinstance(alternative, str) else list(alternative)
            for alt in alts:
                args.extend(["--alternative", alt])
        else:
            args.extend(
                [
                    "--alternatives-none",
                    alternatives_none or "Nenhuma alternativa alternativa declarada",
                ]
            )
        if evidence_ref is not None:
            refs = [evidence_ref] if isinstance(evidence_ref, str) else list(evidence_ref)
            for ref in refs:
                args.extend(["--evidence-ref", ref])
        if allow_non_ratified:
            args.append("--allow-non-ratified")
        ws_arg = resolve_workspace_arg(self.workspace)
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        if dry_run:
            args.append("--dry-run")

        result = cli.run(args)
        parsed = _parse_decision_create_output(
            result.stdout,
            fallback_slug=slug or target_memo.memo,
            fallback_title=title or target_memo.memo,
        )
        decision_id = str(parsed.get("module_id") or parsed.get("decision_id") or target_memo.memo)
        raw_path = parsed.get("path")
        path = Path(raw_path) if isinstance(raw_path, str) and raw_path else None
        if not dry_run:
            self.decision_id = decision_id
            self.decision_path = path
        return DecisionProposal(
            decision_id=decision_id,
            title=str(parsed.get("title") or title or target_memo.memo),
            status=str(parsed.get("status") or "DRAFT"),
            path=path,
            ratify_command=self.ratify_command(),
            raw=parsed,
        )

    def grant(
        self,
        environment: str = "live",
        label: str = "production",
        *,
        action: str = "promote",
        amendment_id: str = "amend-001-grant",
        dependencies: list[dict[str, Any]] | None = None,
        asset: Asset | None = None,
        workspace_id: str | None = None,
        decision_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Fail explicitly because ``seif-cli`` has no memo grant/activation verb yet."""
        raise MissingCliVerbError(
            "verbo faltante: seif-cli não possui verbo/emenda de grant para DesignMemo "
            "(memo §6 — abrir verbo em vez de contornar)"
        )

    def status(self) -> DecisionStatus:
        """Check decision status if derived, otherwise classify memo via CLI."""
        if self.decision_id:
            return super().status()
        target_memo = self._resolve_memo()
        classified = target_memo.classify(runner=self.runner)
        decision_required = bool(classified.get("decision_required"))
        return DecisionStatus(
            decision_id=target_memo.memo,
            status="DECISION_REQUIRED" if decision_required else "PROPOSAL",
            ready_to_apply=False,
            ratify_command=self.ratify_command(),
            raw=classified,
        )

    def apply(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Fail explicitly because ``seif-cli`` has no memo apply verb yet."""
        raise MissingCliVerbError(
            "verbo faltante: seif-cli não possui verbo de apply para DesignMemo "
            "(memo §6 — apenas 'gov memo ratify' altera o nó de coerência)"
        )


_CONFIG_ASSET_KINDS = frozenset({"context-policy", "extension-schema"})
_TERMINAL_DECISION_STATUSES = frozenset({"WITHDRAWN", "REJECTED", "SUPERSEDED"})


@dataclass(frozen=True)
class AssetPromotionRequest:
    """Declarative request for promoting an asset to a governed environment."""

    workspace: Any
    asset_id: str
    source_path: Path | None = None
    kind: str = "skill"
    version: str = "1.0.0"
    from_source: str = "agent-skills"
    environment: str = "live"
    label: str = "production"
    proposed_by: str = "editor"
    title: str | None = None
    rationale: str | None = None
    decision_id: str | None = None
    version_digest: str | None = None
    dependencies: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class AssetPromotionResult:
    """Outcome of ``promote_asset``: ``awaiting_owner_approval`` or ``promoted``."""

    status: Literal["awaiting_owner_approval", "promoted"]
    asset_id: str
    version_digest: str
    decision_id: str
    environment: str
    label: str = "production"
    approval_assurance: str = ""
    approval_command: str | None = None
    consequences: tuple[str, ...] = ()
    evidence: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


def _validate_asset_content(target: Path, *, asset_id: str, kind: str) -> None:
    if not target.exists():
        raise ValueError(f"Asset source_path não encontrado: {target}")
    if not target.is_file():
        return
    raw_text = target.read_text(encoding="utf-8")
    if not raw_text.strip():
        raise ValueError(f"Conteúdo do asset '{asset_id}' está vazio: {target}")
    if kind in _CONFIG_ASSET_KINDS or target.suffix.lower() == ".json":
        try:
            parsed = json.loads(raw_text)
        except ValueError as exc:
            raise ValueError(f"Conteúdo JSON inválido para asset '{asset_id}': {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"Asset '{asset_id}' deve ser um objeto JSON: {target}")


def _admit_config_asset(
    target: Path,
    *,
    workspace: Any,
    asset_id: str,
    kind: str,
    version: str,
    promote: bool = False,
    decision_id: str | None = None,
    environment: str = "live",
    runner: SeifRunner | None = None,
) -> dict[str, Any]:
    cli = get_runner(runner)
    args = [
        "config",
        "admit-asset",
        "--kind",
        kind,
        "--id",
        asset_id,
        "--version",
        version,
        "--file",
        str(target),
        "--json",
    ]
    if promote:
        if not decision_id:
            raise ValueError("decision_id é obrigatório quando promote=True")
        args.extend(["--promote", "--decision", decision_id, "--environment", environment])
    ws_dir = resolve_workspace_dir(workspace)
    result = cli.run(args, cwd=ws_dir)
    payload = result.json()
    if not isinstance(payload, dict):
        raise SeifCommandError(
            "seif config admit-asset devolveu resposta não-objeto",
            argv=result.argv,
            stdout=result.stdout,
        )
    return payload


def _resolve_asset_for_promotion(
    *,
    workspace: Any,
    asset_id: str,
    source_path: str | Path | None,
    asset: Asset | None,
    kind: str,
    version: str,
    from_source: str,
    version_digest: str | None,
    runner: SeifRunner | None,
) -> Asset:
    if source_path is not None:
        target = Path(source_path)
        _validate_asset_content(target, asset_id=asset_id, kind=kind)
        if kind in _CONFIG_ASSET_KINDS:
            payload = _admit_config_asset(
                target,
                workspace=workspace,
                asset_id=asset_id,
                kind=kind,
                version=version,
                runner=runner,
            )
            digest = str(payload.get("digest") or payload.get("version_digest") or "").strip()
            if not digest:
                raise SeifCommandError(
                    "seif config admit-asset não retornou 'digest'",
                    stdout=json.dumps(payload),
                )
            return Asset(
                item=asset_id,
                version_digest=digest,
                source_path=target,
                workspace=workspace,
                raw=payload,
            )
        return Asset.absorb(
            target,
            from_source=from_source,
            workspace=workspace,
            item=asset_id,
            runner=runner,
        )
    if asset is not None:
        return asset
    if version_digest and version_digest.strip():
        return Asset(item=asset_id, version_digest=version_digest.strip(), workspace=workspace)
    raise ValueError("promote_asset exige source_path, asset ou version_digest")


def _find_existing_decision(
    workspace: Any,
    *,
    slug_suffix: str,
    asset_id: str,
    version_digest: str,
    environment: str,
    label: str,
) -> tuple[str, Path] | None:
    ws_dir = resolve_workspace_dir(workspace)
    if ws_dir is None:
        return None
    decisions_dir = ws_dir / ".seif" / "modules" / "decisions"
    if not decisions_dir.is_dir():
        return None

    for path in sorted(decisions_dir.glob("*.seif"), reverse=True):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        mod_id = path.stem
        dec_status = ""
        if text.lstrip().startswith("{"):
            try:
                data = json.loads(text)
            except ValueError:
                data = None
            if isinstance(data, dict):
                mod_id = str(data.get("module_id") or mod_id)
                dec_status = str(data.get("status") or "").upper()
        else:
            for line in text.splitlines():
                if line.startswith("module_id:"):
                    mod_id = line.split(":", 1)[1].strip().strip("\"'")
                elif line.startswith("status:"):
                    dec_status = line.split(":", 1)[1].strip().strip("\"'").upper()
        if dec_status in _TERMINAL_DECISION_STATUSES:
            continue
        has_matching_grant = (
            asset_id in text
            and version_digest in text
            and environment in text
            and label in text
        )
        if has_matching_grant or mod_id.endswith(f"-{slug_suffix}") or mod_id == slug_suffix:
            return mod_id, path
    return None


def _has_matching_grant(
    grants: Any,
    *,
    asset_id: str,
    version_digest: str,
    environment: str,
    label: str,
) -> bool:
    if not isinstance(grants, list):
        return False
    for grant in grants:
        if not isinstance(grant, dict):
            continue
        scope = grant.get("scope") if isinstance(grant.get("scope"), dict) else {}
        g_asset = grant.get("asset_id") or scope.get("asset_id")
        g_digest = grant.get("version_digest") or scope.get("version_digest")
        g_env = grant.get("environment") or scope.get("environment")
        g_label = grant.get("label") or scope.get("label")
        if (
            g_asset == asset_id
            and g_digest == version_digest
            and (not g_env or g_env == environment)
            and (not g_label or g_label == label)
        ):
            return True
    return False


def _inspect_decision_status(cycle: RatificationCycle, *, runner: SeifRunner | None) -> dict[str, Any]:
    if not cycle.decision_id:
        raise ValueError("Nenhuma decisão associada ao ciclo de ratificação")
    cli = get_runner(runner or cycle.runner)
    args = ["gov", "decision", "status", cycle.decision_id, "--json"]
    ws_arg = resolve_workspace_arg(cycle.workspace)
    if ws_arg is not None:
        args.extend(["--workspace", ws_arg])
    result = cli.run(args, check=False)
    text = result.stdout.strip()
    if result.returncode == 0 and text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict) and "status" in payload:
                return payload
        except ValueError:
            pass
    fallback = cycle.status()
    payload = dict(fallback.raw)
    payload.setdefault("decision_id", fallback.decision_id)
    payload.setdefault("status", fallback.status)
    payload.setdefault("ready_to_apply", fallback.ready_to_apply)
    return payload


def promote_asset(
    workspace: Any,
    asset_id: str,
    *,
    source_path: str | Path | None = None,
    asset: Asset | None = None,
    kind: str = "skill",
    version: str = "1.0.0",
    from_source: str = "agent-skills",
    environment: str = "live",
    label: str = "production",
    proposed_by: str = "editor",
    title: str | None = None,
    rationale: str | None = None,
    decision_id: str | None = None,
    version_digest: str | None = None,
    dependencies: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
    runner: SeifRunner | None = None,
) -> AssetPromotionResult:
    """High-level governed asset promotion backed by canonical ``seif`` CLI verbs.

    1. Resolves/admits the asset version & digest via ``seif config admit-asset``
       or ``seif gov absorb`` and validates content.
    2. Idempotently creates or reuses a ``DRAFT`` decision + ``asset_activation``
       amendment (humans never author JSON or digests).
    3. If ``approval_assurance != "signed"``, returns ``awaiting_owner_approval``
       with ``approval_command`` (``seif gov decision approve <decision_id>``).
    4. If already signed, applies the promotion via ``seif gov decision apply``
       (or ``seif config admit-asset --promote --decision ...``) and returns ``promoted``.
    """
    if not asset_id or not asset_id.strip():
        raise ValueError("asset_id é obrigatório para promote_asset")
    clean_asset_id = asset_id.strip()

    resolved_asset = _resolve_asset_for_promotion(
        workspace=workspace,
        asset_id=clean_asset_id,
        source_path=source_path,
        asset=asset,
        kind=kind,
        version=version,
        from_source=from_source,
        version_digest=version_digest,
        runner=runner,
    )

    dec_slug = f"promote-{_slugify(clean_asset_id)}-{_slugify(environment)}"
    cycle = RatificationCycle(
        resolved_asset,
        workspace=workspace,
        decision_id=decision_id,
        runner=runner,
    )

    reused = False
    if cycle.decision_id is None:
        existing = _find_existing_decision(
            workspace,
            slug_suffix=dec_slug,
            asset_id=clean_asset_id,
            version_digest=resolved_asset.version_digest,
            environment=environment,
            label=label,
        )
        if existing is not None:
            cycle.decision_id, cycle.decision_path = existing
            reused = True

    dep_list = list(dependencies or ())
    if cycle.decision_id is None:
        cycle.propose(
            title=title or f"Promote {clean_asset_id} to {environment}",
            rationale=rationale
            or f"Promote {clean_asset_id} ({resolved_asset.version_digest}) to {environment}/{label}",
            proposed_by=proposed_by,
            slug=dec_slug,
            evidence_ref=f"doc:{clean_asset_id}",
        )
        cycle.grant(environment=environment, label=label, action="promote", dependencies=dep_list)

    status_payload = _inspect_decision_status(cycle, runner=runner)
    dec_status = str(status_payload.get("status") or "DRAFT")
    if reused and dec_status == "DRAFT":
        grants = status_payload.get("grants")
        if isinstance(grants, list) and not _has_matching_grant(
            grants,
            asset_id=clean_asset_id,
            version_digest=resolved_asset.version_digest,
            environment=environment,
            label=label,
        ):
            cycle.grant(environment=environment, label=label, action="promote", dependencies=dep_list)
            status_payload = _inspect_decision_status(cycle, runner=runner)
            dec_status = str(status_payload.get("status") or dec_status)

    approval_assurance = str(status_payload.get("approval_assurance") or "").strip()
    assert cycle.decision_id is not None
    consequences = (
        f"Ativa '{clean_asset_id}' ({resolved_asset.version_digest}) no ambiente '{environment}' (label '{label}')",
        f"Decisão '{cycle.decision_id}' será aplicada no store governado do workspace",
    )

    if approval_assurance != "signed":
        return AssetPromotionResult(
            status="awaiting_owner_approval",
            asset_id=clean_asset_id,
            version_digest=resolved_asset.version_digest,
            decision_id=cycle.decision_id,
            environment=environment,
            label=label,
            approval_assurance=approval_assurance,
            approval_command=f"seif gov decision approve {cycle.decision_id}",
            consequences=consequences,
            evidence={
                "decision_status": dec_status,
                "approval_assurance": approval_assurance,
                "reused_decision": reused,
            },
            raw=status_payload,
        )

    if kind in _CONFIG_ASSET_KINDS and resolved_asset.source_path is not None:
        apply_payload = _admit_config_asset(
            resolved_asset.source_path,
            workspace=workspace,
            asset_id=clean_asset_id,
            kind=kind,
            version=version,
            promote=True,
            decision_id=cycle.decision_id,
            environment=environment,
            runner=runner,
        )
    else:
        apply_payload = cycle.apply()

    return AssetPromotionResult(
        status="promoted",
        asset_id=clean_asset_id,
        version_digest=resolved_asset.version_digest,
        decision_id=cycle.decision_id,
        environment=environment,
        label=label,
        approval_assurance="signed",
        approval_command=None,
        consequences=consequences,
        evidence={
            "decision_id": cycle.decision_id,
            "decision_status": dec_status,
            "approval_assurance": "signed",
            "version_digest": resolved_asset.version_digest,
            "environment": environment,
            "label": label,
            "apply_result": apply_payload,
        },
        raw=apply_payload,
    )
