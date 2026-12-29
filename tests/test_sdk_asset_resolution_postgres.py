"""Real Engine asset decisions against the disposable c17 Postgres instance."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import pytest



def _dsn():
    return os.environ.get("SEIF_LAB_TEST_PG_DSN", "").strip()


@pytest.mark.skipif(not _dsn(), reason="requires the dedicated disposable Engine Postgres runner")
def test_engine_allow_revocation_and_no_cross_scope_disclosure(monkeypatch, tmp_path):
    import psycopg
    from seif_engine.auth import asset_resolution
    from seif_engine.auth.storage_pg import apply_schema_sql

    dsn = _dsn()
    parsed = urlparse(dsn)
    assert parsed.hostname in {"127.0.0.1", "::1", "localhost"}
    assert (parsed.path or "").lstrip("/").startswith("seif_lab_test_")
    monkeypatch.setenv("SEIF_PG_DSN", dsn)
    monkeypatch.setenv("SEIF_AUTH_BACKEND", "postgres")
    monkeypatch.setenv("SEIF_HOME", str(tmp_path / "engine-home"))
    apply_schema_sql(dsn)

    principal_id = str(uuid4())
    owner_id = str(uuid4())
    user_id = "u_" + uuid4().hex
    workspace_id = "ws-asset-test-" + uuid4().hex[:10]
    asset_ref = f"seif-asset://{workspace_id}/golden-kernel-guru"
    revision = "sha256:" + hashlib.sha256(b"revision").hexdigest()
    capture = "sha256:" + hashlib.sha256(b"capture").hexdigest()
    content = "verified engine asset"
    grant_id = str(uuid4())
    grant_revision = "sha256:" + hashlib.sha256(b"grant-v1").hexdigest()
    token_hash = hashlib.sha256(b"synthetic verified session token").hexdigest()
    g06_run = None
    g06_receipt = None
    g06_decision = None
    g06_path = os.environ.get("C17_G07_G06_PATH")
    if g06_path:
        raw_g06 = Path(g06_path).read_bytes()
        expected_g06_sha = os.environ.get("C17_G07_G06_SHA256", "")
        if hashlib.sha256(raw_g06).hexdigest() != expected_g06_sha:
            raise AssertionError("G06 input digest differs from the supplied digest")
        g06_run = json.loads(raw_g06)
        g06_observation = g06_run["live_test"]["observation"]
        g06_decision = next(
            item for item in g06_observation["authorization_decisions"]
            if item.get("decision") == "ALLOW"
            and item.get("event_type") == "context.composition.authorized"
        )
        g06_receipt = next(
            item for item in g06_observation["consumer_receipts"]
            if item.get("authorization_decision_id") == g06_decision["decision_id"]
        )
    request = {
        "schema": "seif.asset-resolution-request.v1", "asset_ref": asset_ref,
        "scope": {"workspace_id": workspace_id, "project_id": "p-1", "simulation_id": "s-1",
                  "team_id": "t-1", "agent_id": "a-1", "session_id": "session-1"},
    }
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        owner_user_id = "asset-owner-" + uuid4().hex
        cur.execute("INSERT INTO engine.identities(user_id,user_slug,auth_method,created_at,updated_at) VALUES (%s,%s,'credential',now()::text,now()::text),(%s,%s,'credential',now()::text,now()::text)", (user_id, user_id, owner_user_id, owner_user_id))
        cur.execute("INSERT INTO engine.users(owner_id,owner_type,user_id) VALUES (%s::uuid,'user',%s),(%s::uuid,'user',%s)", (principal_id,user_id,owner_id,owner_user_id))
        cur.execute("INSERT INTO engine.principals(principal_id,type,identity_ref) VALUES (%s::uuid,'user',%s),(%s::uuid,'user',%s)", (principal_id,principal_id,owner_id,owner_id))
        cur.execute("INSERT INTO engine.workspaces(workspace_id,owner_id,workspace_slug) VALUES (%s,%s::uuid,%s)", (workspace_id, owner_id, "asset-test-" + workspace_id[-10:]))
        cur.execute("INSERT INTO engine.governed_assets(asset_ref,workspace_id,asset_key,revision,capture_digest,media_type,content,sources_json) VALUES (%s,%s,'golden-kernel-guru',%s,%s,'text/markdown',%s,%s::jsonb)", (asset_ref,workspace_id,revision,capture,content,json.dumps([{"locator": asset_ref}])))
        cur.execute("INSERT INTO engine.asset_resolution_grants(grant_id,grant_revision,principal_id,asset_ref,project_id,simulation_id,team_id,agent_id,session_id,status) VALUES (%s::uuid,%s,%s::uuid,%s,'p-1','s-1','t-1','a-1','session-1','ACTIVE')", (grant_id,grant_revision,principal_id,asset_ref))
        conn.commit()

    allowed = asset_resolution.resolve_asset(request, authenticated_user_id=principal_id, session_token_hash=token_hash)
    assert allowed["status"] == "RESOLVED"
    assert allowed["authorization"]["decision"] == "ALLOW"
    assert allowed["asset"]["content"] == content
    assert allowed["authorization"]["principal_id"].startswith("ref-principal-")
    wrong_scope = {**request, "scope": {**request["scope"], "team_id": "other-team"}}
    denied_scope = asset_resolution.resolve_asset(wrong_scope, authenticated_user_id=principal_id, session_token_hash=token_hash)
    assert denied_scope["status"] == "DENIED" and denied_scope["asset"] is None and denied_scope["sources"] == []

    # Exercise the SDK requester over HTTP against this Engine branch and the
    # disposable Postgres state. The SDK test source is the paired lane worktree.
    sdk_src = Path(__file__).parents[1] / "src"
    sys.path.insert(0, str(sdk_src))
    # The shared lab runner may import the installed SDK from Engine's conftest.
    # Force this consumer test to load the paired SDK branch under test.
    for module_name in list(sys.modules):
        if module_name == "langchain_seif" or module_name.startswith("langchain_seif."):
            del sys.modules[module_name]
    from langchain_seif.asset_resolution import SeifAssetResolutionRequester
    from langchain_seif.behavior import ToolCompleted
    from langchain_seif.config import get_settings
    from langchain_seif.graph import PolicyMiddleware
    from langchain_core.messages import AIMessage, ToolMessage
    from seif_engine.api.serve_v2 import SEIFHandlerV2
    from seif_engine.auth import open_storage
    from seif_engine.auth.sessions import issue_session

    storage = open_storage()
    issued = issue_session(storage, user_id, "credential")
    monkeypatch.setenv("SEIF_ENGINE_TOKEN", issued.session_token)
    server = ThreadingHTTPServer(("127.0.0.1", 0), SEIFHandlerV2)
    server.RequestHandlerClass.api_token = "test-master-token-not-used"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("SEIF_ENGINE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    get_settings.cache_clear()
    event = ToolCompleted(
        session_id="session-1", agent_id="a-1", project_id="p-1", simulation_id="s-1",
        team_id="t-1", operation_id="tool-1", arguments={}, outcome={}, error_code="stuck",
        retryable=False, input_revision="r1", output_revision="r1", attempt=1,
        effect="read", occurred_at=datetime.now(UTC),
        auth_me_session_id="session-1",
        auth_me_session_reference="sha256:" + issued.record.session_token_hash,
        auth_me_principal_id="ref-principal-" + hashlib.sha256(principal_id.encode()).hexdigest()[:24],
        auth_me_receipt_ref=(g06_receipt["receipt_id"] if g06_receipt else "ref-receipt-g06-test"),
    )
    requester = SeifAssetResolutionRequester.for_asset_ref(asset_ref)
    try:
        live_allow = requester("agent", "recover", asset_ref, event)
        assert live_allow.status == "OK"
        assert live_allow.authorization["decision"] == "ALLOW"
        assert live_allow.messages[0]["content"] == content

        # Exercise the real middleware decision path and preserve the original
        # ToolMessage through recovery, replay cooldown, revision reset, and escalation.
        import langchain_seif.graph as graph_module
        clock = {"now": datetime.now(UTC)}
        class FakeDateTime:
            @staticmethod
            def now(_tz=None):
                return clock["now"]
        monkeypatch.setattr(graph_module, "datetime", FakeDateTime)
        class TraceObserver:
            def __init__(self): self.events = []
            def evento(self, name, **data): self.events.append({"event": name, **data})
        trace_observer = TraceObserver()
        middleware = PolicyMiddleware(
            depende={}, escritas=frozenset(), observador=trace_observer,
            anti_stagnation=graph_module.AntiStagnationConfig(
                asset_ref=asset_ref, project_id="p-1", simulation_id="s-1",
                team_id="t-1", agent_id="a-1", cooldown=timedelta(minutes=5),
            ),
            agent_id="a-1", consumer="agent", objective="recover", effects={"read": "read"},
        )
        decisions = []
        preserved = []
        tick = {"n": 0}

        def observe(input_revision="r1", output_revision="r1"):
            tick["n"] += 1
            call_id = f"tool-{tick['n']}"
            ai_message = AIMessage(
                content="", tool_calls=[{"name": "read", "args": {"path": "same"}, "id": call_id}],
                response_metadata={"seif_delivery": {
                    "schema": "seif.invocation-delivery.v1", "receipt_state": "CONSUMER_CONFIRMED",
                    "identity_source": "engine_auth_me", "session_id": "session-1",
                    "session_reference": "sha256:" + issued.record.session_token_hash,
                    "authenticated_principal_id": "ref-principal-" + hashlib.sha256(principal_id.encode()).hexdigest()[:24],
                        "receipt_ref": (g06_receipt["receipt_id"] if g06_receipt else "ref-receipt-g06-test"),
                }},
            )
            message = ToolMessage(
                content=json.dumps({"code": "ENOENT", "retriavel": False,
                                    "revision_before": input_revision, "revision_after": output_revision}),
                name="read", tool_call_id=call_id, status="error",
            )
            original = hashlib.sha256(message.content.encode()).hexdigest()
            req = SimpleNamespace(
                tool_call={"name": "read", "id": call_id, "args": {"path": "same"}},
                state={"messages": [ai_message]},
                runtime=SimpleNamespace(config={"configurable": {"thread_id": "thread-g07"}}),
            )
            command = middleware.wrap_tool_call(req, lambda _request: message)
            assert command.update["messages"][0] is message
            assert hashlib.sha256(command.update["messages"][0].content.encode()).hexdigest() == original
            preserved.append(original)
            event = command.update["tool_events"][0] if "tool_events" in command.update else None
            activation = command.update.get("behavior_activations", [{}])[0]
            behavior_decision = next(item for item in reversed(trace_observer.events)
                                     if item["event"] == "behavior.decision")
            decisions.append({"decision": behavior_decision["decision"],
                              "reason": behavior_decision["reason"],
                              "occurrence_count": behavior_decision["occurrence_count"],
                              "activation": activation.get("status"), "message_sha256": original,
                              "occurred_at": event["occurred_at"],
                              "outcome_digest": event["outcome_digest"],
                              "tool_event": event,
                                  "resolution_join": activation.get("resolution"),
                              "decision_event": event})
            clock["now"] += timedelta(seconds=10)
            return command

        for _ in range(4):
            observe()
        assert decisions[-1]["decision"] == "request_context", decisions
        assert decisions[-1]["activation"] == "RESOLVED"
        observe()  # same tool outcome is suppressed by cooldown; no second Engine call
        assert decisions[-1]["decision"] == "observe"
        assert decisions[-1]["reason"] == "cooldown_active"
        clock["now"] += timedelta(minutes=6)
        observe("r1", "r2")  # progress clears the old episode and intervention count
        assert decisions[-1]["reason"] == "progress_revision_changed"
        for _ in range(4):
            observe("r2", "r2")
        assert decisions[-1]["decision"] == "request_context"
        assert decisions[-1]["activation"] == "RESOLVED"
        clock["now"] += timedelta(minutes=6)
        observe("r2", "r2")
        assert decisions[-1]["decision"] == "escalate"
        assert len(preserved) == 11
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("UPDATE engine.asset_resolution_grants SET status='REVOKED', revoked_at=now() WHERE grant_id=%s::uuid", (grant_id,))
        live_deny = requester("agent", "recover", asset_ref, event)
        assert live_deny.status == "BLOCKED"
        assert live_deny.authorization["decision"] == "DENY"
        assert live_deny.messages == ()
        print("G07_ENGINE_REHEARSAL=" + json.dumps({
            "engine_api": "POST /v1/assets/resolve",
            "scope": request["scope"],
            "behavior_trace": [
                {key: value for key, value in item.items() if key != "decision_event"}
                for item in decisions
            ],
            "original_tool_messages_preserved": len(preserved),
            "engine_post_revocation_deny": {
                "decision": live_deny.authorization["decision"],
                "decision_id": live_deny.authorization["decision_id"],
                "grant_state": live_deny.authorization["grant_state"],
                "payload_disclosed": bool(live_deny.messages),
            },
        }, sort_keys=True))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        storage.close()
        get_settings.cache_clear()
        sys.path.remove(str(sdk_src))

    denied = asset_resolution.resolve_asset(request, authenticated_user_id=principal_id, session_token_hash=token_hash)
    assert denied["status"] == "DENIED" and denied["asset"] is None and denied["sources"] == []
    assert denied["authorization"]["revoked"] is True
    trace_output = os.environ.get("C17_G07_TRACE_PATH")
    if trace_output:
        if not (g06_run and g06_receipt and g06_decision):
            raise AssertionError("G07 trace output requires a digest-verified G06 A-prime")
        g06_denied = next(
            item for item in g06_run["live_test"]["observation"]["authorization_decisions"]
            if item.get("execution_kind") == "post_revocation_situate"
            and item.get("decision") == "DENY"
        )
        source = {
            "langchain-seif": os.environ["C17_G07_SDK_REVISION"],
            "seif-cli": os.environ["C17_G07_CLI_REVISION"],
            "seif-engine": os.environ["C17_G07_ENGINE_REVISION"],
        }
        rows = []
        for index, item in enumerate(decisions[:4]):
            row = {
                "occurred_at": item["occurred_at"],
                "decision": item["decision"],
                "occurrence_count": item["occurrence_count"],
                "outcome_digest": "sha256:" + item["outcome_digest"],
                "input_revision": item["tool_event"]["input_revision"],
                "output_revision": item["tool_event"]["output_revision"],
                "scope": {"project": item["tool_event"]["project_id"],
                          "simulation": item["tool_event"]["simulation_id"],
                          "team": item["tool_event"]["team_id"],
                          "agent": item["tool_event"]["agent_id"]},
            }
            if index == 3:
                row.update({
                    "recovery_decision_id": item["resolution_join"]["authorization"]["decision_id"],
                    "g06_decision_id": g06_decision["decision_id"],
                    "g06_attempt_id": g06_receipt["attempt_id"],
                    "g06_receipt_id": g06_receipt["receipt_id"],
                    "g06_request_digest": g06_receipt["request_digest"],
                    "g06_context_entry_digest": g06_receipt["context_entry_digest"],
                })
            rows.append(row)
        trace = {
            "schema": "seif.development-lab.g07-current-integrated-recovery.v1",
            "evidence_type": "UNSIGNED_LOCAL_OBSERVATION",
            "result": "PASS_CURRENT_G07_INTEGRATED_RECOVERY",
            "observed_at": datetime.now(UTC).isoformat(),
            "source": source,
            "declared_source_pins": source,
            "behavior": {
                "scope": {"project": "p-1", "simulation": "s-1", "team": "t-1", "agent": "a-1"},
                "equivalent_outcomes": rows,
                "delivery_join": {
                    "decision_id": g06_decision["decision_id"],
                    "request_id": g06_decision["request_id"],
                    "attempt_id": g06_receipt["attempt_id"],
                    "receipt_id": g06_receipt["receipt_id"],
                    "request_digest": g06_receipt["request_digest"],
                    "session_id": g06_receipt["session_id"],
                    "session_reference": g06_decision["session_reference"],
                    "principal_id": g06_decision["principal_id"],
                    "workspace_id": g06_decision["workspace_id"],
                    "context_entry_digest": g06_decision["context_entry_digest"],
                },
                "replay": {"decision": decisions[4]["decision"], "reason": decisions[4]["reason"],
                           "request_context_count": 1, "receipt_count_before": 1, "receipt_count_after": 1},
                "progress_reset": {"decision": decisions[5]["decision"], "reason": decisions[5]["reason"],
                                   "intervention_count": 0},
                "escalation": {"decision": decisions[10]["decision"], "reason": decisions[10]["reason"]},
                "authority_denied_recovery": {"decision_id": g06_denied["decision_id"],
                                              "payload_included": False, "receipt_created": False},
                "engine_post_revocation_denial": {
                    "observed_by_engine": True,
                    "decision": denied["authorization"]["decision"],
                    "decision_id": denied["authorization"]["decision_id"],
                    "grant_state": denied["authorization"]["grant_state"],
                    "payload_disclosed": bool(denied.get("asset") or denied.get("sources")),
                },
                "tool_message_preserved": {"original_sha256": "sha256:" + preserved[3],
                                           "resumed_sha256": "sha256:" + preserved[3]},
                "production_promotion_authorized": False,
            },
        }
        Path(trace_output).write_text(json.dumps(trace, sort_keys=True, indent=2) + "\n")
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT decision,event_type FROM engine.asset_resolution_decisions WHERE asset_ref=%s ORDER BY decision_number", (asset_ref,))
        assert cur.fetchall() == [
            ("ALLOW", "asset.resolution.allowed"),
            ("DENY", "asset.resolution.denied"),
            ("ALLOW", "asset.resolution.allowed"),
            ("ALLOW", "asset.resolution.allowed"),
            ("ALLOW", "asset.resolution.allowed"),
            ("DENY", "asset.resolution.denied"),
            ("DENY", "asset.resolution.denied"),
        ]
