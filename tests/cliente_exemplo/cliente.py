"""Aplicação cliente de exemplo (S9a): só importa ``langchain_seif.runtime.carregar``.

Não usa o estúdio (CLI, API, projeto) nem o banco do projeto. O modelo é injetado pelo
cliente; aqui, um modelo falso do ``langchain_core`` para rodar sem rede.

Uso: ``python tests/cliente_exemplo/cliente.py <pasta-do-release> <digest-esperado>``.

O digest esperado é a âncora de confiança: vem da configuração do cliente (aqui, do
argumento), nunca do próprio release. É o valor que ``release construir`` imprime.
"""

from __future__ import annotations

import json
import sys

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage

from langchain_seif.runtime import carregar


class ModeloFalso(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def main(pasta: str, digest_esperado: str) -> int:
    release = carregar(pasta, digest_esperado=digest_esperado)
    agente = release.grafo(
        model_factory=lambda _agente: ModeloFalso(messages=iter([AIMessage(content="Olá! Pedido localizado.")])),
        # As tools Python são do cliente: o release diz quais existem e o contrato de cada uma.
        funcoes={
            "consultar_pedido": lambda input, flags="": {"pedido": input, "status": "enviado"},
            "registrar_nota": lambda input, flags="": "nota registrada",
            "saude": lambda input, flags="": "ok",
        },
    )
    config = release.config_de_execucao(thread_id="cliente-1")
    resultado = agente.invoke(
        {"messages": [HumanMessage("Onde está meu pedido?")], "inputs": {"input": "Onde está meu pedido?"}},
        config,
    )
    proibidos = [m for m in ("langchain_seif.api", "langchain_seif.main", "fastapi") if m in sys.modules]
    print(json.dumps({
        "resposta": resultado["messages"][-1].content,
        "release": release.manifesto.digest,
        "contexto": [f["caminho"] for f in resultado["context_ref"]["fontes"]],
        "modulos_proibidos": proibidos,
    }, ensure_ascii=False))
    return 0 if not proibidos else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
