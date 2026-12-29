"""Candidatos inertes e fatos de assets para o framework.

Este módulo prepara dados para revisão. Ele não ativa instruções, escolhe defaults,
executa conteúdo importado nem grava estado de governança.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal


class CandidatoInvalido(ValueError):
    """Candidato incompleto ou que viola os limites de leitura inerte."""


_SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
_MAX_TEMPLATE_BYTES = 10 * 1024 * 1024
_MAX_TEMPLATE_FILES = 200
_MAX_PROMPT_UTF8_BYTES = 262_144
_MAX_LAYER2_DOC_BYTES = 1 << 20
_SECRET = re.compile(rb"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret)\s*[:=]")


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def exportar_layer2_candidato(
    *,
    team: dict[str, Any],
    roles: list[dict[str, Any]],
    prompts: dict[str, str],
    prompt_classifications: dict[str, str] | None = None,
    skills: dict[str, dict[str, Any]],
    source_revision: str,
) -> dict[str, Any]:
    """Monta proposta Layer 2 com prompts fixados; não promete compatibilidade de protocolo.

    A proposta só inclui skills que o backend identificou com label production e digest.
    """
    if not isinstance(team, dict) or not isinstance(team.get("id"), str) or not _ID.fullmatch(team["id"]):
        raise CandidatoInvalido("equipe exige id estável")
    if not isinstance(source_revision, str) or not source_revision.strip():
        raise CandidatoInvalido("source_revision ausente")
    if not isinstance(prompts, dict) or not isinstance(skills, dict) or not isinstance(roles, list):
        raise CandidatoInvalido("roles, prompts e skills devem ser declarativos")

    prompt_refs = {}
    prompt_records = []
    classifications = prompt_classifications or {}
    for prompt_id, text in sorted(prompts.items()):
        if not _ID.fullmatch(str(prompt_id)) or not isinstance(text, str) or not text.strip():
            raise CandidatoInvalido("prompt inválido")
        classification = classifications.get(prompt_id, "INTERNAL")
        if classification not in {"PUBLIC", "INTERNAL"}:
            raise CandidatoInvalido("prompt confidencial ou sem classificação exportável")
        raw = text.encode("utf-8")
        if len(raw) > _MAX_PROMPT_UTF8_BYTES:
            raise CandidatoInvalido("prompt excede limite de 262144 bytes UTF-8")
        pin = _sha256(raw)
        prompt_refs[prompt_id] = {"id": prompt_id, "version": pin, "digest": pin}
        prompt_records.append({"id": prompt_id, "version": pin, "digest": pin,
                               "classification": classification, "content": text})

    role_records = []
    seen_roles: set[str] = set()
    for role in sorted(roles, key=lambda item: str(item.get("id", ""))):
        if not isinstance(role, dict) or not _ID.fullmatch(str(role.get("id", ""))):
            raise CandidatoInvalido("papel inválido")
        if role["id"] in seen_roles:
            raise CandidatoInvalido(f"papel duplicado: {role['id']!r}")
        seen_roles.add(role["id"])
        prompt_id = role.get("prompt_id")
        if prompt_id not in prompt_refs:
            raise CandidatoInvalido(f"prompt ausente para papel {role['id']}")
        skill_ids = role.get("skills", [])
        if not isinstance(skill_ids, list):
            raise CandidatoInvalido(f"skills inválidas para papel {role['id']}")
        fixed_skills = []
        for skill_id in sorted(set(skill_ids)):
            skill = skills.get(skill_id)
            if not isinstance(skill, dict) or skill.get("production_label") != "production":
                raise CandidatoInvalido(f"skill {skill_id!r} não tem label production")
            digest = skill.get("version_digest")
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise CandidatoInvalido(f"skill {skill_id!r} sem version_digest válido")
            fixed_skills.append({"id": skill_id, "version_digest": digest, "production_label": "production"})
        role_records.append({
            "id": role["id"], "description": str(role.get("description") or ""),
            "prompt": prompt_refs[prompt_id], "skills": fixed_skills,
        })

    body = {
        "schema": "seif.layer2.declaration.v0",
        "status": "candidate",
        "source": {"system": "langchain-seif", "revision": source_revision},
        "team": {"id": team["id"], "description": str(team.get("description") or "")},
        "roles": role_records,
        "prompts": prompt_records,
    }
    body["digest"] = _sha256(_canonical_json(body))
    if len(_canonical_json(body)) > _MAX_LAYER2_DOC_BYTES:
        raise CandidatoInvalido("declaração Layer 2 excede 1 MiB")
    return body


def gravar_candidato(path: Path | str, candidate: dict[str, Any]) -> None:
    """Grava somente um arquivo de proposta fora do store governado."""
    payload = _canonical_json(candidate) + b"\n"
    if len(payload) > _MAX_LAYER2_DOC_BYTES:
        raise CandidatoInvalido("declaração Layer 2 excede 1 MiB")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, val in pairs:
        if key in obj:
            raise CandidatoInvalido(f"chave JSON duplicada: {key!r}")
        obj[key] = val
    return obj


def ler_candidato(path: Path | str) -> dict[str, Any]:
    """Lê e verifica uma proposta criada por :func:`gravar_candidato`."""
    raw = Path(path).read_bytes()
    if len(raw) > _MAX_LAYER2_DOC_BYTES:
        raise CandidatoInvalido("declaração Layer 2 excede 1 MiB")
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_dup_pairs,
            parse_constant=lambda bad: (_ for _ in ()).throw(CandidatoInvalido(f"número inválido: {bad}")),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandidatoInvalido("proposta JSON inválida") from exc
    if not isinstance(value, dict) or value.get("schema") != "seif.layer2.declaration.v0":
        raise CandidatoInvalido("schema de proposta inválido")
    digest = value.pop("digest", None)
    if digest != _sha256(_canonical_json(value)):
        raise CandidatoInvalido("digest da proposta divergente")
    value["digest"] = digest
    return value


def importar_template_candidato(root: Path | str, *, source: str, license: str) -> dict[str, Any]:
    """Lê um diretório como candidato inerte; scripts são bytes, nunca executados."""
    base = Path(root)
    if base.is_symlink() or not base.is_dir():
        raise CandidatoInvalido("origem deve ser um diretório real")
    if not isinstance(source, str) or not source.strip() or not isinstance(license, str) or not license.strip():
        raise CandidatoInvalido("source e license são obrigatórios")
    files = []
    total = 0
    for path in sorted(base.rglob("*")):
        if path.is_symlink():
            raise CandidatoInvalido("symlinks não são aceitos")
        if not path.is_file():
            continue
        relative = path.relative_to(base).as_posix()
        pure = PurePosixPath(relative)
        if pure.is_absolute() or ".." in pure.parts or "\\" in relative:
            raise CandidatoInvalido("caminho de arquivo inválido")
        if any(part.lower() in {".env", "secrets", "credentials"} for part in pure.parts):
            raise CandidatoInvalido("arquivo de credencial não aceito")
        raw = path.read_bytes()
        total += len(raw)
        if total > _MAX_TEMPLATE_BYTES or len(files) >= _MAX_TEMPLATE_FILES:
            raise CandidatoInvalido("template excede os limites de importação")
        if _SECRET.search(raw):
            raise CandidatoInvalido("template contém marcador de segredo")
        files.append({"path": relative, "digest": _sha256(raw), "size": len(raw),
                      "content_base64": base64.b64encode(raw).decode("ascii")})
    if not files:
        raise CandidatoInvalido("template vazio")
    content = {"source": source, "license": license, "files": files}
    return {
        "schema": "seif.template-import.candidate.v0", "state": "candidate",
        "source": source, "license": license, "digest": _sha256(_canonical_json(content)),
        "files": files, "execution": "never-on-import", "activation": "requires-governed-review-and-label",
    }


def selecionar_modelo_governanca(
    model: dict[str, Any], *, required_capabilities: set[str],
) -> dict[str, Any]:
    """Valida compatibilidade declarada sem adotar políticas do catálogo."""
    if not isinstance(model, dict) or not _ID.fullmatch(str(model.get("id", ""))):
        raise CandidatoInvalido("modelo de governança exige id")
    capabilities = model.get("capabilities")
    if not isinstance(capabilities, list) or not all(isinstance(item, str) for item in capabilities):
        raise CandidatoInvalido("capabilities deve ser uma lista declarada")
    missing = sorted(required_capabilities - set(capabilities))
    if missing:
        raise CandidatoInvalido("modelo incompatível: " + ", ".join(missing))
    return {"id": model["id"], "compatible": True, "missing": [], "selection": "proposal"}


def default_eligibility(asset: dict[str, Any]) -> dict[str, Any]:
    """Determina elegibilidade declarada para default; não promove nem empacota assets."""
    required = ("decision_id", "decision_digest", "version_digest", "release_digest", "package_digest")
    complete = all(isinstance(asset.get(key), str) and _SHA256.fullmatch(asset[key])
                   for key in ("decision_digest", "version_digest", "release_digest", "package_digest"))
    complete = complete and isinstance(asset.get("decision_id"), str) and bool(asset["decision_id"].strip())
    ready = (complete and asset.get("decision_status") == "RATIFIED"
             and asset.get("production_label") == "production")
    return {
        "eligible": bool(ready), "missing": [key for key in required if key not in asset],
        "requires": ["ratified_decision", "production_label", "release", "package"],
    }


def freshness(observed_at: str | None, *, max_age_seconds: int | None, now: datetime | None = None) -> str:
    """Calcula freshness só quando o backend fornece observação e limite válidos."""
    if not isinstance(observed_at, str) or max_age_seconds is None or max_age_seconds < 0:
        return "unknown"
    try:
        observed = datetime.fromisoformat(observed_at)
    except (AttributeError, TypeError, ValueError):
        return "unknown"
    if observed.tzinfo is None:
        return "unknown"
    current = now or datetime.now(UTC)
    return "stale" if (current - observed).total_seconds() > max_age_seconds else "fresh"


def suggestion(kind: Literal["deterministic", "llm"], *, text: str, reasons: list[str]) -> dict[str, Any]:
    """Mantém a origem do conselho explícita e sem misturar os dois tipos."""
    if not text.strip():
        raise CandidatoInvalido("sugestão vazia")
    return {"kind": kind, "text": text, "reasons": list(reasons), "state": "suggestion"}


def proposal(suggestion_value: dict[str, Any], *, backend_revision: str) -> dict[str, Any]:
    """Cria proposta revisável sem aplicar alterações."""
    if suggestion_value.get("state") != "suggestion" or not backend_revision:
        raise CandidatoInvalido("sugestão ou revisão do backend inválida")
    return {"state": "review-required", "backend_revision": backend_revision,
            "suggestion": dict(suggestion_value), "applied": False}


def ui_fact(value: Any = None, *, present: bool) -> dict[str, Any]:
    """Projeção de UI: ausencia do backend permanece unknown, sem inferência."""
    return {"state": "known", "value": value} if present and value is not None else {
        "state": "unknown", "value": None,
    }
