"""Contrato do protocolo SEIF como dado (S6e).

``protocolo.yaml`` diz quais superfícies do protocolo o framework reconhece e quais
**comportamentos opcionais** cada uma liga. O padrão vem do pacote (``seed/protocolo.yaml``);
o projeto pode ter o seu na raiz, escrito pelo operador com ``langchain-seif protocolo
sincronizar --de <clone-do-contrato>``.

Um comportamento só fica ativo (:func:`comportamento_ativo`) se o projeto registrou a
integração ``x-seif`` (``INTEGRACOES_PERMITIDAS``) **e** a superfície está no contrato. Sem
SEIF, nada muda e nada avisa. O contrato só liga metadado e comportamento opcional: nunca
amplia permissão, libera tool ou dispensa o aceite local.

Superfície ou comportamento desconhecido é ignorado com aviso; o leitor nunca falha por isso.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ARQUIVO = "protocolo.yaml"
SEED = Path(__file__).resolve().parent / "seed" / ARQUIVO
NAMESPACE = "x-seif"
VERSAO = 1
ESTADOS = frozenset({"candidata", "estavel"})
PROTOCOLOS_CONHECIDOS = frozenset({
    "SEIF-EVIDENCE-v1", "observation-evidence/v1", "SEIF-ENVELOPE-v1.1", "SEIF-PENDING-v1",
    "SEIF-SKILL-v1", "SEIF-PROMPT-v1", "SEIF-DELIVERY-RECEIPT-v1",
})
COMPORTAMENTOS_CONHECIDOS = frozenset({"x-seif-digest", "recibo-entrega"})
# Comportamentos que o framework sabe ligar por superfície (protocolo, perfil).
COMPORTAMENTOS_POR_SUPERFICIE: dict[tuple[str, str | None], tuple[str, ...]] = {
    ("SEIF-SKILL-v1", "agent-skills-dir/1"): ("x-seif-digest",),
    ("SEIF-DELIVERY-RECEIPT-v1", None): ("recibo-entrega",),
}
MANIFESTO = "corpus/protocol-conformance-manifest-v0.1.json"
VETORES_DE_ATIVO = "corpus/055-asset-version-identity.json"


class ProtocoloInvalido(ValueError):
    pass


@dataclass(frozen=True)
class Superficie:
    protocolo: str
    estado: str
    perfil: str | None = None
    comportamentos: tuple[str, ...] = ()


@dataclass
class Contrato:
    versao: int
    fonte: dict[str, Any]
    superficies: list[Superficie]
    origem: str
    avisos: list[str] = field(default_factory=list)

    def comportamentos(self) -> set[str]:
        return {c for s in self.superficies for c in s.comportamentos}


def _ler(dados: Any, origem: str) -> Contrato:
    if not isinstance(dados, dict) or dados.get("versao") != VERSAO:
        raise ProtocoloInvalido(f"{origem}: versao {VERSAO} esperada")
    if not isinstance(dados.get("superficies"), list):
        raise ProtocoloInvalido(f"{origem}: 'superficies' deve ser uma lista")
    avisos: list[str] = []
    superficies = []
    for item in dados["superficies"]:
        if not isinstance(item, dict) or not isinstance(item.get("protocolo"), str):
            raise ProtocoloInvalido(f"{origem}: superfície sem 'protocolo'")
        if item.get("estado") not in ESTADOS:
            raise ProtocoloInvalido(f"{origem}: estado de {item['protocolo']} deve ser candidata ou estavel")
        if item["protocolo"] not in PROTOCOLOS_CONHECIDOS:
            avisos.append(f"superfície desconhecida ignorada: {item['protocolo']}")
            continue
        comportamentos = []
        for nome in item.get("comportamentos") or []:
            if nome in COMPORTAMENTOS_CONHECIDOS:
                comportamentos.append(str(nome))
            else:
                avisos.append(f"comportamento desconhecido ignorado: {nome} ({item['protocolo']})")
        superficies.append(Superficie(item["protocolo"], item["estado"], item.get("perfil"), tuple(comportamentos)))
    fonte = dados.get("fonte") if isinstance(dados.get("fonte"), dict) else {}
    return Contrato(VERSAO, dict(fonte), superficies, origem, avisos)


def carregar_protocolo(raiz: Path | None = None) -> Contrato:
    """O contrato do projeto (``<raiz>/protocolo.yaml``) ou, sem ele, o do pacote."""
    arquivo = Path(raiz) / ARQUIVO if raiz is not None else None
    if arquivo is not None and arquivo.is_file() and not arquivo.is_symlink():
        origem, texto = ARQUIVO, arquivo.read_text(encoding="utf-8")
    else:
        origem, texto = "seed", SEED.read_text(encoding="utf-8")
    try:
        return _ler(yaml.safe_load(texto), origem)
    except yaml.YAMLError as exc:
        raise ProtocoloInvalido(f"{origem}: YAML inválido") from exc


def integracao_seif(registradas: dict[str, Any] | None = None) -> Any | None:
    """A integração registrada no namespace ``x-seif``, se houver (sem ela, o SEIF está ausente)."""
    if registradas is None:
        from langchain_seif.integracao import IntegracaoInvalida, integracoes_registradas

        try:
            registradas = integracoes_registradas()
        except IntegracaoInvalida:
            return None
    return registradas.get(NAMESPACE)


def comportamento_ativo(nome: str, raiz: Path | None = None, *, registradas: dict[str, Any] | None = None) -> bool:
    """Verdadeiro só com a integração ``x-seif`` registrada e a superfície no contrato."""
    if integracao_seif(registradas) is None:
        return False
    try:
        return nome in carregar_protocolo(raiz).comportamentos()
    except ProtocoloInvalido:
        return False


# --------------------------------------------------------------------------- sincronização


def _sha(dados: bytes) -> str:
    return "sha256:" + hashlib.sha256(dados).hexdigest()


def _commit(pasta: Path) -> str | None:
    if not (pasta / ".git").exists():
        return None
    try:
        saida = subprocess.run(["git", "-C", str(pasta), "rev-parse", "--short", "HEAD"],
                               capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return saida.stdout.strip() or None


def _superficie(protocolo: str, estado: str, perfil: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"protocolo": protocolo, "estado": estado}
    if perfil:
        item["perfil"] = perfil
    item["comportamentos"] = list(COMPORTAMENTOS_POR_SUPERFICIE.get((protocolo, perfil), ()))
    return item


def gerar_de_contrato(pasta: Path) -> dict[str, Any]:
    """Gera o conteúdo de ``protocolo.yaml`` a partir do clone do contrato do protocolo (só lê)."""
    pasta = Path(pasta)
    manifesto_bytes = (pasta / MANIFESTO).read_bytes()
    manifesto = json.loads(manifesto_bytes)
    if not isinstance(manifesto, dict) or "first_baseline_surfaces" not in manifesto:
        raise ProtocoloInvalido("manifesto de conformidade sem 'first_baseline_surfaces'")
    superficies = {s: _superficie(s, "estavel") for s in manifesto["first_baseline_surfaces"]}
    for entrada in manifesto.get("entries", []):
        protocolo = str(entrada.get("layer", "")).split("/")[0]
        if protocolo and protocolo not in superficies and not entrada.get("in_first_baseline"):
            superficies[protocolo] = _superficie(protocolo, "candidata")
    fonte: dict[str, Any] = {
        "repositorio": "contrato-do-protocolo", "commit": _commit(pasta),
        "manifesto": MANIFESTO, "manifesto_sha256": _sha(manifesto_bytes),
        "manifesto_versao": manifesto.get("protocol_conformance_manifest_version"),
    }
    vetores = pasta / VETORES_DE_ATIVO
    if vetores.is_file():
        # Identidades de ativo (skill, prompt): candidatas, fora da primeira linha de base.
        dados = vetores.read_bytes()
        corpus = json.loads(dados)
        fonte["vetores_de_ativo"] = VETORES_DE_ATIVO
        fonte["vetores_de_ativo_sha256"] = _sha(dados)
        if corpus.get("directories"):
            superficies["SEIF-SKILL-v1"] = _superficie("SEIF-SKILL-v1", "candidata", "agent-skills-dir/1")
        perfis = sorted({str(p["input"]["profile"]) for p in corpus.get("prompts", [])
                         if isinstance(p.get("input"), dict) and p["input"].get("profile")})
        for perfil in perfis:
            superficies[f"SEIF-PROMPT-v1#{perfil}"] = _superficie("SEIF-PROMPT-v1", "candidata", perfil)
    return {"versao": VERSAO, "fonte": fonte,
            "superficies": [superficies[k] for k in sorted(superficies)]}


def texto_do_contrato(dados: dict[str, Any]) -> str:
    return ("# Contrato do protocolo SEIF (S6e). Gerado por `langchain-seif protocolo sincronizar`;\n"
            "# arquivo do operador. Só liga metadado e comportamento opcional.\n"
            + yaml.safe_dump(dados, sort_keys=False, allow_unicode=True))


def gravar_contrato(raiz: Path, texto: str) -> Path:
    """Grava ``<raiz>/protocolo.yaml`` de forma atômica; recusa symlink."""
    raiz = Path(raiz).resolve()
    alvo = raiz / ARQUIVO
    if alvo.is_symlink():
        raise ProtocoloInvalido(f"{ARQUIVO} é um symlink")
    _ler(yaml.safe_load(texto), ARQUIVO)  # nunca grava um contrato que o leitor recusa
    fd, temporario = tempfile.mkstemp(dir=raiz, prefix=".protocolo-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as saida:
            saida.write(texto)
        os.replace(temporario, alvo)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)
    return alvo
