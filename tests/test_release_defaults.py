"""Tests for pinning LANGCHAIN-SEIF-DEFAULTS-v1 items inside ReleaseManifest (#16)."""

from __future__ import annotations

import pytest

from langchain_seif.defaults import load_default_collection
from langchain_seif.release import calcular_digest_release, criar_release_manifest, runtime_atual
from langchain_seif.release_build import ReleaseRecusado, _defaults_do_release

PINNED_DIGEST = "sha256:0a8f14f6ee6aa6a1c5ccd0d4f33d03899b4b0cf026d9f8b42dafcd2a4e1c0824"


def test_defaults_ref_empty_omitted_and_pinned_binds_digest() -> None:
    base_kwargs = {
        "projeto": "exemplo",
        "equipe": "equipe-a",
        "policy_digest": "sha256:" + "b" * 64,
        "runtime": runtime_atual(seif="1.0.0"),
    }
    sem_defaults = criar_release_manifest(**base_kwargs)
    assert "defaults" not in sem_defaults.model_dump(mode="json")

    refs = _defaults_do_release(PINNED_DIGEST, ["seif-context-cascade"])
    assert len(refs) == 1
    assert refs[0]["id"] == "seif-context-cascade"
    assert refs[0]["collection_digest"] == PINNED_DIGEST
    assert refs[0]["classification"] == "INTERNAL"
    assert refs[0]["decision_id"].startswith("decision-")

    com_defaults = criar_release_manifest(**base_kwargs, defaults=refs)
    assert "defaults" in com_defaults.model_dump(mode="json")
    assert calcular_digest_release(com_defaults) != calcular_digest_release(sem_defaults)


def test_defaults_do_release_fails_closed() -> None:
    with pytest.raises(ReleaseRecusado, match="defaults_digest"):
        _defaults_do_release(None, ["seif-context-cascade"])

    with pytest.raises(ReleaseRecusado):
        _defaults_do_release("sha256:" + "0" * 64, None)

    collection = load_default_collection(expected_digest=PINNED_DIGEST)
    assert collection.digest == PINNED_DIGEST
    with pytest.raises(ReleaseRecusado):
        _defaults_do_release(PINNED_DIGEST, ["nao-existe"])


def test_verificar_defaults_do_release_rejeita_divergencia() -> None:
    from langchain_seif.runtime import ReleaseAdulterado, _verificar_defaults_do_release

    refs = _defaults_do_release(PINNED_DIGEST, ["seif-context-cascade"])
    base_kwargs = {
        "projeto": "exemplo",
        "equipe": "equipe-a",
        "policy_digest": "sha256:" + "b" * 64,
        "runtime": runtime_atual(seif="1.0.0"),
    }
    ok_manifest = criar_release_manifest(**base_kwargs, defaults=refs)
    _verificar_defaults_do_release(ok_manifest)

    tampered_refs = [dict(refs[0], license="PROPRIETARY")]
    bad_manifest = criar_release_manifest(**base_kwargs, defaults=tampered_refs)
    with pytest.raises(ReleaseAdulterado, match="divergente"):
        _verificar_defaults_do_release(bad_manifest)
