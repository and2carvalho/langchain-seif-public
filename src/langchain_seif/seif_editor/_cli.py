"""Subprocess runner and shared error types for ``seif_editor`` (INV-CLI-DISCIPLINE)."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from langchain_seif.config import ambiente_seif, get_settings

DEFAULT_TIMEOUT_S = 15.0

# Only these names are copied from the parent process into the ``seif`` child.
# ``SEIF_HOME`` is forwarded by ``ambiente_seif`` when the caller sets it; the
# remaining ``SEIF_*`` identity/credential variables of a parent agent session
# (SEIF_DIR, SEIF_WORKSPACE_ROOT, SEIF_ROLE, SEIF_SESSION_ID, SEIF_EXECUTOR_ID,
# SEIF_START_SESSION_ID, tokens, signing keys) are deliberately NOT forwarded:
# inheriting them would let ``seif`` resolve the host's ``.seif/`` or act under
# the parent session's identity.
_PASSTHROUGH_SEIF_ENV = ("FAKE_SEIF_LOG",)

# Names that a caller may never inject through ``env_extra``.
_FORBIDDEN_ENV_EXTRA = frozenset(
    {
        "SEIF_DIR",
        "SEIF_WORKSPACE_ROOT",
        "SEIF_WORKSPACE",
        "SEIF_SYNC_TOKEN",
        "SEIF_ENGINE_TOKEN",
        "SEIF_SIGNING_KEY",
        "SEIF_OWNER_CHALLENGE",
        "SEIF_ROLE",
        "SEIF_EXECUTOR_ID",
        "SEIF_SESSION_ID",
        "SEIF_START_SESSION_ID",
    }
)


class SeifEditorError(RuntimeError):
    """Base error for ``seif_editor`` operations."""


class SeifCommandError(SeifEditorError):
    """Raised when a ``seif`` CLI invocation fails or returns invalid output."""

    def __init__(
        self,
        message: str,
        *,
        argv: list[str] | tuple[str, ...] = (),
        returncode: int | None = None,
        stdout: str = "",
        stderr: str = "",
        diagnostics: list[str] | None = None,
    ) -> None:
        self.argv = list(argv)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.diagnostics = list(diagnostics or ())
        super().__init__(message)


class BootValidationError(SeifCommandError):
    """Raised when ``seif boot validate`` or manifest validation rejects configuration."""


class MissingCliVerbError(SeifEditorError, NotImplementedError):
    """Raised when a required ``seif`` CLI verb does not exist yet (memo §6)."""


@dataclass(frozen=True)
class CliResult:
    """Raw result of a ``seif`` CLI invocation."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    def json(self) -> Any:
        """Parse stdout as JSON, raising ``SeifCommandError`` on malformed payloads."""
        text = self.stdout.strip()
        if not text:
            raise SeifCommandError(
                f"seif {' '.join(self.argv[1:3])} devolveu saída vazia quando JSON era esperado",
                argv=self.argv,
                returncode=self.returncode,
                stdout=self.stdout,
                stderr=self.stderr,
            )
        try:
            return json.loads(text)
        except ValueError as exc:
            raise SeifCommandError(
                f"seif {' '.join(self.argv[1:3])} não devolveu JSON válido: {exc}",
                argv=self.argv,
                returncode=self.returncode,
                stdout=self.stdout,
                stderr=self.stderr,
            ) from exc


class SeifRunner(Protocol):
    """Protocol for running ``seif`` CLI subcommands."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult: ...


def extract_diagnostics(stdout: str, stderr: str) -> list[str]:
    """Extract readable diagnostic lines from CLI stdout/stderr (JSON or plain text)."""
    diagnostics: list[str] = []
    for stream in (stderr, stdout):
        stripped = stream.strip()
        if not stripped:
            continue
        if stripped.startswith(("{", "[")):
            try:
                payload = json.loads(stripped)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                if isinstance(payload.get("diagnostics"), list):
                    diagnostics.extend(str(item) for item in payload["diagnostics"])
                elif isinstance(payload.get("errors"), list):
                    diagnostics.extend(str(item) for item in payload["errors"])
                elif isinstance(payload.get("error"), dict):
                    err = payload["error"]
                    code = err.get("code", "")
                    msg = err.get("message", "")
                    diagnostics.append(f"{code}: {msg}".strip(": "))
                elif payload.get("error"):
                    diagnostics.append(str(payload["error"]))
                elif payload.get("message"):
                    diagnostics.append(str(payload["message"]))
                if diagnostics:
                    continue
        diagnostics.extend(line.strip() for line in stripped.splitlines() if line.strip())
    return diagnostics


class SubprocessSeifRunner:
    """Default ``SeifRunner`` executing ``seif`` via ``subprocess.run(..., shell=False)``."""

    def __init__(self, seif_bin: str | None = None) -> None:
        self._seif_bin = seif_bin

    def _binary(self) -> str:
        if self._seif_bin:
            return self._seif_bin
        env_bin = os.environ.get("SEIF_BIN")
        if env_bin:
            return env_bin
        return get_settings().SEIF_BIN

    def _build_env(self, env_extra: dict[str, str] | None = None) -> dict[str, str]:
        env = ambiente_seif()
        for key in _PASSTHROUGH_SEIF_ENV:
            value = os.environ.get(key)
            if value:
                env[key] = value
        if env_extra:
            refused = sorted(k for k in env_extra if k in _FORBIDDEN_ENV_EXTRA)
            if refused:
                raise SeifEditorError(
                    f"env_extra não pode definir variáveis de identidade/credencial: {refused}"
                )
            env.update(env_extra)
        return env

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult:
        """Execute ``seif <args>`` without shell and return a ``CliResult``."""
        binary = self._binary()
        argv = [binary, *args]
        try:
            proc = subprocess.run(
                argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=self._build_env(env_extra),
                cwd=cwd,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SeifCommandError(
                f"Falha ao executar '{' '.join(argv[:3])}': {exc}",
                argv=argv,
            ) from exc

        result = CliResult(
            argv=tuple(argv),
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
        )
        if check and proc.returncode != 0:
            diags = extract_diagnostics(result.stdout, result.stderr)
            detail = "; ".join(diags[:5]) if diags else f"exit code {proc.returncode}"
            raise SeifCommandError(
                f"Comando '{' '.join(argv[:4])}' falhou ({proc.returncode}): {detail}",
                argv=argv,
                returncode=proc.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                diagnostics=diags,
            )
        return result


_DEFAULT_RUNNER = SubprocessSeifRunner()


def get_runner(runner: SeifRunner | None = None) -> SeifRunner:
    """Return an explicit runner or the default subprocess runner."""
    return runner if runner is not None else _DEFAULT_RUNNER


def resolve_workspace_arg(workspace: Any) -> str | None:
    """Convert a ``Project``, ``Path``, or ``str`` into a CLI ``--workspace`` value."""
    if workspace is None:
        return None
    if isinstance(workspace, Path):
        return str(workspace)
    if hasattr(workspace, "workspace_id") and hasattr(workspace, "root"):
        root = workspace.root
        if root is not None:
            return str(root)
    value = str(workspace).strip()
    return value or None


def resolve_workspace_dir(workspace: Any) -> Path | None:
    """Return a filesystem ``Path`` if ``workspace`` refers to a local directory."""
    if workspace is None:
        return None
    if isinstance(workspace, Path):
        return workspace
    if hasattr(workspace, "workspace_id") and isinstance(getattr(workspace, "root", None), Path):
        return workspace.root
    if isinstance(workspace, str):
        candidate = Path(workspace)
        if candidate.is_dir() or (
            not workspace.startswith("ws_") and ("/" in workspace or workspace in {".", ".."})
        ):
            return candidate
    return None
