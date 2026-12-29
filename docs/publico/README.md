# Documentação do langchain-seif

| Página | Para quem |
|---|---|
| [Visão geral](visao-geral.md) | Quem está conhecendo o framework |
| [Conceitos](conceitos.md) | Projeto, fonte, toolkit, equipe, agente, objetivo, policy, release |
| [Instalação e primeiros passos](instalacao.md) | Quem vai rodar a CLI, a API ou o servidor MCP |
| [Guia de segurança](seguranca.md) | Operador: quarentena, classificação, aceite local, tokens |
| [Aprovações de escrita](aprovacoes.md) | Aprovador e operador: quem decide uma escrita, estados, digest e códigos |
| [LangChain, LangGraph e Langfuse](integracao-langchain.md) | Quem integra o agente numa aplicação |
| [Autonomia via MCP do SEIF](autonomia-mcp.md) | Quem conecta agentes ao relay e squads sob charter |
| [Perfis de papel, fluxos e skills](papeis-fluxos-e-skills.md) | Quem desenha o comportamento de um papel |
| [Contrato do release](contrato-do-release.md) | Quem carrega ou exporta releases |
| [Registro de execução](registro-de-execucao.md) | Quem audita uma execução (`execucao.json`) |
| [Grafo de recursos](grafo-de-recursos.md) | Quem desenha ou analisa o projeto (`projeto grafo --json`) |
| [Descritor de projeto](descritor-de-projeto.md) | Quem exibe ou gerencia projetos (`projeto descrever`): `unknowns` com código e `operations[]` |
| [Ids estáveis](ids-estaveis.md) | Quem guarda uma referência a um recurso do projeto (`lcs:<projeto>/<kind>/<slug>`) |
| [Espacial euclidiano](espacial.md) | Quem ordena contexto por posição |
| [Composição com o SEIF](composicao.md) | Quem usa outros workspaces do SEIF (`context-compose.yaml`) |
| [Adaptadores e integração](adaptadores-e-integracao.md) | Quem escreve um adaptador ou outra ferramenta sobre o projeto |
| [Destinos de execução](destinos-de-execucao.md) | Quem exporta um consumer para outro runtime ou importa uma proposta de volta |
| [Importadores de formato estrangeiro](importadores-de-formato-estrangeiro.md) | Quem traz um projeto de contexto ou um pacote OpenBot como proposta |
| [Adaptador `seif-files`](adaptador-seif-files.md) | Quem usa projetos no formato `seif.files.v1` |

Contratos gerados: [`openapi.json`](../openapi.json) (API HTTP), [`ReleaseManifest.schema.json`](../ReleaseManifest.schema.json) (manifesto do release), [`ProjectDescriptor.v2.schema.json`](../ProjectDescriptor.v2.schema.json), [`ProjectGraph.v2.schema.json`](../ProjectGraph.v2.schema.json) e [`Execucao.v1.schema.json`](../Execucao.v1.schema.json) e [`relatorio-paridade.md`](../relatorio-paridade.md) (catálogo MCP).
