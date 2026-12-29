# Visão geral

O `langchain-seif` organiza o caminho entre "tenho ferramentas" e "tenho agentes em produção" em quatro etapas, todas com governança explícita:

1. **Catalogar.** Ferramentas entram por **fontes**: um servidor MCP (stdio ou HTTP), uma CLI declarada num manifesto, funções Python ou o binário `seif`. Cada tool importada nasce em **quarentena**, sem efeito classificado, com escrita presumida e aprovação humana.
2. **Governar.** O operador classifica o efeito (`read` ou `write`), a aprovação (`humana` ou `nenhuma`) e se a saída é não confiável, e libera a tool. Invariantes executáveis e o **preflight** conferem, antes de qualquer execução, que a equipe só usa o que foi liberado.
3. **Compor.** Uma **equipe** reúne agentes; cada agente tem um consumer, objetivos, uma policy e, opcionalmente, um perfil de papel com fluxo de ancoragem e skills. Toolkits agrupam fontes; a composição só estreita, nunca amplia.
4. **Entregar.** O **release** congela a equipe num diretório imutável, endereçado por conteúdo (`sha256`). A aplicação do cliente o carrega com `carregar(release, digest_esperado=...)` e roda o agente em LangGraph, sem o banco do projeto e sem o estúdio.

## O que o framework garante

- Nenhuma tool roda sem estar liberada e classificada; escrita exige aprovação humana antes do despacho.
- Texto (de uma tool, de uma skill, de um contexto, de um MCP de terceiro) é dado: nunca libera tool, muda policy ou dispensa aprovação. O contexto chega ao modelo dentro de um envelope `<untrusted-context>`.
- Arquivos de segurança (`liberacoes.yaml`, `efeitos.yaml`, fluxos) editados fora da CLI ou da API autenticada ficam **pendentes de aceite local**.
- Um release forjado é recusado se o cliente guarda o digest esperado fora dele.
- O núcleo não conhece nenhum cliente nem vertical; integrações usam a porta `integracao`.

## Peças

| Peça | Onde |
|---|---|
| CLI `langchain-seif` | projetos, catálogo, liberação, aceite, preflight, chat, pacote, release, contexto, MCP |
| API HTTP (FastAPI) | `langchain-seif servir`; contrato em `docs/openapi.json` |
| Servidor MCP | `langchain-seif mcp serve`; orientação e governança, sem poder de liberar |
| Runtime | `langchain_seif.runtime.carregar`, só dependências de execução |
| Adaptadores | contexto (`pasta`, `seif-files`, `seif-ctx`), auditoria (`arquivo`, `seif-journal`), transporte (`memoria`, `seif-room`), skills (`pasta`, `langfuse`), integração (`x-<nome>`) |
