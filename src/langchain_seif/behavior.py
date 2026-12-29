"""Revision-aware decisions for structured tool-completion behavior.

This module does not execute tools or deliver context. It turns observed tool outcomes
into a bounded proposal that a caller must pass through the normal authority and context
operations.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal


@dataclass(frozen=True)
class ToolCompleted:
    # ``session_id`` scopes LangGraph repetition episodes. AuthMe fields are
    # copied only from a confirmed G06 delivery record and are separate from it.
    session_id: str
    agent_id: str
    project_id: str
    simulation_id: str
    team_id: str
    operation_id: str
    arguments: Any
    outcome: Any
    error_code: str | None
    retryable: bool | None
    input_revision: str | None
    output_revision: str | None
    attempt: int
    effect: Literal["read", "write", "external", "unknown"]
    occurred_at: datetime
    outcome_equivalence: Any | None = None
    auth_me_session_id: str | None = None
    auth_me_session_reference: str | None = None
    auth_me_principal_id: str | None = None
    auth_me_receipt_ref: str | None = None


@dataclass(frozen=True)
class AntiStagnationConfig:
    asset_ref: str
    project_id: str
    simulation_id: str
    team_id: str
    agent_id: str
    repeat_count: int = 4
    window: timedelta = timedelta(minutes=10)
    cooldown: timedelta = timedelta(minutes=5)
    max_interventions_per_episode: int = 1

    def __post_init__(self) -> None:
        if any(not isinstance(value, str) or not value.strip() for value in
               (self.project_id, self.simulation_id, self.team_id, self.agent_id)):
            raise ValueError("project_id, simulation_id, team_id, and agent_id must be explicit")
        if self.repeat_count < 2:
            raise ValueError("repeat_count must be at least 2")
        if self.window <= timedelta(0) or self.cooldown < timedelta(0):
            raise ValueError("window must be positive and cooldown non-negative")
        if self.max_interventions_per_episode < 1:
            raise ValueError("max_interventions_per_episode must be positive")
        from langchain_seif.asset_resolution import canonical_asset_workspace

        try:
            canonical_asset_workspace(self.asset_ref)
        except ValueError as exc:
            raise ValueError("asset_ref must be a canonical seif-asset:// ResourceRef") from exc


Decision = Literal["observe", "request_context", "escalate", "suspend"]


@dataclass(frozen=True)
class BehaviorDecision:
    decision: Decision
    reason: str
    occurrence_count: int = 0
    intervention_count: int = 0
    operation_id: str | None = None
    evidence_digest: str | None = None


@dataclass(frozen=True)
class ContextRecovery:
    """Resolver report for a requested asset.

    A consistent report can justify status RESOLVED. It is not a consumer
    receipt, and this package does not turn it into conversation content.
    """

    asset_ref: str
    status: Literal["OK", "READY_WITH_UNKNOWNS", "BLOCKED"]
    revision: str | None
    sources: tuple[dict[str, Any], ...]
    messages: tuple[dict[str, str], ...]
    unknowns: tuple[str, ...] = ()
    authorization: dict[str, Any] | None = None


@dataclass
class _Episode:
    events: deque[tuple[datetime, str]] = field(default_factory=deque)
    last_intervention: datetime | None = None
    interventions: int = 0
    suspended: bool = False
    input_revision: str | None = None


def _digest(value: Any) -> str:
    """Hash the complete canonical JSON value; no outcome fields are discarded."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class AntiStagnationWindow:
    """Evaluate deterministic failures within a fully scoped agent session."""

    def __init__(self, config: AntiStagnationConfig):
        self.config = config
        self._episodes: dict[tuple[str, str, str, str, str], _Episode] = {}

    def observe(self, event: ToolCompleted) -> BehaviorDecision:
        if (not isinstance(event.session_id, str) or not event.session_id.strip()
                or event.session_id == "unknown-session"):
            return BehaviorDecision("observe", "session_scope_missing", operation_id=event.operation_id)
        if event.effect != "read":
            return BehaviorDecision("observe", "effect_not_repeat_observable", operation_id=event.operation_id)
        if event.error_code is None or event.retryable is not False:
            return BehaviorDecision("observe", "not_a_deterministic_failure", operation_id=event.operation_id)
        if event.input_revision is None:
            return BehaviorDecision("observe", "input_revision_unknown", operation_id=event.operation_id)

        scope = (event.project_id, event.simulation_id, event.team_id, event.agent_id)
        configured_scope = (
            self.config.project_id, self.config.simulation_id,
            self.config.team_id, self.config.agent_id,
        )
        if (any(not isinstance(value, str) or not value.strip() for value in scope)
                or scope != configured_scope):
            return BehaviorDecision("observe", "scope_mismatch", operation_id=event.operation_id)

        key = (event.project_id, event.simulation_id, event.team_id,
               event.agent_id, event.session_id)
        episode = self._episodes.setdefault(key, _Episode())
        now = _utc(event.occurred_at)
        if episode.input_revision is not None and event.input_revision != episode.input_revision:
            episode.events.clear()
            episode.interventions = 0
            episode.last_intervention = None
            episode.suspended = False
        episode.input_revision = event.input_revision

        if event.output_revision is not None and event.output_revision != event.input_revision:
            episode.events.clear()
            episode.interventions = 0
            episode.last_intervention = None
            episode.suspended = False
            episode.input_revision = event.output_revision
            return BehaviorDecision("observe", "progress_revision_changed", operation_id=event.operation_id)
        if event.output_revision is None:
            return BehaviorDecision("observe", "progress_unknown", operation_id=event.operation_id)
        if episode.suspended:
            return BehaviorDecision("suspend", "episode_limit_reached", operation_id=event.operation_id,
                                    intervention_count=episode.interventions)

        signature = _digest({
            "operation_id": event.operation_id,
            "arguments": event.arguments,
            "error_code": event.error_code,
            # The full outcome remains on the event for evidence. A caller may
            # provide a narrower semantic value that omits transport metadata
            # such as a per-call ID from an execution envelope.
            "outcome": event.outcome if event.outcome_equivalence is None else event.outcome_equivalence,
            "input_revision": event.input_revision,
            "output_revision": event.output_revision,
        })
        cutoff = now - self.config.window
        while episode.events and episode.events[0][0] < cutoff:
            episode.events.popleft()
        if episode.events and episode.events[-1][1] != signature:
            episode.events.clear()
        episode.events.append((now, signature))
        count = len(episode.events)
        if count < self.config.repeat_count:
            return BehaviorDecision("observe", "threshold_not_reached", count,
                                    episode.interventions, event.operation_id, signature)

        if episode.last_intervention is not None and now - episode.last_intervention < self.config.cooldown:
            return BehaviorDecision("observe", "cooldown_active", count,
                                    episode.interventions, event.operation_id, signature)
        if episode.interventions >= self.config.max_interventions_per_episode:
            episode.suspended = True
            return BehaviorDecision("escalate", "intervention_limit_reached", count,
                                    episode.interventions, event.operation_id, signature)
        episode.interventions += 1
        episode.last_intervention = now
        return BehaviorDecision("request_context", "repeated_deterministic_outcome", count,
                                episode.interventions, event.operation_id, signature)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
