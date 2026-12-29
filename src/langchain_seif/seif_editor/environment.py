"""Declarative environment object model backed by ``seifrt`` and ``seif config`` (INV-CLI-DISCIPLINE)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Protocol

from langchain_seif.config import ambiente_seif
from langchain_seif.seif_editor._cli import (
    DEFAULT_TIMEOUT_S,
    CliResult,
    SeifCommandError,
    SeifEditorError,
    SeifRunner,
    extract_diagnostics,
    get_runner,
    resolve_workspace_dir,
)

PROJECT_SCHEMA = "SEIF-PROJECT-v1"
PlayState = Literal["idle", "playing", "stopped"]


class EnvironmentValidationError(SeifCommandError):
    """Raised when ``seif-project.json`` or ``seifrt validate`` rejects an environment."""


class SeifrtRunner(Protocol):
    """Protocol for running ``seifrt`` CLI subcommands."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult: ...


class ComposeRunner(Protocol):
    """Protocol for running ``docker compose`` lifecycle commands (Play/Stop)."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> CliResult: ...


def _run_subprocess(
    argv: list[str],
    *,
    cwd: Path | None,
    check: bool,
    timeout_s: float,
    env: dict[str, str],
) -> CliResult:
    try:
        proc = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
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


class SubprocessSeifrtRunner:
    """Default ``SeifrtRunner`` executing ``seifrt`` via ``subprocess.run(..., shell=False)``."""

    def __init__(self, seifrt_bin: str | None = None) -> None:
        self._seifrt_bin = seifrt_bin

    def _binary(self) -> str:
        if self._seifrt_bin:
            return self._seifrt_bin
        return os.environ.get("SEIFRT_BIN") or "seifrt"

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult:
        """Execute ``seifrt <args>`` without shell and return a ``CliResult``."""
        env = ambiente_seif()
        if env_extra:
            env.update(env_extra)
        return _run_subprocess(
            [self._binary(), *args],
            cwd=cwd,
            check=check,
            timeout_s=timeout_s,
            env=env,
        )


class SubprocessComposeRunner:
    """Default ``ComposeRunner`` executing ``docker compose`` via ``subprocess.run(..., shell=False)``."""

    def __init__(self, docker_bin: str = "docker") -> None:
        self._docker_bin = docker_bin

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> CliResult:
        """Execute ``docker <args>`` without shell and return a ``CliResult``."""
        return _run_subprocess(
            [self._docker_bin, *args],
            cwd=cwd,
            check=check,
            timeout_s=timeout_s,
            env=ambiente_seif(),
        )


_DEFAULT_SEIFRT_RUNNER = SubprocessSeifrtRunner()
_DEFAULT_COMPOSE_RUNNER = SubprocessComposeRunner()


def get_seifrt_runner(runner: SeifrtRunner | None = None) -> SeifrtRunner:
    """Return an explicit ``SeifrtRunner`` or the default subprocess runner."""
    return runner if runner is not None else _DEFAULT_SEIFRT_RUNNER


def get_compose_runner(runner: ComposeRunner | None = None) -> ComposeRunner:
    """Return an explicit ``ComposeRunner`` or the default subprocess runner."""
    return runner if runner is not None else _DEFAULT_COMPOSE_RUNNER


def _freeze_mapping(data: Mapping[str, Any]) -> Mapping[str, Any]:
    frozen: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, Mapping):
            frozen[key] = _freeze_mapping(value)
        elif isinstance(value, list):
            frozen[key] = tuple(
                _freeze_mapping(item) if isinstance(item, Mapping) else item for item in value
            )
        else:
            frozen[key] = value
    return MappingProxyType(frozen)


@dataclass(frozen=True)
class VolumeSpec:
    """Read-only volume declaration extracted from ``SEIF-PROJECT-v1``."""

    name: str
    target: str
    kind: str = "volume"
    access: str = "read-write"
    read_only: bool = False

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> VolumeSpec:
        source = raw.get("source")
        if isinstance(source, Mapping):
            kind = str(source.get("kind") or "volume")
            name = str(source.get("name") or source.get("path") or "")
        else:
            kind = "volume"
            name = str(source or raw.get("name") or "")
        read_only_flag = bool(raw.get("read_only", False))
        access = str(raw.get("access") or ("read-only" if read_only_flag else "read-write"))
        return cls(
            name=name,
            target=str(raw.get("target") or ""),
            kind=kind,
            access=access,
            read_only=read_only_flag or access == "read-only",
        )


@dataclass(frozen=True)
class NetworkSpec:
    """Read-only network declaration extracted from ``SEIF-PROJECT-v1``."""

    mode: str = "private"
    name: str | None = None

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> NetworkSpec:
        if not raw:
            return cls()
        name = raw.get("name")
        return cls(
            mode=str(raw.get("mode") or "private"),
            name=str(name) if name is not None else None,
        )


@dataclass(frozen=True)
class ServiceSpec:
    """Read-only service declaration extracted from ``SEIF-PROJECT-v1``."""

    name: str
    role: str = ""
    placement: str = "container"
    components: tuple[str, ...] = ()
    image_reference: str | None = None
    image_pin_kind: str | None = None
    image_pin_value: str | None = None
    ports: tuple[Mapping[str, Any], ...] = ()
    volumes: tuple[VolumeSpec, ...] = ()
    depends_on: tuple[str, ...] = ()
    command: tuple[str, ...] = ()
    build_context: str | None = None
    dockerfile: str | None = None

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ServiceSpec:
        image = raw.get("image")
        image_ref: str | None = None
        pin_kind: str | None = None
        pin_value: str | None = None
        if isinstance(image, Mapping):
            image_ref = str(image["reference"]) if image.get("reference") is not None else None
            pin = image.get("pin")
            if isinstance(pin, Mapping):
                pin_kind = str(pin["kind"]) if pin.get("kind") is not None else None
                pin_value = str(pin["value"]) if pin.get("value") is not None else None
        elif isinstance(image, str):
            image_ref = image

        build = raw.get("build")
        build_context = str(build["context"]) if isinstance(build, Mapping) and build.get("context") is not None else None
        dockerfile = str(build["dockerfile"]) if isinstance(build, Mapping) and build.get("dockerfile") is not None else None

        ports = tuple(
            _freeze_mapping(p) for p in raw.get("ports", ()) if isinstance(p, Mapping)
        )
        volumes = tuple(
            VolumeSpec.from_dict(v) for v in raw.get("volumes", ()) if isinstance(v, Mapping)
        )
        return cls(
            name=str(raw.get("name") or ""),
            role=str(raw.get("role") or ""),
            placement=str(raw.get("placement") or "container"),
            components=tuple(str(c) for c in raw.get("components", ())),
            image_reference=image_ref,
            image_pin_kind=pin_kind,
            image_pin_value=pin_value,
            ports=ports,
            volumes=volumes,
            depends_on=tuple(str(d) for d in raw.get("depends_on", ())),
            command=tuple(str(c) for c in raw.get("command", ())),
            build_context=build_context,
            dockerfile=dockerfile,
        )


@dataclass(frozen=True)
class NodeProfile:
    """Read-only node/machine resource profile from ``SEIF-PROJECT-v1``."""

    name: str
    memory_budget: str | None = None
    host_ports: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
    resources: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))
    k8s: Mapping[str, Any] | None = None

    @classmethod
    def from_dict(cls, name: str, raw: Mapping[str, Any]) -> NodeProfile:
        host_ports_raw = raw.get("host_ports") or {}
        host_ports = MappingProxyType({str(k): int(v) for k, v in host_ports_raw.items()})
        resources_raw = raw.get("resources") or {}
        resources = MappingProxyType(
            {str(k): _freeze_mapping(v) for k, v in resources_raw.items() if isinstance(v, Mapping)}
        )
        k8s_raw = raw.get("k8s")
        k8s = _freeze_mapping(k8s_raw) if isinstance(k8s_raw, Mapping) else None
        budget = raw.get("memory_budget")
        return cls(
            name=name,
            memory_budget=str(budget) if budget is not None else None,
            host_ports=host_ports,
            resources=resources,
            k8s=k8s,
        )


@dataclass(frozen=True)
class ProjectTopology:
    """Read-only project topology loaded from ``seif-project.json`` (``SEIF-PROJECT-v1``)."""

    schema: str
    profile: str
    name: str
    slug: str
    purpose: str
    spec_path: Path
    network: NetworkSpec
    services: tuple[ServiceSpec, ...]
    volumes: tuple[VolumeSpec, ...]
    nodes: tuple[NodeProfile, ...]
    workspaces: tuple[Mapping[str, Any], ...] = ()
    raw: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}), repr=False)

    @classmethod
    def load(cls, path: str | Path) -> ProjectTopology:
        """Load a read-only ``ProjectTopology`` from ``seif-project.json`` without invoking external tools."""
        target = Path(path).expanduser().resolve()
        spec_path = target / "seif-project.json" if target.is_dir() else target
        if not spec_path.is_file():
            raise EnvironmentValidationError(
                f"Arquivo seif-project.json não encontrado em '{spec_path}'",
            )
        try:
            payload = json.loads(spec_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EnvironmentValidationError(
                f"Falha ao ler '{spec_path}': {exc}",
            ) from exc

        if not isinstance(payload, dict):
            raise EnvironmentValidationError(
                f"'{spec_path}' deve conter um objeto JSON",
            )
        schema = payload.get("schema")
        if schema != PROJECT_SCHEMA:
            raise EnvironmentValidationError(
                f"Schema inválido em '{spec_path}': esperado '{PROJECT_SCHEMA}', recebido {schema!r}",
            )

        project_meta = payload.get("project") if isinstance(payload.get("project"), Mapping) else {}
        runtime_meta = payload.get("runtime") if isinstance(payload.get("runtime"), Mapping) else {}

        services = tuple(
            ServiceSpec.from_dict(item)
            for item in runtime_meta.get("services", ())
            if isinstance(item, Mapping)
        )

        seen_volumes: dict[tuple[str, str, str], VolumeSpec] = {}
        for svc in services:
            for vol in svc.volumes:
                seen_volumes.setdefault((vol.kind, vol.name, vol.target), vol)

        profiles_raw = runtime_meta.get("resource_profiles")
        nodes: tuple[NodeProfile, ...] = ()
        if isinstance(profiles_raw, Mapping):
            nodes = tuple(
                NodeProfile.from_dict(str(node_name), node_cfg)
                for node_name, node_cfg in profiles_raw.items()
                if isinstance(node_cfg, Mapping)
            )

        workspaces = tuple(
            _freeze_mapping(ws)
            for ws in payload.get("workspaces", ())
            if isinstance(ws, Mapping)
        )

        return cls(
            schema=str(schema),
            profile=str(payload.get("profile") or "default"),
            name=str(project_meta.get("name") or spec_path.parent.name),
            slug=str(project_meta.get("slug") or spec_path.parent.name),
            purpose=str(project_meta.get("purpose") or ""),
            spec_path=spec_path,
            network=NetworkSpec.from_dict(
                runtime_meta.get("network") if isinstance(runtime_meta.get("network"), Mapping) else None
            ),
            services=services,
            volumes=tuple(seen_volumes.values()),
            nodes=nodes,
            workspaces=workspaces,
            raw=_freeze_mapping(payload),
        )

    def service(self, name: str) -> ServiceSpec:
        """Return a ``ServiceSpec`` by name or raise ``KeyError``."""
        for svc in self.services:
            if svc.name == name:
                return svc
        raise KeyError(f"Serviço '{name}' não encontrado em {self.spec_path}")

    def node(self, name: str) -> NodeProfile:
        """Return a ``NodeProfile`` by name or raise ``KeyError``."""
        for profile in self.nodes:
            if profile.name == name:
                return profile
        raise KeyError(f"Perfil de nó '{name}' não encontrado em {self.spec_path}")


@dataclass(frozen=True)
class ComposeRenderResult:
    """Result of ``seifrt render compose``."""

    spec_path: Path
    machine: str
    out_dir: Path
    compose_file: Path
    result: CliResult


@dataclass
class EnvironmentPlan:
    """Declarative environment plan delegating strictly to ``seifrt`` and ``seif config``.

    Instantiation performs no I/O, grants no authority, and invokes no CLI verbs.
    """

    topology: ProjectTopology
    machine: str
    workspace: Any = None
    _seif_runner: SeifRunner | None = field(default=None, repr=False, compare=False)
    _seifrt_runner: SeifrtRunner | None = field(default=None, repr=False, compare=False)

    def _workspace_dir(self) -> Path:
        resolved = resolve_workspace_dir(self.workspace)
        return resolved if resolved is not None else self.topology.spec_path.parent

    def validate(self) -> CliResult:
        """Validate ``seif-project.json`` via ``seifrt validate --spec <spec>``."""
        runner = get_seifrt_runner(self._seifrt_runner)
        try:
            return runner.run(
                ["validate", "--spec", str(self.topology.spec_path)],
                cwd=self._workspace_dir(),
            )
        except SeifCommandError as exc:
            raise EnvironmentValidationError(
                str(exc),
                argv=exc.argv,
                returncode=exc.returncode,
                stdout=exc.stdout,
                stderr=exc.stderr,
                diagnostics=exc.diagnostics,
            ) from exc

    def render_compose(self, out_dir: str | Path) -> ComposeRenderResult:
        """Render compose artifacts via ``seifrt render compose``."""
        runner = get_seifrt_runner(self._seifrt_runner)
        target_dir = Path(out_dir).expanduser().resolve()
        result = runner.run(
            [
                "render",
                "compose",
                "--spec",
                str(self.topology.spec_path),
                "--machine",
                self.machine,
                "--out",
                str(target_dir),
            ],
            cwd=self._workspace_dir(),
        )
        return ComposeRenderResult(
            spec_path=self.topology.spec_path,
            machine=self.machine,
            out_dir=target_dir,
            compose_file=target_dir / "compose.yaml",
            result=result,
        )

    def check_compose(self, out_dir: str | Path) -> CliResult:
        """Verify rendered compose artifacts via ``seifrt check compose``."""
        runner = get_seifrt_runner(self._seifrt_runner)
        target_dir = Path(out_dir).expanduser().resolve()
        return runner.run(
            [
                "check",
                "compose",
                "--spec",
                str(self.topology.spec_path),
                "--machine",
                self.machine,
                "--out",
                str(target_dir),
            ],
            cwd=self._workspace_dir(),
        )

    def build(self, *, service: str | None = None, push: bool = False) -> CliResult:
        """Build container images explicitly via ``seifrt build``."""
        runner = get_seifrt_runner(self._seifrt_runner)
        args = ["build", "--spec", str(self.topology.spec_path)]
        if service is not None:
            args.extend(["--service", service])
        if push:
            args.append("--push")
        return runner.run(args, cwd=self._workspace_dir())

    def resolve_assets(self, *, bundle: str | Path | None = None) -> dict[str, Any]:
        """Delegate asset resolution to ``seif config resolve --assets --json``."""
        cli = get_runner(self._seif_runner)
        args = ["config", "resolve", "--assets", "--json"]
        if bundle is not None:
            args.extend(["--bundle", str(Path(bundle).expanduser().resolve())])
        result = cli.run(args, cwd=self._workspace_dir())
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif config resolve --assets devolveu resposta não-objeto",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    def explain_assets(
        self,
        *,
        bundle: str | Path | None = None,
        rules: str | Path | None = None,
    ) -> dict[str, Any]:
        """Delegate asset provenance explanation to ``seif config explain --assets --json``."""
        cli = get_runner(self._seif_runner)
        args = ["config", "explain", "--assets", "--json"]
        if bundle is not None:
            args.extend(["--bundle", str(Path(bundle).expanduser().resolve())])
        if rules is not None:
            args.extend(["--rules", str(Path(rules).expanduser().resolve())])
        result = cli.run(args, cwd=self._workspace_dir())
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif config explain --assets devolveu resposta não-objeto",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    def play_session(
        self,
        out_dir: str | Path,
        *,
        compose_project: str | None = None,
        instance_id: str | None = None,
        environment: str = "dev",
        materialized_revision: str | None = None,
        plan_digest: str | None = None,
        compose_runner: ComposeRunner | None = None,
    ) -> PlaySession:
        """Create an explicit ``PlaySession`` without starting or building anything."""
        return PlaySession(
            plan=self,
            out_dir=Path(out_dir).expanduser().resolve(),
            compose_project=compose_project or "",
            instance_id=instance_id,
            environment=environment,
            materialized_revision=materialized_revision,
            plan_digest=plan_digest,
            _compose_runner=compose_runner,
        )


def _default_compose_project(slug: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", slug.lower()).strip("-")
    return cleaned or "seif"


def _parse_compose_ps_json(stdout: str) -> list[dict[str, Any]]:
    text = stdout.strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
        except ValueError as exc:
            raise SeifCommandError(
                f"docker compose ps --format json retornou JSON inválido: {exc}",
                stdout=stdout,
            ) from exc
        if not isinstance(loaded, list):
            raise SeifCommandError(
                "docker compose ps --format json retornou JSON inesperado",
                stdout=stdout,
            )
        return [item for item in loaded if isinstance(item, dict)]

    containers: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except ValueError as exc:
            raise SeifCommandError(
                f"docker compose ps --format json retornou linha JSON inválida: {exc}",
                stdout=stdout,
            ) from exc
        if isinstance(item, dict):
            containers.append(item)
    return containers


@dataclass(frozen=True)
class PlayStatus:
    """Observed runtime status of a ``PlaySession`` from ``docker compose ps --format json``."""

    state: PlayState
    compose_project: str
    running_services: tuple[str, ...] = ()
    containers: tuple[Mapping[str, Any], ...] = ()


@dataclass
class PlaySession:
    """Explicit Play/Stop/Build lifecycle controller for an ``EnvironmentPlan``.

    Instantiation grants no authority and executes no runtime commands.
    """

    plan: EnvironmentPlan
    out_dir: Path
    compose_project: str = ""
    instance_id: str | None = None
    environment: str = "dev"
    materialized_revision: str | None = None
    plan_digest: str | None = None
    state: PlayState = "idle"
    _compose_runner: ComposeRunner | None = field(default=None, repr=False, compare=False)
    # Keep new options after the pre-existing positional fields for constructor compatibility.
    compose_files: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        if not self.compose_project.strip():
            self.compose_project = _default_compose_project(self.plan.topology.slug)
        if not self.compose_files:
            self.compose_files = (self.out_dir / "compose.yaml",)
        else:
            self.compose_files = tuple(Path(path) for path in self.compose_files)

    @property
    def compose_file(self) -> Path:
        """Compatibility accessor for the first compose file in the resolved stack."""
        return self.compose_files[0]

    @property
    def is_playing(self) -> bool:
        return self.state == "playing"

    def _compose_base_args(self) -> list[str]:
        args = ["compose", "-p", self.compose_project]
        for compose_file in self.compose_files:
            args.extend(["-f", str(compose_file)])
        return args

    @classmethod
    def discover(
        cls,
        spec_path: str | Path,
        compose_dir: str | Path,
        compose_project: str,
        *,
        machine: str,
        workspace: Any = None,
        instance_id: str | None = None,
        environment: str = "dev",
        materialized_revision: str | None = None,
        plan_digest: str | None = None,
        compose_files: Sequence[str | Path] | None = None,
        seif_runner: SeifRunner | None = None,
        seifrt_runner: SeifrtRunner | None = None,
        compose_runner: ComposeRunner | None = None,
    ) -> PlaySession:
        """Discover an existing compose instance and reconcile ``PlaySession.state``."""
        topology = ProjectTopology.load(spec_path)
        plan = EnvironmentPlan(
            topology=topology,
            machine=machine,
            workspace=workspace,
            _seif_runner=seif_runner,
            _seifrt_runner=seifrt_runner,
        )
        target_dir = Path(compose_dir).expanduser().resolve()
        resolved_compose_files = tuple(
            (Path(path) if Path(path).is_absolute() else target_dir / Path(path)).resolve()
            for path in (compose_files or (target_dir / "compose.yaml",))
        )
        session = cls(
            plan=plan,
            out_dir=target_dir,
            compose_files=resolved_compose_files,
            compose_project=compose_project,
            instance_id=instance_id,
            environment=environment,
            materialized_revision=materialized_revision,
            plan_digest=plan_digest,
            _compose_runner=compose_runner,
        )
        session.status()
        return session

    def status(self) -> PlayStatus:
        """Query Docker Compose for this project and resolved file stack, then update state."""
        runner = get_compose_runner(self._compose_runner)
        result = runner.run(
            [*self._compose_base_args(), "ps", "--format", "json"],
            cwd=self.out_dir,
        )
        containers = _parse_compose_ps_json(result.stdout)
        running: list[str] = []
        for container in containers:
            c_state = str(container.get("State") or container.get("state") or "").strip().lower()
            if c_state in {"running", "restarting", "healthy"}:
                svc = str(container.get("Service") or container.get("Name") or "")
                if svc:
                    running.append(svc)
        observed: PlayState = "playing" if running else "stopped"
        self.state = observed
        return PlayStatus(
            state=observed,
            compose_project=self.compose_project,
            running_services=tuple(running),
            containers=tuple(_freeze_mapping(c) for c in containers),
        )

    def validate(self) -> CliResult:
        """Explicitly validate the project spec via ``seifrt validate``."""
        return self.plan.validate()

    def render_compose(self) -> ComposeRenderResult:
        """Explicitly render compose artifacts via ``seifrt render compose``."""
        return self.plan.render_compose(self.out_dir)

    def check_compose(self) -> CliResult:
        """Explicitly verify compose artifacts via ``seifrt check compose``."""
        return self.plan.check_compose(self.out_dir)

    def build(self, *, service: str | None = None, push: bool = False) -> CliResult:
        """Explicitly build images via ``seifrt build`` (never called implicitly by ``play()``)."""
        return self.plan.build(service=service, push=push)

    def play(self) -> CliResult:
        """Verify compose via ``seifrt check compose`` and start services explicitly."""
        self.plan.check_compose(self.out_dir)
        runner = get_compose_runner(self._compose_runner)
        result = runner.run(
            [*self._compose_base_args(), "up", "-d"],
            cwd=self.out_dir,
        )
        self.state = "playing"
        return result

    def stop(self) -> CliResult:
        """Stop services without approving pending edits or undoing runtime effects.

        This is a lifecycle operation scoped to ``compose_project``. It keeps
        volumes and any state or external effects produced while the services
        ran; acceptance and compensation require separate, explicit operations.
        """
        if self.state != "playing":
            raise SeifEditorError(
                f"PlaySession não está ativa (estado atual: '{self.state}')",
            )
        runner = get_compose_runner(self._compose_runner)
        result = runner.run(
            [*self._compose_base_args(), "stop"],
            cwd=self.out_dir,
        )
        self.state = "stopped"
        return result
