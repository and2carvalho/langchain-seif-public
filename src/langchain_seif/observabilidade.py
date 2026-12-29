"""Configuração de execução e eventos de observabilidade (S7a).

O Langfuse é opcional: o módulo só é importado se o agente pedir o provedor e todas as
variáveis de ambiente declaradas em ``chaves_env`` existirem.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_seif.models import AgenteClasse, Objetivo
from langchain_seif.policy import Observabilidade, digest_policy
from langchain_seif.projects import get_project_root
from langchain_seif.services.perfis import politica_do_objetivo


@dataclass(frozen=True)
class ChatRef:
    """Referência mínima a um chat (a tabela ``chat`` chega na S8)."""

    thread_id: str
    snapshot_digest: str = ""
    usuario: str | None = None

    @classmethod
    def de_chat(cls, chat: Any, usuario: str | None = None) -> ChatRef:
        """A referência vem da linha da tabela ``chat`` (S8a)."""
        return cls(thread_id=chat.thread_id, snapshot_digest=chat.snapshot_digest, usuario=usuario)


class Observador(Protocol):
    def evento(self, nome: str, **dados: Any) -> None: ...


class ObservadorNulo:
    def evento(self, nome: str, **dados: Any) -> None:
        return None


# Entrada, saída e mensagem de status (texto de exceção costuma citar argumentos).
# ``langfuse.observation.level`` e os metadados continuam.
_ATRIBUTOS_CONTEUDO = (
    "langfuse.observation.input",
    "langfuse.observation.output",
    "langfuse.observation.status_message",
)
_log = logging.getLogger(__name__)


def mascarar_conteudo(*, params: Any) -> Any:
    """``mask_otel_spans`` do Langfuse: apaga entrada e saída de todo span exportado."""
    from langfuse.types import MaskOtelSpansResult, OtelSpanPatch

    patches = {
        identificador: OtelSpanPatch(
            delete_attributes=_ATRIBUTOS_CONTEUDO,
            set_attributes={"masking.applied": True},
        )
        for identificador in params.spans
    }
    return MaskOtelSpansResult(span_patches=patches)


class LangfuseDesligado(RuntimeError):
    """O handler do Langfuse não foi ligado; ``motivo`` é um código estável."""

    def __init__(self, motivo: str):
        self.motivo = motivo
        super().__init__(motivo)


def _cliente_langfuse(registrar_conteudo: bool, **extra: Any) -> Any:
    """Cria o cliente Langfuse **antes** do handler, mascarando o conteúdo se preciso.

    O Langfuse mantém um cliente único por chave pública. Se já existir um cliente com
    outra configuração de máscara, ele seria reaproveitado sem avisar; nesse caso
    levanta ``LangfuseDesligado`` (falha fechada). A conferência lê ``_resources``, um
    atributo privado do SDK, travado em ``langfuse>=5.3,<6`` e por teste de contrato.
    """
    try:
        from langfuse import Langfuse
    except ImportError as exc:
        raise LangfuseDesligado("langfuse_nao_instalado") from exc
    mascara = None if registrar_conteudo else mascarar_conteudo
    cliente = Langfuse(mask_otel_spans=mascara, **extra)
    recursos = getattr(cliente, "_resources", None)
    if recursos is None or not hasattr(recursos, "mask_otel_spans"):
        raise LangfuseDesligado("sdk_incompativel")
    if recursos.mask_otel_spans is not mascara:
        raise LangfuseDesligado("cliente_existente_com_outra_politica")
    return cliente


class ObservadorLangfuse:
    """Envia os eventos do agente ao Langfuse como observações ``EVENT``, sem conteúdo.

    Só vão nomes, códigos, ids e contagens (escalares curtos); texto de mensagem, argumentos
    e resultados nunca chegam aqui, e o cliente nasce com a máscara de conteúdo.
    """

    def __init__(self, cliente: Any, **contexto: Any):
        self.cliente = cliente
        self.contexto = contexto

    @staticmethod
    def _escalares(dados: dict[str, Any]) -> dict[str, Any]:
        saida: dict[str, Any] = {}
        for chave, valor in dados.items():
            if isinstance(valor, (bool, int, float)) or valor is None:
                saida[chave] = valor
            elif isinstance(valor, str):
                saida[chave] = valor[:120]
            elif isinstance(valor, (list, tuple)) and all(isinstance(v, str) for v in valor):
                saida[chave] = [v[:120] for v in valor][:20]
        return saida

    def evento(self, nome: str, **dados: Any) -> None:
        try:
            self.cliente.create_event(
                name=f"seif.{nome}", metadata=self._escalares({**self.contexto, **dados})
            )
        except Exception:  # noqa: BLE001 - observabilidade nunca derruba a execução
            _log.warning("Falha ao enviar o evento %s ao Langfuse", nome)


def criar_observador_langfuse(
    obs: Observabilidade, informar: Observador | None = None, **contexto: Any
) -> Observador | None:
    """``ObservadorLangfuse`` se o provedor e as chaves existirem; senão ``None``."""
    if obs.provedor != "langfuse":
        return None
    motivo = None
    if not obs.chaves_env or not all(os.environ.get(nome) for nome in obs.chaves_env):
        motivo = "chaves_ausentes"
    else:
        try:
            return ObservadorLangfuse(_cliente_langfuse(obs.registrar_conteudo), **contexto)
        except LangfuseDesligado as exc:
            motivo = exc.motivo
    if informar is not None:
        informar.evento("langfuse_desligado", motivo=motivo)
    return None


def _handler_langfuse(obs: Observabilidade, observador: Observador) -> Any | None:
    if obs.provedor != "langfuse":
        return None

    def desligar(motivo: str) -> None:
        _log.warning("Langfuse desligado: %s", motivo)
        observador.evento("langfuse_desligado", motivo=motivo)

    if not obs.chaves_env or not all(os.environ.get(nome) for nome in obs.chaves_env):
        desligar("chaves_ausentes")
        return None
    try:
        _cliente_langfuse(obs.registrar_conteudo)
        from langfuse.langchain import CallbackHandler
    except LangfuseDesligado as exc:
        desligar(exc.motivo)
        return None
    except ImportError:
        desligar("handler_indisponivel")
        return None
    return CallbackHandler(public_key=os.environ.get("LANGFUSE_PUBLIC_KEY") or None)


def _segredo_do_projeto() -> bytes | None:
    """Segredo por projeto em ``.langchain-seif/`` (fora do git), criado sob demanda."""
    raiz = get_project_root()
    if raiz is None:
        return None
    from langchain_seif.config import pasta_estado

    arquivo = pasta_estado(raiz) / "segredo-usuario"
    if not arquivo.is_file():
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        descritor = os.open(arquivo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descritor, "w") as saida:
            saida.write(secrets.token_hex(32))
    return arquivo.read_text(encoding="utf-8").strip().encode()


def pseudonimo_usuario(usuario: str) -> str | None:
    segredo = _segredo_do_projeto()
    if segredo is None:
        return None
    return "u-" + hmac.new(segredo, usuario.encode(), hashlib.sha256).hexdigest()[:32]


def config_de_execucao(
    agente: AgenteClasse,
    objetivo: Objetivo,
    chat: ChatRef,
    observador: Observador | None = None,
) -> dict[str, Any]:
    """Devolve ``callbacks``, ``tags``, ``metadata`` e o ``thread_id`` do chat."""
    obs = Observabilidade.model_validate(agente.observabilidade or {})
    politica = politica_do_objetivo(agente, objetivo)
    consumer = agente.consumer_id or agente.nome
    equipe = agente.equipe.nome
    nome_trace = f"{equipe}/{consumer}/{objetivo.nome}"
    policy_digest = digest_policy(politica)
    metadata: dict[str, Any] = {
        "equipe": equipe,
        "consumer": consumer,
        "objetivo": objetivo.nome,
        "policy_digest": policy_digest,
        "snapshot_digest": chat.snapshot_digest,
    }
    tags = [
        f"equipe:{equipe}",
        f"consumer:{consumer}",
        f"objetivo:{objetivo.nome}",
        f"policy:{policy_digest[:19]}",
    ]
    callbacks: list[Any] = []
    handler = _handler_langfuse(obs, observador or ObservadorNulo())
    if handler is not None:
        callbacks.append(handler)
        metadata["langfuse_session_id"] = chat.thread_id
        if chat.usuario and (pseudonimo := pseudonimo_usuario(chat.usuario)):
            metadata["langfuse_user_id"] = pseudonimo
    return {
        "callbacks": callbacks,
        "tags": tags,
        "metadata": metadata,
        "run_name": nome_trace,
        "configurable": {"thread_id": chat.thread_id},
    }
