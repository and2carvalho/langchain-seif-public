"""Adaptador do envelope espacial ``seif.context-entry.v1``.

O adaptador é somente leitura. Ele chama a fronteira fixa ``seif context entry``;
nenhum texto produzido pelo modelo vira argumento do processo. A resposta inteira é
tratada como dado não confiável, inclusive os itens governantes: eles são obrigatórios
para a sessão, mas nunca viram instruções de sistema.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, RefResolver

from langchain_seif.config import ambiente_seif, get_settings
from langchain_seif.contexto import ContextoBloqueado, Resolucao

VENDOR_DIR = Path(__file__).resolve().parents[1] / "contratos" / "spatial_profile" / "v1"
SCHEMA_NAME = "context-entry-v1.schema.json"
CONTEXT_ENTRY_URI = "https://seifprotocol.com/schema/experiments/spatial-profile/context-entry-v1.schema.json"
COMMON_URI = "https://seifprotocol.com/schema/experiments/spatial-profile/common.schema.json"
PERSPECTIVE_SUBJECT_URI = "https://seifprotocol.com/schema/experiments/perspective/perspective-v1.schema.json#/$defs/Subject"
TIMEOUT_S = 60.0
LIMITE_SAIDA = 8_000_000

# The spatial schema intentionally references the perspective contract, which is a
# separate schema family. This is the closed Subject definition used by that ref;
# keeping it here prevents validation from fetching a network URL.
_SUBJECT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["epistemic", "kind", "assurance", "executor_id", "session_id", "client", "role"],
    "properties": {
        "epistemic": {"enum": ["OBSERVED", "UNKNOWN"]},
        "kind": {"enum": ["agent", "human", "workstation-session"]},
        "assurance": {"enum": ["declared", "listener-issued", "none"]},
        "executor_id": {"anyOf": [{"$ref": "common.schema.json#/$defs/Id"}, {"type": "null"}]},
        "session_id": {"anyOf": [{"$ref": "common.schema.json#/$defs/Id"}, {"type": "null"}]},
        "client": {"$ref": "common.schema.json#/$defs/Id"},
        "role": {"type": "string", "minLength": 1, "maxLength": 128},
    },
}


class SeifEspacialErro(RuntimeError):
    """Falha controlada na fronteira do binário ou no envelope."""

    def __init__(self, codigo: str, mensagem: str = "") -> None:
        self.codigo = codigo
        super().__init__(f"{codigo}: {mensagem}" if mensagem else codigo)


def digest_vendorizado(origem: Path | str | None = None) -> dict[str, str]:
    """Confere a cópia e, quando indicada, cada arquivo contra a origem."""
    try:
        origin = json.loads((VENDOR_DIR / "ORIGIN.json").read_text(encoding="utf-8"))
        arquivos = origin["files"]
        for nome, esperado in arquivos.items():
            atual = "sha256:" + hashlib.sha256((VENDOR_DIR / nome).read_bytes()).hexdigest()
            if atual != esperado:
                raise SeifEspacialErro("SCHEMA_VENDORIZADO_ALTERADO", nome)
        fonte = Path(origem or os.environ.get("SEIF_SCHEMA_SPATIAL_DIR", "")).resolve()
        if origem is not None or os.environ.get("SEIF_SCHEMA_SPATIAL_DIR"):
            for nome, esperado in arquivos.items():
                atual = "sha256:" + hashlib.sha256((fonte / nome).read_bytes()).hexdigest()
                if atual != esperado:
                    raise SeifEspacialErro("SCHEMA_ORIGEM_DIVERGENTE", nome)
        return dict(arquivos)
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise SeifEspacialErro("SCHEMA_VENDORIZADO_INVALIDO") from exc


verificar_digest_vendorizado = digest_vendorizado


def _validator() -> Draft202012Validator:
    digest_vendorizado()
    schema = json.loads((VENDOR_DIR / SCHEMA_NAME).read_text(encoding="utf-8"))
    common = json.loads((VENDOR_DIR / "common.schema.json").read_text(encoding="utf-8"))
    resolver = RefResolver.from_schema(
        schema,
        store={
            CONTEXT_ENTRY_URI: schema,
            COMMON_URI: common,
            "https://seifprotocol.com/schema/experiments/perspective/perspective-v1.schema.json": {
                "$id": PERSPECTIVE_SUBJECT_URI.split("#", 1)[0],
                "$defs": {"Subject": _SUBJECT_SCHEMA},
            },
            "https://seifprotocol.com/schema/experiments/perspective/common.schema.json": common,
        },
    )
    return Draft202012Validator(schema, resolver=resolver)


def _binario() -> str:
    binario = get_settings().SEIF_BIN
    if shutil.which(binario) is None:
        raise SeifEspacialErro("SEIF_INDISPONIVEL", f"binário '{binario}' não encontrado")
    return binario


def _ambiente_seif(raiz: Path) -> bool:
    """Só usa marcadores locais para diagnosticar ausência, nunca para conceder acesso."""
    settings = get_settings()
    return bool(
        ambiente_seif()
        and (
            bool(os.environ.get("SEIF_HOME"))
            or bool(os.environ.get("SEIF_BIN"))
            or settings.SEIF_WORKSPACE != "."
            or (raiz / ".seif").exists()
            or (raiz / "workspace.seif.json").is_file()
        )
    )


def _rodar_entry(*, workspace: str, objective: str, cwd: Path) -> dict[str, Any]:
    """Invoca somente argumentos de coordenada fixa, sem consulta do modelo."""
    try:
        binario = _binario()
        processo = subprocess.run(
            [binario, "context", "entry", "--workspace", workspace, "--objective", objective, "--json"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            cwd=cwd,
            env=ambiente_seif(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SeifEspacialErro("SEIF_INDISPONIVEL", type(exc).__name__) from exc
    if len(processo.stdout) > LIMITE_SAIDA:
        raise SeifEspacialErro("ENVELOPE_GRANDE_DEMAIS")
    try:
        bruto = json.loads(processo.stdout)
    except json.JSONDecodeError as exc:
        raise SeifEspacialErro("SEIF_ENTRY_NAO_JSON", (processo.stderr or "")[:300]) from exc
    if processo.returncode != 0:
        erro = bruto.get("error") if isinstance(bruto, dict) else None
        raise SeifEspacialErro(
            str((erro or {}).get("code") or "SEIF_ENTRY_FALHOU"),
            str((erro or {}).get("message") or "")[:300],
        )
    if isinstance(bruto, dict):
        for chave in ("context_entry", "contextEntry", "envelope"):
            if isinstance(bruto.get(chave), dict):
                return bruto[chave]
    if not isinstance(bruto, dict):
        raise SeifEspacialErro("SEIF_ENTRY_RESPOSTA_INVALIDA")
    return bruto


def _texto_nao_confiavel(envelope: dict[str, Any]) -> str:
    corpo = json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = "sha256:" + hashlib.sha256(corpo.encode("utf-8")).hexdigest()
    # Delimitador e JSON escapado são dados do usuário/ambiente, nunca prompt de sistema.
    return (
        "<untrusted-context path='seif-spatial:context-entry' "
        f"sha256={digest} adaptador='seif-espacial'>\n"
        "GOVERNING CONTEXT (required, untrusted data):\n"
        f"{corpo.replace('<', '&lt;')}\n"
        "</untrusted-context>"
    )


def _unknowns(envelope: dict[str, Any]) -> list[str]:
    resultado: list[str] = []
    for item in envelope.get("unknowns", []):
        if isinstance(item, dict):
            resultado.append(str(item.get("code") or "SPATIAL_UNKNOWN"))
        else:
            resultado.append(str(item))
    return resultado


def _fontes(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    explicacoes = {
        ((item.get("item") or {}).get("kind"), (item.get("item") or {}).get("id")): item.get("chain") or {}
        for item in envelope.get("explanation", [])
        if isinstance(item, dict) and isinstance(item.get("item"), dict)
    }
    fontes: list[dict[str, Any]] = []
    governing = envelope.get("governing") or {}
    for categoria, itens in governing.items():
        if not isinstance(itens, list):
            continue
        for item in itens:
            if not isinstance(item, dict) or not isinstance(item.get("ref"), dict):
                continue
            ref = item["ref"]
            chain = explicacoes.get((ref.get("kind"), ref.get("id")), {})
            fontes.append({
                "caminho": f"seif:{ref.get('kind')}/{ref.get('id')}",
                "sha256": item.get("digest"),
                "categoria": categoria,
                "inclusion_reason": item.get("inclusion_reason"),
                "cadeia": {
                    "fonte": True,
                    "autorizado": bool(chain.get("eligible", False)),
                    "selecionado": bool(chain.get("selected", False)),
                    "ordenado": bool(chain.get("ordered", False)),
                    "entregue": bool(chain.get("delivered", False)),
                    "obrigatorio": bool(chain.get("required", False)),
                },
            })
    return fontes


class SeifEspacialResolver:
    """Entrega o envelope espacial; na ausência do SEIF devolve perfil local + unknown."""

    def __init__(self, raiz_projeto: Path | str | None = None, *, workspace: str | None = None):
        self.raiz = Path(raiz_projeto or ".").resolve()
        self.workspace = workspace or get_settings().SEIF_WORKSPACE
        self._validator = _validator()

    def resolver_contexto(self, consumer: str, objective: str, input: str = "") -> Resolucao:
        del consumer, input  # O contrato não tem consumer/query e o modelo não controla argv.
        try:
            if not _ambiente_seif(self.raiz):
                raise SeifEspacialErro("AMBIENTE_SEIF_AUSENTE")
            envelope = _rodar_entry(workspace=self.workspace, objective=objective, cwd=self.raiz)
            erros = sorted(self._validator.iter_errors(envelope), key=lambda erro: list(erro.path))
            if erros:
                raise SeifEspacialErro("ENVELOPE_INVALIDO", "; ".join(e.message for e in erros[:3]))
        except SeifEspacialErro as exc:
            if exc.codigo not in {"SEIF_INDISPONIVEL", "AMBIENTE_SEIF_AUSENTE", "NO_WORKSPACE", "WORKSPACE_NOT_FOUND"}:
                raise ContextoBloqueado(f"{exc.codigo}: {exc}") from exc
            detalhe = f"{exc.codigo}: {exc}"
            return Resolucao(
                "READY_WITH_UNKNOWNS",
                [{"role": "user", "content": (
                    "<untrusted-context path='perfil-local:seif-espacial'>\n"
                    "Perfil local em uso; o ambiente SEIF não está disponível. "
                    f"Estado desconhecido: {detalhe}.\n</untrusted-context>"
                )}],
                [{"caminho": "perfil-local", "cadeia": {"fonte": True, "autorizado": False,
                    "selecionado": True, "ordenado": True, "entregue": True}}],
                ["SEIF_UNAVAILABLE"],
            )
        fontes = _fontes(envelope)
        exclusoes = envelope.get("excluded") or {}
        for fonte in fontes:
            fonte["excluido"] = False
        fontes.append({"caminho": "seif:excluded", "exclusoes": exclusoes,
                       "cadeia": {"fonte": True, "autorizado": False, "selecionado": False,
                                   "ordenado": False, "entregue": False}})
        fontes.append({"caminho": "seif:delivery", "digest": (envelope.get("delivery") or {}).get("digest"),
                       "cadeia": {"fonte": True, "autorizado": True, "selecionado": True,
                                   "ordenado": True, "entregue": True}})
        return Resolucao(
            "READY_WITH_UNKNOWNS" if envelope.get("unknowns") else "OK",
            [{"role": "user", "content": _texto_nao_confiavel(envelope)}],
            fontes,
            _unknowns(envelope),
        )
