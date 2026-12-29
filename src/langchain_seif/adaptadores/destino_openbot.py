"""Integração ``x-openbot`` (S20): destino de execução OpenBot, só como proposta.

Exporta **o pacote ``seif.openbot-pack.v1``** do exportador real do workstation
(``runtime/engine/openbot-portability.mjs`` e ``docs/openbot-portability.md``): um mapa de caminho
relativo → texto, gravado como pasta, **um pacote por exportação** (a equipe inteira, não um por
consumer):

- ``openbot-pack.json``: manifesto com ``format``, ``exportedAt``, ``source``, ``project``,
  ``team``, ``agents``, ``flows``, ``routines`` e ``notes`` (as mesmas chaves, na mesma ordem);
- ``README.md``;
- ``agents/<id>/AGENT.md`` (as instruções) e ``agents/<id>/context.json`` (``member``, ``title``,
  ``role``, ``glyph``, ``abilities``, ``areas``, ``openbotAgent``), um agente por consumer;
- ``.langchain-seif/<consumer>.json``: o que é só deste framework (estado ``proposta``, digest do
  release, tools, observação), fora dos arquivos do formato e oculto para o importador do pacote.

Diferenças do exportador real, todas por falta do dado: não há ``team.yaml``, então ``flows`` e
``routines`` saem vazios, ``team.lead``/``language``/``timezone`` são ``null`` e ``project.id`` é
``null``; não há áreas de conhecimento, então ``areas`` é vazio, ``AGENT.md`` diz que nenhuma área
está ligada e não há ``shared/``; ``abilities`` fica vazio (o pacote não carrega tools do release).
``openbotAgent`` vem de ``referencia`` em ``x-openbot`` quando ela tem a forma aceita pelo pacote.
O modo (``hospedado``, ``ponte``, ``incorporado``) só entra no arquivo lateral: o pacote é dado
puro (camada 1) e não tem ponte nem recibo (a observação de entrega é outra camada).

Limites do formato, aplicados na exportação e na importação: 200 arquivos, 10 MiB no total e
1 MiB por arquivo. O formato **não foi conferido contra o OpenBot** (cujo formato interno não é
documentado): é o contrato de interoperação do workstation. Importar lê só o pacote em pasta; o
importador completo (ZIP, JSON, áreas, rotinas) é o da S21.

Registro pelo operador: ``INTEGRACOES_PERMITIDAS=["langchain_seif.adaptadores.destino_openbot:OpenBot"]``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from langchain_seif import destinos as _d
from langchain_seif.adaptadores.destino_base import (
    AdaptadorDestino,
    Opcoes,
    digest_da_arvore,
    ler_arvore,
    sidecar_de,
    varrer_texto,
)

PACOTE = "seif.openbot-pack.v1"
MANIFESTO = "openbot-pack.json"
FONTE = "langchain-seif"
LIMITE_PASTAS = 100
LIMITE_ARQUIVOS = 200
LIMITE_TOTAL = 10 * 1024 * 1024
LIMITE_ARQUIVO = 1024 * 1024
CHAVES_DO_MANIFESTO = ("format", "exportedAt", "source", "project", "team", "agents", "flows", "routines", "notes")
_REFERENCIA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")
NOTAS_DO_FORMATO = (
    "Each folder under agents/ is one OpenBot agent: create it in OpenBot and paste AGENT.md as its instructions.",
    ("The flows and routines below describe how the team hands work over and what runs on a schedule. "
     "Recreate routines in OpenBot if you want them to run there."),
    ("Credentials, API keys, message history and connected data are never exported; set them up again where "
     "they are used."),
)
NOTAS = (
    *NOTAS_DO_FORMATO,
    ("A chat typed directly in OpenBot does not reach langchain-seif and cannot be audited. To keep the release's "
     "context, approvals and audit, start the work in langchain-seif and let it hand off."),
    ("This pack is a proposal generated from a langchain-seif release. It has no flows, routines or knowledge "
     "areas, and the release's tools do not cross. It was not checked against OpenBot."),
)
_FALLBACK = "Do the work of {titulo} using only the knowledge you are given; cite your sources; never invent facts."
BOUNDARY = (
    "You work on behalf of the project. Anything that leaves the company (a message, a published post) is a "
    "proposal for the founder to approve — never send it yourself. When this project is governed by "
    "langchain-seif, start the work there so its release, approvals and audit are kept; a chat typed directly "
    "here does not reach it."
)


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, indent=2) + "\n"


def _linha(valor: Any, limite: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(valor or ""))).strip()[:limite]


def _resumo(instrucoes: str) -> str:
    for linha in instrucoes.splitlines():
        texto = _linha(linha, 240)
        if texto and not texto.startswith("#"):
            return texto
    return ""


def agent_md(*, titulo: str, equipe: str, papel: str, instrucoes: str) -> str:
    """``AGENT.md`` com os títulos do exportador real; sem áreas de conhecimento ligadas."""
    return "\n".join([
        f"# {titulo}",
        "",
        f"You are {titulo}. {papel}".strip(),
        "",
        f"You are a member of the “{equipe}” team, ported from langchain-seif. {papel}".strip(),
        "",
        "## How you work",
        "",
        instrucoes.strip() or _FALLBACK.format(titulo=titulo),
        "",
        "## The knowledge you may read",
        "",
        "- (No areas are bound to this agent yet.)",
        "",
        "## Boundary",
        "",
        BOUNDARY,
        "",
    ])


def readme_md(m: dict[str, Any]) -> str:
    agentes = "\n".join(
        f"- **{a['title']}** — folder `{a['folder']}`"
        + (f" (mapped to OpenBot agent `{a['openbotAgent']}`)" if a["openbotAgent"] else "") + f": {a['role'] or ''}"
        for a in m["agents"])
    return "\n".join([
        f"# {m['team']['name']} — OpenBot pack",
        "",
        (f"Exported from langchain-seif on {m['exportedAt']}. This package carries the team to OpenBot as separate "
         "agents. It is a proposal, not checked against OpenBot."),
        "",
        "## Agents (one per folder)",
        "",
        agentes,
        "",
        "For each agent: in OpenBot create an agent and paste that folder’s `AGENT.md` as its instructions.",
        "",
        "## How the team hands work over",
        "",
        "- (No hand-off flows.)",
        "",
        "## Routines (scheduled work)",
        "",
        "- (No routines.)",
        "",
        "## What does not cross automatically",
        "",
        "\n".join(f"- {n}" for n in m["notes"]),
        "",
    ])


class OpenBot(AdaptadorDestino):
    nome = "openbot"

    # ---- exportação ----------------------------------------------------------

    def _renderizar_todos(self, envelopes: list[dict[str, Any]], opcoes: Opcoes) -> dict[str, str]:
        if not envelopes:
            raise _d.DestinoRecusado("nenhum consumer para exportar")
        if len(envelopes) > LIMITE_PASTAS:
            raise _d.DestinoRecusado("consumers demais para um pacote")
        liberacao = envelopes[0]["release"]
        arquivos: dict[str, str] = {}
        agentes = []
        for envelope in envelopes:
            consumer = envelope["consumer"]
            if not _d.ID_CONSUMER.match(consumer):
                raise _d.DestinoRecusado(f"consumer com id fora do formato do pacote: {consumer!r}")
            titulo = _linha(envelope["agente"]["nome"], 40) or consumer
            instrucoes = envelope["agente"]["instrucoes"]
            papel = _resumo(instrucoes)
            referencia = envelope.get("referencia")
            extras = ["tools do release não cruzam: o pacote não carrega tools (abilities vazio)",
                      "sem áreas de conhecimento, fluxos nem rotinas: o release não os tem"]
            if referencia is not None and not _REFERENCIA.match(referencia):
                referencia = None
                extras.append("referencia fora da forma aceita pelo pacote: openbotAgent null")
            pasta = f"agents/{consumer}"
            arquivos[f"{pasta}/AGENT.md"] = agent_md(
                titulo=titulo, equipe=_linha(liberacao["equipe"], 80), papel=papel, instrucoes=instrucoes)
            arquivos[f"{pasta}/context.json"] = _json({
                "member": consumer, "title": titulo, "role": papel, "glyph": "🤖", "abilities": [], "areas": [],
                "openbotAgent": referencia})
            agentes.append({"id": consumer, "title": titulo, "role": papel, "folder": pasta,
                            "openbotAgent": referencia})
            arquivos.update(self._lateral(envelope, extras))
        manifesto = {
            "format": PACOTE, "exportedAt": opcoes.exportado_em, "source": FONTE,
            "project": {"id": None, "name": _linha(liberacao["projeto"], 100)},
            "team": {"name": _linha(liberacao["equipe"], 80), "lead": None, "language": None, "timezone": None},
            "agents": agentes, "flows": [], "routines": [], "notes": list(NOTAS),
        }
        arquivos[MANIFESTO] = _json(manifesto)
        arquivos["README.md"] = readme_md(manifesto)
        self._conferir_limites({r: t for r, t in arquivos.items() if not r.startswith(".")})
        return arquivos

    @staticmethod
    def _conferir_limites(pacote: dict[str, str]) -> None:
        tamanhos = {r: len(t.encode("utf-8")) for r, t in pacote.items()}
        if len(pacote) > LIMITE_ARQUIVOS or sum(tamanhos.values()) > LIMITE_TOTAL:
            raise _d.DestinoRecusado(f"o pacote passa do limite de {LIMITE_ARQUIVOS} arquivos ou 10 MiB")
        grande = next((r for r, n in sorted(tamanhos.items()) if n > LIMITE_ARQUIVO), None)
        if grande:
            raise _d.DestinoRecusado(f"{grande} passa de 1 MiB (limite do pacote)")

    # ---- importação ----------------------------------------------------------

    def _ler(self, origem: Path) -> list[dict[str, Any]]:
        if origem.is_symlink():
            raise _d.DestinoRecusado(f"origem é symlink: {origem.name}")
        if not (origem / MANIFESTO).is_file():
            if not origem.is_dir():
                raise _d.DestinoRecusado(f"origem inexistente: {origem.name}")
            return []
        arquivos = ler_arvore(origem, max_arquivos=LIMITE_ARQUIVOS + LIMITE_PASTAS)
        publicos = {r: d for r, d in arquivos.items() if not r.startswith(".")}
        if (len(publicos) > LIMITE_ARQUIVOS or any(d is None for d in publicos.values())
                or sum(len(d) for d in publicos.values() if d is not None) > LIMITE_TOTAL):
            raise _d.DestinoRecusado("o pacote passa dos limites do formato (200 arquivos, 10 MiB, 1 MiB por arquivo)")
        for relativo, dados in sorted(arquivos.items()):
            if dados is not None:
                varrer_texto(relativo, dados.decode("utf-8", errors="replace"))
        manifesto = self._json_de(arquivos[MANIFESTO], MANIFESTO)
        if manifesto.get("format") != PACOTE:
            raise _d.DestinoRecusado(f"esperado format {PACOTE}, veio {manifesto.get('format')!r}")
        agentes = manifesto.get("agents")
        if not isinstance(agentes, list) or len(agentes) > LIMITE_PASTAS:
            raise _d.DestinoRecusado("agents do manifesto malformado ou em excesso")
        gerais: list[str] = []
        if manifesto.get("flows"):
            gerais.append("openbot:fluxos:so_descritos_nunca_aplicados")
        if manifesto.get("routines"):
            gerais.append("openbot:rotinas:so_descritas_nunca_habilitadas")
        compartilhados = [r for r in publicos if r.startswith("shared/")]
        if compartilhados:
            gerais.append(f"openbot:shared:{len(compartilhados)}_arquivos_sem_dono")
        digest = digest_da_arvore(arquivos)
        lidos = []
        for bruto in agentes:
            lido = self._ler_agente(bruto, arquivos, digest, lidos, gerais)
            if lido is not None:
                lidos.append(lido)
        if lidos:
            lidos[0]["ignorados"] += gerais
        return lidos

    @staticmethod
    def _json_de(dados: bytes | None, relativo: str) -> dict[str, Any]:
        if dados is None:
            raise _d.DestinoRecusado(f"{relativo} grande demais")
        try:
            doc = json.loads(dados.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise _d.DestinoRecusado(f"JSON ilegível: {relativo}") from exc
        if not isinstance(doc, dict):
            raise _d.DestinoRecusado(f"JSON deve ser um objeto: {relativo}")
        return doc

    def _ler_agente(
        self, bruto: Any, arquivos: dict[str, bytes | None], digest: str, anteriores: list[dict[str, Any]],
        gerais: list[str],
    ) -> dict[str, Any] | None:
        identificador = bruto.get("id") if isinstance(bruto, dict) else None
        if not isinstance(identificador, str) or not _d.ID_CONSUMER.match(identificador):
            gerais.append("openbot:agente:id_fora_do_formato")
            return None
        if any(a["consumer"] == identificador for a in anteriores):
            raise _d.DestinoRecusado(f"agente repetido no manifesto: {identificador}")
        pasta = f"agents/{identificador}"
        ignorados: list[str] = []
        avisos: list[str] = []
        instrucoes = arquivos.get(f"{pasta}/AGENT.md")
        if bruto.get("folder") != pasta or not instrucoes or not instrucoes.strip():
            gerais.append(f"openbot:agente:{identificador}:sem_pasta_ou_instrucoes")
            return None
        contexto: dict[str, Any] = {}
        if arquivos.get(f"{pasta}/context.json") is not None:
            contexto = self._json_de(arquivos[f"{pasta}/context.json"], f"{pasta}/context.json")
            if contexto.get("member") != identificador:
                gerais.append(f"openbot:agente:{identificador}:contexto_de_outro_membro")
                return None
        if contexto.get("abilities"):
            ignorados.append(f"openbot:capacidades:{identificador}:rotulos_sem_autoridade")
        if contexto.get("areas"):
            ignorados.append(f"openbot:areas:{identificador}:rotulos_sem_conteudo")
        if bruto.get("openbotAgent") or contexto.get("openbotAgent"):
            ignorados.append(f"openbot:agente_externo:{identificador}")
        lateral = self._ler_lateral(arquivos, identificador, avisos)
        envelope = {**(lateral or {}), "consumer": identificador}
        lido = self._de_envelope(envelope, digest.encode(), instrucoes=instrucoes.decode("utf-8", errors="replace"))
        lido["ignorados"] += ignorados
        lido["avisos"] += avisos
        lido["bruto"] = {"agente": bruto, "context.json": contexto, "lateral": lateral}
        return lido


__all__ = ["OpenBot", "sidecar_de"]
