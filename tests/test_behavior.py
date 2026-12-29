import unittest
from datetime import UTC, datetime, timedelta

from langchain_seif.behavior import (
    AntiStagnationConfig,
    AntiStagnationWindow,
    ToolCompleted,
)


class AntiStagnationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, tzinfo=UTC)
        self.window = AntiStagnationWindow(AntiStagnationConfig(
            asset_ref="seif-asset://workspace-test/golden-kernel-guru", project_id="project-1",
            simulation_id="simulation-1", team_id="team-1", agent_id="agent-1",
        ))

    def event(self, index=0, **overrides):
        values = {
            "session_id": "session-1", "agent_id": "agent-1",
            "project_id": "project-1", "simulation_id": "simulation-1", "team_id": "team-1",
            "operation_id": "ctx-doctor",
            "arguments": {"project": "alpha"}, "outcome": {"state": "failed", "code": "FILE_INVALID"},
            "error_code": "FILE_INVALID", "retryable": False, "input_revision": "rev-1",
            "output_revision": "rev-1", "attempt": index + 1, "effect": "read",
            "occurred_at": self.now + timedelta(seconds=index),
        }
        values.update(overrides)
        return ToolCompleted(**values)

    def test_fourth_equivalent_failure_proposes_context_once_then_escalates(self):
        decisions = [self.window.observe(self.event(i)).decision for i in range(3)]
        self.assertEqual(decisions, ["observe", "observe", "observe"])
        fourth = self.window.observe(self.event(3))
        self.assertEqual((fourth.decision, fourth.reason, fourth.occurrence_count),
                         ("request_context", "repeated_deterministic_outcome", 4))
        fifth = self.window.observe(self.event(4, occurred_at=self.now + timedelta(minutes=5, seconds=4)))
        self.assertEqual((fifth.decision, fifth.reason), ("escalate", "intervention_limit_reached"))
        sixth = self.window.observe(self.event(5, occurred_at=self.now + timedelta(minutes=5, seconds=5)))
        self.assertEqual((sixth.decision, sixth.reason), ("suspend", "episode_limit_reached"))

    def test_progress_revision_resets_episode(self):
        for i in range(3):
            self.window.observe(self.event(i))
        progress = self.window.observe(self.event(3, output_revision="rev-2"))
        self.assertEqual(progress.reason, "progress_revision_changed")
        again = [self.window.observe(self.event(i + 4)).decision for i in range(3)]
        self.assertEqual(again, ["observe", "observe", "observe"])
        self.assertEqual(self.window.observe(self.event(7)).decision, "request_context")

    def test_non_deterministic_write_and_unknown_progress_are_not_triggered(self):
        self.assertEqual(self.window.observe(self.event(retryable=True)).reason,
                         "not_a_deterministic_failure")
        self.assertEqual(self.window.observe(self.event(effect="write")).reason,
                         "effect_not_repeat_observable")
        self.assertEqual(self.window.observe(self.event(output_revision=None)).reason,
                         "progress_unknown")
        self.assertEqual(self.window.observe(self.event(input_revision=None)).reason,
                         "input_revision_unknown")

    def test_changed_arguments_break_consecutive_sequence(self):
        for i in range(3):
            self.window.observe(self.event(i))
        self.assertEqual(self.window.observe(self.event(3, arguments={"project": "beta"})).decision,
                         "observe")
        self.assertEqual(self.window.observe(self.event(4, arguments={"project": "beta"})).occurrence_count,
                         2)

    def test_sessions_are_isolated_and_cooldown_is_bounded(self):
        config = AntiStagnationConfig(
            asset_ref="seif-asset://workspace-test/golden-kernel-guru", project_id="project-1",
            simulation_id="simulation-1", team_id="team-1", agent_id="agent-1",
            max_interventions_per_episode=2, cooldown=timedelta(minutes=2),
        )
        window = AntiStagnationWindow(config)
        for i in range(4):
            first = window.observe(self.event(i))
        self.assertEqual(first.decision, "request_context")
        immediate = window.observe(self.event(4))
        self.assertEqual(immediate.reason, "cooldown_active")
        other_session = window.observe(self.event(4, session_id="session-2"))
        self.assertEqual(other_session.occurrence_count, 1)
        later = window.observe(self.event(4, occurred_at=self.now + timedelta(minutes=3)))
        self.assertEqual(later.decision, "request_context")

    def test_replay_cooldown_precedes_intervention_limit_escalation(self):
        window = AntiStagnationWindow(AntiStagnationConfig(
            asset_ref="seif-asset://workspace-test/golden-kernel-guru", project_id="project-1",
            simulation_id="simulation-1", team_id="team-1", agent_id="agent-1",
            max_interventions_per_episode=1, cooldown=timedelta(minutes=2),
        ))
        for i in range(3):
            window.observe(self.event(i))
        self.assertEqual(window.observe(self.event(3)).decision, "request_context")

        immediate = window.observe(self.event(4))
        self.assertEqual((immediate.decision, immediate.reason), ("observe", "cooldown_active"))

        after_cooldown = window.observe(self.event(5, occurred_at=self.now + timedelta(minutes=3)))
        self.assertEqual((after_cooldown.decision, after_cooldown.reason),
                         ("escalate", "intervention_limit_reached"))

    def test_missing_or_fallback_session_does_not_create_shared_episode(self):
        for session_id in ("", "   ", "unknown-session", None):
            with self.subTest(session_id=session_id):
                decision = self.window.observe(self.event(session_id=session_id))
                self.assertEqual((decision.decision, decision.reason),
                                 ("observe", "session_scope_missing"))
        self.assertEqual(self.window._episodes, {})

    def test_project_simulation_and_team_scopes_cannot_share_an_episode(self):
        for field, other_scope in (
            ("project_id", "project-2"),
            ("simulation_id", "simulation-2"),
            ("team_id", "team-2"),
            ("agent_id", "agent-2"),
        ):
            with self.subTest(scope=field):
                window = AntiStagnationWindow(AntiStagnationConfig(
                    asset_ref="seif-asset://workspace-test/golden-kernel-guru", project_id="project-1",
                    simulation_id="simulation-1", team_id="team-1", agent_id="agent-1",
                ))
                for index in range(3):
                    self.assertEqual(window.observe(self.event(index)).decision, "observe")
                rejected = window.observe(self.event(3, **{field: other_scope}))
                self.assertEqual((rejected.decision, rejected.reason), ("observe", "scope_mismatch"))
                recovered_scope = window.observe(self.event(4))
                self.assertEqual((recovered_scope.decision, recovered_scope.occurrence_count),
                                 ("request_context", 4))

    def test_config_rejects_an_unresolved_scope(self):
        with self.assertRaisesRegex(ValueError, "must be explicit"):
            AntiStagnationConfig(
                asset_ref="seif-asset://workspace-test/golden-kernel-guru", project_id="project-1",
                simulation_id="simulation-1", team_id="team-1", agent_id=" ",
            )


if __name__ == "__main__":
    unittest.main()
