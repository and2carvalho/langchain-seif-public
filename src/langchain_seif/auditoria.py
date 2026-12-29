"""Porta ``Auditoria`` e o adaptador ``arquivo`` (JSON Lines), sem segredos (S8a)."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from langchain_seif.contexto import _SEGREDOS, verificar_adaptador
from langchain_seif.observabilidade import Observador
from langchain_seif.policy import Adaptadores

# Nomes de campo que nunca vão ao registro: credenciais, documentos pessoais e conteúdo.
_CHAVE_SENSIVEL = re.compile(
    r"(?i)token|secret|segredo|senha|password|passwd|api[_-]?key|chave|credencia|"
    r"authori[sz]|autoriza|cookie|session[_-]?id|\bcpf\b|cnpj|^cpf|^rg$|"
    r"prompt|texto|mensagem|message|conteudo|content|^input|^output|^body|^args|argumento"
)
# Valores com forma de credencial, mesmo sob um nome inocente.
_VALOR_SENSIVEL = re.compile(
    r"(?i)\bbearer\s+\S+|\bbasic\s+[A-Za-z0-9+/=]{8,}|"
    r"\beyJ[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]*){0,2}|"  # JWT
    r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b|\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b"  # CPF, CNPJ
)
LIMITE_TEXTO = 500

# Campos permitidos por evento. Evento declarado descarta o que não estiver na lista.
_CONTEXTO_AGENTE = ("chat_id", "consumer")
# Aprovações (S22): só ids, estado, digest e quem decidiu; nunca o payload nem o token.
_CAMPOS_APROVACAO = (
    "aprovacao_id", "chat_id", "call_id", "tool", "estado", "payload_digest", "aprovador_id", "codigo",
)
CAMPOS_POR_EVENTO: dict[str, tuple[str, ...]] = {
    "execucao.registrada": ("chat_id", "execucao_id", "digest", "chamadas"),
    "mcp.executar_comando": ("comando_id", "tool", "ok", "codigo", "chamador"),
    "mcp.importar_fonte": ("fonte_id", "importadas", "chamador"),
    "mcp.proposta_classificacao": ("comando_id", "efeito", "aprovacao", "chamador"),
    "chat.criado": ("chat_id", "equipe_id", "objetivo", "thread_id", "snapshot_digest", "agentes"),
    "chat.preflight_bloqueado": ("equipe_id", "objetivo", "agentes"),
    "chat.snapshot_divergente": ("chat_id", "componentes"),
    "chat.mensagem_humana": ("chat_id", "para"),
    "chat.handoff": ("chat_id", "de", "para", "referencias", "salto"),
    "chat.cadeia_estourada": ("chat_id", "consumer", "limite"),
    "agente.preflight_bloqueado": (*_CONTEXTO_AGENTE, "agente_id", "codigos"),
    "agente.chamada_recusada": (*_CONTEXTO_AGENTE, "tool", "faltam"),
    "agente.escrita_despachada": (*_CONTEXTO_AGENTE, "tool", "call_id", "passo"),
    "agente.escrita_recusada": (*_CONTEXTO_AGENTE, "tool", "call_id", "passo"),
    "agente.limite_chamadas": (*_CONTEXTO_AGENTE, "tool", "call_id"),
    "agente.limite_passos": _CONTEXTO_AGENTE,
    "agente.langfuse_desligado": (*_CONTEXTO_AGENTE, "motivo"),
    "auditoria.seif_journal_falhou": ("evento_original", "motivo"),
    "room.mensagem_recebida": ("consumer", "de", "chain_id", "mensagem_id"),
    "room.resposta_enviada": ("consumer", "para", "chain_id", "mensagem_id"),
    "room.cadeia_estourada": ("consumer", "chain_id", "limite"),
    "agente.skill_resolvida": (*_CONTEXTO_AGENTE, "skill", "fonte", "modo", "rotulo", "versao", "digest"),
    "fluxo.gravado": ("fluxo", "digest_anterior", "digest"),
    "fluxo.removido": ("fluxo", "digest_anterior"),
    "perfil.alterado": ("perfil", "acao"),
    "ligacao.alterada": ("capacidade", "tool", "acao"),
    "pacote.importado": ("equipe", "tools_novas", "tools_existentes", "fluxos_pendentes"),
    "aprovacao.solicitada": _CAMPOS_APROVACAO,
    "aprovacao.decidida": _CAMPOS_APROVACAO,
    "aprovacao.consumida": _CAMPOS_APROVACAO,
    "aprovacao.recusada": _CAMPOS_APROVACAO,
    "aprovacao.autoaprovacao_recusada": (*_CAMPOS_APROVACAO, "papel"),
    "daemon.pedido": ("acao", "capacidade", "razao", "resultado"),
}


class Auditoria(Protocol):
    def registrar(self, evento: str, **dados: Any) -> None: ...


def linha_saneada(evento: str, dados: dict[str, Any]) -> dict[str, Any]:
    """Aplica os campos permitidos do evento e o saneamento; comum a todos os adaptadores."""
    permitidos = CAMPOS_POR_EVENTO.get(evento)
    descartados: list[str] = []
    if permitidos is not None:
        descartados = sorted(k for k in dados if k not in permitidos)
        dados = {k: v for k, v in dados.items() if k in permitidos}
    linha: dict[str, Any] = {"evento": evento, **{k: sanear(v, chave=k) for k, v in dados.items()}}
    if descartados:
        linha["campos_descartados"] = descartados
    return linha


def sanear(valor: Any, *, chave: str = "") -> Any:
    """Remove segredos e limita o tamanho: o registro é para rastrear, não para guardar conteúdo."""
    if chave and _CHAVE_SENSIVEL.search(chave):
        return "[removido]"
    if isinstance(valor, dict):
        return {str(k): sanear(v, chave=str(k)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple, set, frozenset)):
        return [sanear(v) for v in valor]
    if isinstance(valor, (bool, int, float)) or valor is None:
        return valor
    texto = str(valor)
    if _SEGREDOS.search(texto) or _VALOR_SENSIVEL.search(texto):
        return "[removido]"
    return texto if len(texto) <= LIMITE_TEXTO else texto[:LIMITE_TEXTO] + "…"


class AuditoriaDesligada:
    def registrar(self, evento: str, **dados: Any) -> None:
        return None


class AuditoriaArquivo:
    """Uma linha JSON por evento, em ``.langchain-seif/auditoria.jsonl`` (só acrescenta)."""

    def __init__(self, caminho: Path):
        self.caminho = Path(caminho)

    def registrar(self, evento: str, **dados: Any) -> None:
        linha = {"quando": datetime.now(UTC).isoformat(), **linha_saneada(evento, dados)}
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        texto = json.dumps(linha, ensure_ascii=False, sort_keys=True) + "\n"
        # O_APPEND torna cada escrita de uma linha atômica entre processos.
        descritor = os.open(self.caminho, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(descritor, texto.encode("utf-8"))
        finally:
            os.close(descritor)

    def ler(self) -> list[dict[str, Any]]:
        if not self.caminho.is_file():
            return []
        return [json.loads(linha) for linha in self.caminho.read_text(encoding="utf-8").splitlines()]


class AuditoriaSeifJournal:
    """``seif gov journal append`` no workspace SEIF, com a linha saneada em ``--note``.

    O journal do SEIF é histórico operacional encadeado por hash. Se o ``seif`` falhar,
    o registro não se perde: vai ao arquivo local com o motivo (``reserva``).
    """

    LIMITE_NOTA = 900
    FALHAS = ("bloqueado", "estourada", "divergente", "recusada")

    def __init__(self, workspace: Path, reserva: Auditoria | None = None):
        self.workspace = workspace
        self.reserva = reserva or AuditoriaDesligada()

    def registrar(self, evento: str, **dados: Any) -> None:
        from langchain_seif.seif_cli import SeifIndisponivel, executar_seif

        linha = linha_saneada(evento, dados)
        nota = json.dumps(linha, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(nota) > self.LIMITE_NOTA:
            nota = nota[: self.LIMITE_NOTA] + "…"
        argumentos = [
            "--workspace", str(self.workspace), "--actor", "langchain-seif",
            "--action", evento, "--verb", "langchain-seif auditoria",
            "--outcome", "failure" if any(f in evento for f in self.FALHAS) else "observation",
            "--note", nota,
        ]
        for chave in ("snapshot_digest", "thread_id"):
            valor = linha.get(chave)
            if isinstance(valor, str) and valor and valor != "[removido]":
                argumentos += ["--evidence", f"{chave}={valor}"]
        try:
            executar_seif(["gov", "journal", "append"], argumentos)
        except (SeifIndisponivel, PermissionError) as exc:
            self.reserva.registrar(
                "auditoria.seif_journal_falhou", evento_original=evento, motivo=str(exc)[:200]
            )
            self.reserva.registrar(evento, **dados)


class ObservadorDeAuditoria:
    """Leva os eventos do agente (``Observador``) para a auditoria, prefixados por ``agente.``."""

    def __init__(self, auditoria: Auditoria, **contexto: Any):
        self.auditoria = auditoria
        self.contexto = contexto

    def evento(self, nome: str, **dados: Any) -> None:
        self.auditoria.registrar(f"agente.{nome}", **self.contexto, **dados)


class ObservadorComposto:
    def __init__(self, *observadores: Observador):
        self.observadores = observadores

    def evento(self, nome: str, **dados: Any) -> None:
        for observador in self.observadores:
            observador.evento(nome, **dados)


def criar_auditoria(adaptadores: Adaptadores | dict[str, Any] | None, raiz: Path | None) -> Auditoria:
    """Escolhe o adaptador da equipe; um adaptador ausente falha, não é trocado."""
    config = (
        adaptadores
        if isinstance(adaptadores, Adaptadores)
        else Adaptadores.model_validate(adaptadores or {})
    )
    verificar_adaptador("auditoria", config.auditoria)
    if config.auditoria == "desligado":
        return AuditoriaDesligada()
    if raiz is not None:
        from langchain_seif.config import pasta_estado

        local: Auditoria = AuditoriaArquivo(pasta_estado(raiz) / "auditoria.jsonl")
    else:
        local = AuditoriaDesligada()
    if config.auditoria == "seif-journal":
        from langchain_seif.seif_cli import workspace_seif

        return AuditoriaSeifJournal(workspace_seif(), reserva=local)
    return local
