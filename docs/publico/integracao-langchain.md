# LangChain, LangGraph e Langfuse

## No estúdio (projeto)

`langchain_seif.graph.construir_agente(agente_id, objetivo, sessao=...)` monta um agente LangChain (`create_agent`) para um agente e um objetivo do banco:

- as tools do objetivo (inclusões menos exclusões), já liberadas, viram `BaseTool` pelo provedor de cada uma (CLI, MCP ou Python);
- a policy vira middleware: aprovação humana antes de escrita (interrupção do LangGraph), limites de chamadas, retry só em leitura, `max_passos`;
- o contexto do consumer e do objetivo entra por middleware, num envelope não confiável; as skills entram como nome e descrição, e o corpo é lido por uma tool;
- um perfil de papel com fluxo compila o fluxo em `StateGraph` e o roda antes do agente.

Chats (`langchain_seif.services.chats`, CLI `chat`, API `/api/chats`) usam um checkpointer SQLite do projeto e o handoff entre consumers do LangGraph (`Command`); entre processos diferentes, o transporte `seif-room`.

## Na aplicação do cliente (release)

```python
from langchain_seif.runtime import carregar

release = carregar("releases/<hex>", digest_esperado="sha256:<64 hex>")
agente = release.grafo(
    "atendente", "responder",                 # agente e objetivo (opcional se houver um só)
    model_factory=lambda agente: meu_chat_model,
    funcoes={"consultar_pedido": consultar_pedido},  # tools Python são do cliente
)
config = release.config_de_execucao(thread_id="conversa-1")
resultado = agente.invoke({"messages": [("user", "Onde está meu pedido?")]}, config)
```

- `release.grafo(...)` devolve um grafo compilado do LangGraph; aceita `checkpointer=` (o padrão é em memória).
- Interrupções de escrita aparecem em `resultado["__interrupt__"]`; retome com `Command(resume={"decisions": [{"type": "approve"}]})` ou `reject`.
- As tools CLI e MCP usam os provedores do pacote; credenciais vêm do ambiente do cliente.

Se `model_factory` retornar `GovernedContextModel`, `release.grafo(...)` associa o registro de entrega confirmado à mensagem assistant daquela chamada, em `response_metadata["seif_delivery"]`. O registro acompanha mensagens de tool call e checkpoints/resume sem alterar conteúdo ou `tool_calls`; cada round mantém seu próprio receipt. Ele contém identificadores, digests, referência e estado de transporte, nunca prompt, credenciais ou headers. A confirmação comprova entrega ao consumer, não compreensão pelo modelo. Model factories comuns não produzem esses registros.

Quando `model_factory` fornece `GovernedContextModel`, cada `AIMessage` do agente
leva em `response_metadata["seif_delivery"]` o recibo de transporte daquela
invocação do modelo. O registro acompanha a mensagem assistente correspondente,
inclusive em respostas que pedem tools e em estados persistidos pelo checkpointer;
assim, chamadas sucessivas não compartilham o recibo. A interface direta do modelo
também oferece `invoke_with_delivery` e `ainvoke_with_delivery`. Modelos que não
usam `GovernedContextModel` não emitem esse registro. Ele prova somente a entrega
ao transporte do provider, não compreensão do contexto nem correção da resposta.

## Observabilidade (Langfuse, opcional)

Por agente, `observabilidade: {provedor: langfuse, projeto: ..., chaves_env: [...]}`. `config_de_execucao` liga o `CallbackHandler` do Langfuse quando o pacote está instalado (`uv sync --group observabilidade`) e as chaves estão no ambiente, com `session_id` igual ao `thread_id`, `user_id` pseudônimo e, em `tags` e `metadata`, equipe, consumer, objetivo, `policy_digest` e `snapshot_digest`. O conteúdo das mensagens é mascarado, a menos que `registrar_conteudo: true`. Sem Langfuse, nada muda.

## Skills do Langfuse

Com `adaptadores: {skills: langfuse}`, as skills vêm do Langfuse por versão ou rótulo, selecionadas em `skills/fontes.yaml` (arquivo de segurança). Em release, `langchain-seif skills fixar --fonte langfuse` converte o rótulo na versão atual e o release embute o conteúdo com `sha256`.
