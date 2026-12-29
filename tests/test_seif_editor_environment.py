"""Testes unitários para o vertical slice de ambiente (``seif_editor.environment``)."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from langchain_seif.seif_editor import (
    CliResult,
    EnvironmentPlan,
    EnvironmentValidationError,
    NetworkSpec,
    NodeProfile,
    PlaySession,
    ProjectTopology,
    SeifCommandError,
    SeifEditorError,
    ServiceSpec,
    VolumeSpec,
)


class FakeRunner:
    """Runner falso para ``seif``, ``seifrt`` e ``docker compose`` sem rede ou Docker."""

    def __init__(self, binary_name: str = "seifrt") -> None:
        self.binary_name = binary_name
        self.calls: list[tuple[list[str], Path | None]] = []
        self.responses: dict[tuple[str, ...], CliResult | Exception] = {}

    def set_response(self, prefix: tuple[str, ...], response: CliResult | Exception) -> None:
        self.responses[prefix] = response

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = 15.0,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult:
        self.calls.append((list(args), cwd))
        for prefix, response in self.responses.items():
            if tuple(args[: len(prefix)]) == prefix:
                if isinstance(response, Exception):
                    raise response
                if check and response.returncode != 0:
                    raise SeifCommandError(
                        f"{self.binary_name} falhou",
                        argv=response.argv,
                        returncode=response.returncode,
                        stdout=response.stdout,
                        stderr=response.stderr,
                    )
                return response
        return CliResult(
            argv=(self.binary_name, *args),
            returncode=0,
            stdout=json.dumps({"ok": True}),
            stderr="",
        )


def _sample_project_payload() -> dict[str, Any]:
    return {
        "schema": "SEIF-PROJECT-v1",
        "profile": "full",
        "project": {
            "name": "Sample Project",
            "slug": "sample-project",
            "purpose": "Ambiente local declarativo SEIF.",
        },
        "workspaces": [
            {"key": "main", "role": "project-workspace", "access": "read-write"},
        ],
        "runtime": {
            "network": {"mode": "private", "name": "sample-net"},
            "resource_profiles": {
                "mini": {
                    "memory_budget": "7G",
                    "host_ports": {"ingress": 7330},
                    "resources": {
                        "api": {"cpus": "2.0", "memory": "1536M"},
                    },
                    "k8s": {"cluster": "sample-mini", "host_port": 7340},
                },
            },
            "services": [
                {
                    "name": "api",
                    "role": "langchain-runtime",
                    "placement": "container",
                    "components": ["cli", "daemon", "langchain-seif-api"],
                    "image": {
                        "reference": "registry.example/seif-api",
                        "pin": {
                            "kind": "commit",
                            "value": "0d9c70e1a5208fcd0cb6a860a6eda67821237438",
                        },
                    },
                    "ports": [
                        {"container": 8000, "exposure": "host", "host": 8000, "bind": "127.0.0.1"},
                    ],
                    "volumes": [
                        {
                            "source": {"kind": "volume", "name": "project-store"},
                            "target": "/data/seif",
                            "access": "read-write",
                        },
                    ],
                    "depends_on": ["postgres"],
                    "command": ["seifrt", "api"],
                    "build": {
                        "context": ".",
                        "dockerfile": "containers/api/Dockerfile",
                    },
                },
                {
                    "name": "postgres",
                    "role": "database",
                    "placement": "container",
                    "image": "postgres:16-alpine",
                    "volumes": [
                        {
                            "source": {"kind": "volume", "name": "postgres-data"},
                            "target": "/var/lib/postgresql/data",
                            "access": "read-write",
                        },
                    ],
                    "command": ["postgres"],
                },
            ],
        },
    }


def _write_project(tmp_path: Path, payload: dict[str, Any] | None = None) -> Path:
    spec_path = tmp_path / "seif-project.json"
    spec_path.write_text(
        json.dumps(payload if payload is not None else _sample_project_payload()),
        encoding="utf-8",
    )
    return spec_path


def test_project_topology_load_and_read_only_object_model(tmp_path: Path) -> None:
    _write_project(tmp_path)
    topology = ProjectTopology.load(tmp_path)

    assert topology.schema == "SEIF-PROJECT-v1"
    assert topology.profile == "full"
    assert topology.name == "Sample Project"
    assert topology.slug == "sample-project"
    assert topology.network == NetworkSpec(mode="private", name="sample-net")

    assert len(topology.services) == 2
    api = topology.service("api")
    assert isinstance(api, ServiceSpec)
    assert api.role == "langchain-runtime"
    assert api.image_reference == "registry.example/seif-api"
    assert api.image_pin_kind == "commit"
    assert api.depends_on == ("postgres",)
    assert api.command == ("seifrt", "api")
    assert api.build_context == "."
    assert api.dockerfile == "containers/api/Dockerfile"
    assert api.volumes == (
        VolumeSpec(name="project-store", target="/data/seif", kind="volume", access="read-write", read_only=False),
    )

    assert len(topology.volumes) == 2
    mini = topology.node("mini")
    assert isinstance(mini, NodeProfile)
    assert mini.memory_budget == "7G"
    assert mini.host_ports["ingress"] == 7330

    with pytest.raises(FrozenInstanceError):
        topology.name = "mutated"  # type: ignore[misc]
    with pytest.raises(TypeError):
        mini.host_ports["ingress"] = 9999  # type: ignore[index]
    with pytest.raises(KeyError):
        topology.service("inexistente")
    with pytest.raises(KeyError):
        topology.node("inexistente")


def test_project_topology_rejects_invalid_schema_or_missing_file(tmp_path: Path) -> None:
    with pytest.raises(EnvironmentValidationError, match="não encontrado"):
        ProjectTopology.load(tmp_path)

    bad_payload = _sample_project_payload()
    bad_payload["schema"] = "SEIF-PROJECT-v0"
    _write_project(tmp_path, bad_payload)
    with pytest.raises(EnvironmentValidationError, match="SEIF-PROJECT-v1"):
        ProjectTopology.load(tmp_path)


def test_no_implicit_authority_on_instantiation(tmp_path: Path) -> None:
    _write_project(tmp_path)
    seif_runner = FakeRunner("seif")
    seifrt_runner = FakeRunner("seifrt")
    compose_runner = FakeRunner("docker")

    topology = ProjectTopology.load(tmp_path)
    plan = EnvironmentPlan(
        topology=topology,
        machine="mini",
        workspace=tmp_path,
        _seif_runner=seif_runner,
        _seifrt_runner=seifrt_runner,
    )
    session = plan.play_session(tmp_path / "out", compose_runner=compose_runner)

    assert isinstance(session, PlaySession)
    assert session.state == "idle"
    assert session.is_playing is False
    assert seif_runner.calls == []
    assert seifrt_runner.calls == []
    assert compose_runner.calls == []


def test_environment_plan_delegates_to_seifrt_and_seif_config(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    out_dir = tmp_path / "rendered"
    bundle_path = tmp_path / "bundle.json"
    rules_path = tmp_path / "rules.json"

    seif_runner = FakeRunner("seif")
    seif_runner.set_response(
        ("config", "resolve", "--assets", "--json"),
        CliResult(
            argv=("seif", "config", "resolve", "--assets", "--json"),
            returncode=0,
            stdout=json.dumps({"schema": "SEIF-CONFIG-ASSETS-v1", "authority": "owner"}),
            stderr="",
        ),
    )
    seif_runner.set_response(
        ("config", "explain", "--assets", "--json"),
        CliResult(
            argv=("seif", "config", "explain", "--assets", "--json"),
            returncode=0,
            stdout=json.dumps({"schema": "SEIF-CONFIG-ASSETS-v1", "facts": ["local"]}),
            stderr="",
        ),
    )
    seifrt_runner = FakeRunner("seifrt")

    topology = ProjectTopology.load(spec_path)
    plan = EnvironmentPlan(
        topology=topology,
        machine="mini",
        workspace=tmp_path,
        _seif_runner=seif_runner,
        _seifrt_runner=seifrt_runner,
    )

    plan.validate()
    rendered = plan.render_compose(out_dir)
    plan.check_compose(out_dir)
    plan.build(service="api", push=False)
    resolved = plan.resolve_assets(bundle=bundle_path)
    explained = plan.explain_assets(bundle=bundle_path, rules=rules_path)

    assert rendered.out_dir == out_dir.resolve()
    assert rendered.compose_file == out_dir.resolve() / "compose.yaml"
    assert resolved["authority"] == "owner"
    assert explained["facts"] == ["local"]

    assert [call[0] for call in seifrt_runner.calls] == [
        ["validate", "--spec", str(spec_path.resolve())],
        [
            "render",
            "compose",
            "--spec",
            str(spec_path.resolve()),
            "--machine",
            "mini",
            "--out",
            str(out_dir.resolve()),
        ],
        [
            "check",
            "compose",
            "--spec",
            str(spec_path.resolve()),
            "--machine",
            "mini",
            "--out",
            str(out_dir.resolve()),
        ],
        ["build", "--spec", str(spec_path.resolve()), "--service", "api"],
    ]
    assert seif_runner.calls == [
        (["config", "resolve", "--assets", "--json", "--bundle", str(bundle_path.resolve())], tmp_path),
        (
            [
                "config",
                "explain",
                "--assets",
                "--json",
                "--bundle",
                str(bundle_path.resolve()),
                "--rules",
                str(rules_path.resolve()),
            ],
            tmp_path,
        ),
    ]


def test_environment_plan_validate_maps_error(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    seifrt_runner = FakeRunner("seifrt")
    seifrt_runner.set_response(
        ("validate",),
        CliResult(
            argv=("seifrt", "validate", "--spec", str(spec_path)),
            returncode=2,
            stdout="",
            stderr="R1: modo de rede não suportado",
        ),
    )

    plan = EnvironmentPlan(
        topology=ProjectTopology.load(spec_path),
        machine="mini",
        _seifrt_runner=seifrt_runner,
    )
    with pytest.raises(EnvironmentValidationError, match="seifrt falhou"):
        plan.validate()


def test_play_session_separates_build_play_and_stop(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    out_dir = tmp_path / "out"
    seifrt_runner = FakeRunner("seifrt")
    compose_runner = FakeRunner("docker")

    plan = EnvironmentPlan(
        topology=ProjectTopology.load(spec_path),
        machine="mini",
        workspace=tmp_path,
        _seifrt_runner=seifrt_runner,
    )
    session = plan.play_session(out_dir, compose_runner=compose_runner)

    with pytest.raises(SeifEditorError, match="não está ativa"):
        session.stop()

    # Build is explicit and never starts Play.
    session.build(service="api")
    assert session.state == "idle"
    assert session.is_playing is False
    assert compose_runner.calls == []
    assert seifrt_runner.calls == [
        (["build", "--spec", str(spec_path.resolve()), "--service", "api"], tmp_path),
    ]

    # Render then Play: play() checks compose and invokes compose up, never build.
    session.render_compose()
    session.play()
    assert session.state == "playing"
    assert session.is_playing is True
    assert [c[0][:2] for c in seifrt_runner.calls] == [
        ["build", "--spec"],
        ["render", "compose"],
        ["check", "compose"],
    ]
    assert compose_runner.calls == [
        (
            [
                "compose",
                "-p",
                "sample-project",
                "-f",
                str(out_dir.resolve() / "compose.yaml"),
                "up",
                "-d",
            ],
            out_dir.resolve(),
        ),
    ]

    # Stop is explicit, scoped to -p <compose_project>, and never runs `down -v`.
    session.stop()
    assert session.state == "stopped"
    assert session.is_playing is False
    assert compose_runner.calls[-1] == (
        [
            "compose",
            "-p",
            "sample-project",
            "-f",
            str(out_dir.resolve() / "compose.yaml"),
            "stop",
        ],
        out_dir.resolve(),
    )


def test_stop_keeps_materialized_revision_and_only_stops_services(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    out_dir = tmp_path / "out"
    seifrt_runner = FakeRunner("seifrt")
    compose_runner = FakeRunner("docker")
    session = EnvironmentPlan(
        topology=ProjectTopology.load(spec_path),
        machine="mini",
        workspace=tmp_path,
        _seifrt_runner=seifrt_runner,
    ).play_session(
        out_dir,
        compose_runner=compose_runner,
    )
    session.materialized_revision = "candidate-revision"
    session.plan_digest = "sha256:candidate-plan"

    session.play()
    session.stop()

    assert session.state == "stopped"
    assert session.materialized_revision == "candidate-revision"
    assert session.plan_digest == "sha256:candidate-plan"
    assert compose_runner.calls[0][0][-2:] == ["up", "-d"]
    assert compose_runner.calls[1][0][-1] == "stop"
    assert all("down" not in call[0] for call in compose_runner.calls)


def test_play_session_explicit_compose_project_and_metadata(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    out_dir = tmp_path / "out"
    seifrt_runner = FakeRunner("seifrt")
    compose_runner = FakeRunner("docker")

    plan = EnvironmentPlan(
        topology=ProjectTopology.load(spec_path),
        machine="mini",
        workspace=tmp_path,
        _seifrt_runner=seifrt_runner,
    )
    session = plan.play_session(
        out_dir,
        compose_project="sample-project-inst-42",
        instance_id="inst-42",
        environment="staging",
        materialized_revision="rev-abc123",
        plan_digest="sha256:" + ("f" * 64),
        compose_runner=compose_runner,
    )

    assert session.compose_project == "sample-project-inst-42"
    assert session.instance_id == "inst-42"
    assert session.environment == "staging"
    assert session.materialized_revision == "rev-abc123"
    assert session.plan_digest == "sha256:" + ("f" * 64)
    assert seifrt_runner.calls == []
    assert compose_runner.calls == []


def test_play_session_keeps_legacy_positional_compose_project(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    plan = EnvironmentPlan(
        topology=ProjectTopology.load(spec_path),
        machine="mini",
        workspace=tmp_path,
    )

    session = PlaySession(plan, tmp_path / "out", "legacy-project-name")

    assert session.compose_project == "legacy-project-name"
    assert session.compose_files == (tmp_path / "out" / "compose.yaml",)


def test_play_session_discover_recognizes_playing_and_stopped_instances(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    compose_dir = tmp_path / "compose-out"
    compose_dir.mkdir()

    running_runner = FakeRunner("docker")
    running_runner.set_response(
        ("compose", "-p", "sample-project-live", "-f", str((compose_dir / "compose.yaml").resolve()), "ps"),
        CliResult(
            argv=("docker", "compose", "ps"),
            returncode=0,
            stdout=json.dumps([{"Service": "api", "State": "running"}]),
            stderr="",
        ),
    )

    live_session = PlaySession.discover(
        spec_path,
        compose_dir,
        "sample-project-live",
        machine="node-a",
        instance_id="inst-live",
        environment="live",
        materialized_revision="rev-1",
        plan_digest="sha256:" + ("1" * 64),
        compose_runner=running_runner,
    )
    assert live_session.state == "playing"
    assert live_session.is_playing is True
    assert live_session.compose_project == "sample-project-live"
    assert live_session.instance_id == "inst-live"
    assert running_runner.calls == [
        (
            [
                "compose",
                "-p",
                "sample-project-live",
                "-f",
                str((compose_dir / "compose.yaml").resolve()),
                "ps",
                "--format",
                "json",
            ],
            compose_dir.resolve(),
        )
    ]

    live_session.stop()
    assert live_session.state == "stopped"
    assert running_runner.calls[-1][0] == [
        "compose",
        "-p",
        "sample-project-live",
        "-f",
        str((compose_dir / "compose.yaml").resolve()),
        "stop",
    ]

    stopped_runner = FakeRunner("docker")
    stopped_runner.set_response(
        ("compose", "-p", "sample-project-idle", "-f", str((compose_dir / "compose.yaml").resolve()), "ps"),
        CliResult(
            argv=("docker", "compose", "ps"),
            returncode=0,
            stdout=json.dumps({"Service": "api", "State": "exited"}) + "\n",
            stderr="",
        ),
    )
    stopped_session = PlaySession.discover(
        spec_path,
        compose_dir,
        "sample-project-idle",
        machine="node-a",
        compose_runner=stopped_runner,
    )
    assert stopped_session.state == "stopped"
    assert stopped_session.is_playing is False

    with pytest.raises(TypeError):
        PlaySession.discover(
            spec_path,
            compose_dir,
            "sample-project-missing-machine",
            compose_runner=stopped_runner,
        )


def test_play_session_discover_uses_all_resolved_compose_files(tmp_path: Path) -> None:
    spec_path = _write_project(tmp_path)
    compose_dir = tmp_path / "compose-out"
    compose_dir.mkdir()
    compose_files = ("generated/compose.yaml", "overlays/isolated.yaml", "overlays/runtime.yaml")
    resolved = tuple((compose_dir / path).resolve() for path in compose_files)
    runner = FakeRunner("docker")
    runner.set_response(
        (
            "compose",
            "-p",
            "sample-project-stack",
            "-f",
            str(resolved[0]),
            "-f",
            str(resolved[1]),
            "-f",
            str(resolved[2]),
            "ps",
        ),
        CliResult(
            argv=("docker", "compose", "ps"),
            returncode=0,
            stdout=json.dumps([{"Service": "api", "State": "running"}]),
            stderr="",
        ),
    )
    seifrt_runner = FakeRunner("seifrt")

    session = PlaySession.discover(
        spec_path,
        compose_dir,
        "sample-project-stack",
        machine="node-a",
        compose_files=compose_files,
        compose_runner=runner,
        seifrt_runner=seifrt_runner,
    )

    expected = ["compose", "-p", "sample-project-stack"]
    for path in resolved:
        expected.extend(["-f", str(path)])
    expected.extend(["ps", "--format", "json"])
    assert session.compose_files == resolved
    assert session.state == "playing"
    assert runner.calls == [(expected, compose_dir.resolve())]

    session.play()
    up_args = ["compose", "-p", "sample-project-stack"]
    for path in resolved:
        up_args.extend(["-f", str(path)])
    up_args.extend(["up", "-d"])
    assert runner.calls[-1] == (up_args, compose_dir.resolve())
    assert seifrt_runner.calls[-1][0][:2] == ["check", "compose"]
    session.stop()
    stop_args = ["compose", "-p", "sample-project-stack"]
    for path in resolved:
        stop_args.extend(["-f", str(path)])
    stop_args.append("stop")
    assert runner.calls[-1] == (stop_args, compose_dir.resolve())
