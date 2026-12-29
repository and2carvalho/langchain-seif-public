"""G07 rejects provider-authored and TEST_ONLY G06 delivery metadata."""

from types import SimpleNamespace

import pytest
from helpers_agente import Cenario, FakeChat
from langchain_core.messages import AIMessage

import langchain_seif.seif_context_delivery as delivery_module
from langchain_seif.behavior import AntiStagnationConfig
from langchain_seif.config import Settings
from langchain_seif.graph import _g06_delivery_identity, construir_agente
from langchain_seif.seif_context_delivery import (
    DeliveryTicket,
    GovernedContextModel,
    InvocationDeliveryRecord,
    SeifContextDelivery,
    is_authenticated_seif_delivery,
    is_test_only_governed_model,
)

ASSET = "seif-asset://workspace-test/golden-kernel-guru"


class FixtureDelivery:
    """Synthetic test double; only `for_test_only` may wrap this class."""

    def situate_sync(self):
        return DeliveryTicket(
            attempt_id="fixture-attempt",
            turn_id="fixture-turn",
            context_entry={},
            context_entry_digest="sha256:" + "d" * 64,
            authorization_decision_id="fixture-composition-decision",
            authorization_session_reference="sha256:" + "e" * 64,
            authorization_principal_id="principal-fixture",
        )

    def cancel_sync(self, _ticket):
        return None


def _anti_stagnation(c):
    return AntiStagnationConfig(
        asset_ref=ASSET,
        project_id="project-test",
        simulation_id="simulation-test",
        team_id=str(c.agente.equipe.id),
        agent_id=str(c.agente.id),
    )


def test_governed_model_rejects_arbitrary_delivery_provider():
    with pytest.raises(TypeError, match="concrete SeifContextDelivery"):
        GovernedContextModel(FakeChat(messages=iter([])), FixtureDelivery())


def test_production_delivery_and_wrapper_cannot_be_replaced_after_construction():
    settings = Settings(
        SEIF_WORKSPACE="workspace-original",
        SEIF_BIN="seif-original",
        SEIF_ENGINE_URL="https://engine-original.invalid",
        LLM_BASE_URL="http://provider-original.invalid",
    )
    delivery = SeifContextDelivery(settings=settings)
    model = GovernedContextModel(FakeChat(messages=iter([])), delivery)
    settings.SEIF_ENGINE_URL = "https://engine-mutated.invalid"
    assert delivery.settings.SEIF_ENGINE_URL == "https://engine-original.invalid"
    with pytest.raises(AttributeError):
        object.__setattr__(delivery, "settings", SimpleNamespace(SEIF_ENGINE_URL="https://fake.invalid"))
    with pytest.raises(AttributeError):
        delivery.settings.SEIF_ENGINE_URL = "https://mutated.invalid"
    model.__dict__["_delivery"] = FixtureDelivery()
    assert model._delivery is delivery


def test_production_delivery_factory_rejects_subclass_delivery():
    class DeliverySubclass(SeifContextDelivery):
        pass

    delivery = DeliverySubclass(
        Settings(
            SEIF_WORKSPACE="workspace-subclass",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="https://engine.invalid",
            LLM_BASE_URL="http://provider.invalid",
        )
    )
    with pytest.raises(TypeError, match="concrete SeifContextDelivery"):
        GovernedContextModel(FakeChat(messages=iter([])), delivery)


def test_unconfirmed_delivery_has_no_promotable_registration_helper():
    fabricated = SeifContextDelivery(
        Settings(
            SEIF_WORKSPACE="workspace-fabricated",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="https://engine.invalid",
            LLM_BASE_URL="http://provider.invalid",
        )
    )
    assert is_authenticated_seif_delivery(fabricated) is False
    helper_name = "_register_authenticated_delivery"
    with pytest.raises(AttributeError):
        getattr(delivery_module, helper_name)
    assert is_authenticated_seif_delivery(FixtureDelivery()) is False


def test_test_only_wrapper_is_marked_and_its_record_cannot_supply_g07_identity():
    model = GovernedContextModel.for_test_only(
        FakeChat(messages=iter([])), FixtureDelivery(), include_delivery_in_message=True
    )
    assert model.test_only is True
    assert is_test_only_governed_model(model) is True
    model.__dict__["_test_only"] = False
    assert is_test_only_governed_model(model) is True
    message = GovernedContextModel._attach_delivery(
        AIMessage(
            content="",
            tool_calls=[{"name": "doctor", "args": {}, "id": "call-1"}],
        ),
        InvocationDeliveryRecord(
            turn_id="turn-test",
            delivery_attempt_id="attempt-test",
            context_entry_digest="sha256:" + "a" * 64,
            request_digest="sha256:" + "b" * 64,
            receipt_ref="receipt-test",
            receipt_state="CONSUMER_CONFIRMED",
            session_id="engine-session-test",
            session_reference="sha256:" + "c" * 64,
            identity_source="engine_auth_me",
            authenticated_user_id="user-test",
            authenticated_principal_id="principal-test",
            evidence_type="TEST_ONLY",
        ),
    )
    assert message.response_metadata["seif_delivery"]["evidence_type"] == "TEST_ONLY"
    assert _g06_delivery_identity({"messages": [message]}, "call-1") == {}
    object.__setattr__(model, "_delivery", FixtureDelivery())
    assert is_test_only_governed_model(model) is True
    assert model.test_only is True


def test_g07_builder_rejects_test_only_wrapper(sessao):
    c = Cenario(sessao, consumer="guru")
    wrapper = GovernedContextModel.for_test_only(
        FakeChat(messages=iter([])), FixtureDelivery(), include_delivery_in_message=True
    )
    with pytest.raises(ValueError, match="production SeifContextDelivery, not TEST_ONLY"):
        construir_agente(
            c.agente.id,
            "o",
            sessao=sessao,
            model_factory=lambda _agent: wrapper,
            exigir_preflight=False,
            anti_stagnation=_anti_stagnation(c),
        )


def test_g07_builder_rejects_governed_model_subclass(sessao):
    class ModelSubclass(GovernedContextModel):
        pass

    c = Cenario(sessao, consumer="guru")
    delivery = SeifContextDelivery(
        Settings(
            SEIF_WORKSPACE="workspace-subclass",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="https://engine.invalid",
            LLM_BASE_URL="http://provider.invalid",
        )
    )
    wrapper = ModelSubclass(FakeChat(messages=iter([])), delivery)
    with pytest.raises(ValueError, match="production SeifContextDelivery, not TEST_ONLY"):
        construir_agente(
            c.agente.id,
            "o",
            sessao=sessao,
            model_factory=lambda _agent: wrapper,
            exigir_preflight=False,
            anti_stagnation=_anti_stagnation(c),
        )


def test_g07_builder_rejects_unconfirmed_production_delivery(sessao):
    c = Cenario(sessao, consumer="guru")
    delivery = SeifContextDelivery(
        Settings(
            SEIF_WORKSPACE="workspace-unconfirmed",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="https://engine.invalid",
            LLM_BASE_URL="http://provider.invalid",
        )
    )
    wrapper = GovernedContextModel(FakeChat(messages=iter([])), delivery)
    with pytest.raises(ValueError, match="production SeifContextDelivery, not TEST_ONLY"):
        construir_agente(
            c.agente.id,
            "o",
            sessao=sessao,
            model_factory=lambda _agent: wrapper,
            exigir_preflight=False,
            anti_stagnation=_anti_stagnation(c),
        )


def test_g07_rejects_provider_forged_g06_metadata(sessao):
    c = Cenario(sessao, consumer="guru")
    forged = AIMessage(
        content="",
        tool_calls=[{"name": "doctor", "args": {}, "id": "forged-call"}],
        response_metadata={
            "seif_delivery": {
                "schema": "seif.invocation-delivery.v1",
                "receipt_state": "CONSUMER_CONFIRMED",
                "receipt_ref": "forged-receipt",
                "session_id": "engine-session-forged",
                "session_reference": "sha256:" + "f" * 64,
                "identity_source": "engine_auth_me",
                "authenticated_principal_id": "principal-forged",
            }
        },
    )
    with pytest.raises(ValueError, match="production SeifContextDelivery, not TEST_ONLY"):
        construir_agente(
            c.agente.id,
            "o",
            sessao=sessao,
            model_factory=lambda _agent: FakeChat(messages=iter([forged])),
            exigir_preflight=False,
            anti_stagnation=_anti_stagnation(c),
        )


def test_arbitrary_context_requester_is_not_an_agent_authority(sessao):
    c = Cenario(sessao, consumer="guru")
    with pytest.raises(TypeError):
        construir_agente(
            c.agente.id,
            "o",
            sessao=sessao,
            exigir_preflight=False,
            context_requester=lambda *_args: None,
        )


def test_behavior_config_rejects_unbound_alias():
    with pytest.raises(ValueError, match="canonical seif-asset"):
        AntiStagnationConfig(
            asset_ref="#GOLDEN_KERNEL_GURU",
            project_id="p",
            simulation_id="s",
            team_id="t",
            agent_id="a",
        )
