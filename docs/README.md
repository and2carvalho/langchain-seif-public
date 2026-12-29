# Documentação do projeto

| Arquivo | Conteúdo |
|---|---|
| [01-modelo-de-dados.md](01-modelo-de-dados.md) | Schemas das tabelas, regras de serviço, seed, policy (Pydantic). |
| [02-diagrama.md](02-diagrama.md) | Diagramas Mermaid: ER, onde cada dado vive, execução, middleware, estágios, preflight. |
| [03-integracao-seif-ctx.md](03-integracao-seif-ctx.md) | Integração com SEIF ctx, MCP, store, daemon, relay; o que foi verificado e o que não. |
| [04-capacidades-preflight-e-room.md](04-capacidades-preflight-e-room.md) | Capacidades, preflight, provedores de tool (CLI/MCP/Python), room. |
| [05-sprints.md](05-sprints.md) | Plano de implementação (S0 a S11, incluindo S5.2a/b/c, S5.2b.2 e S5.4), com requisitos e aceitação. |
| [06-handoff-avaliacao.md](06-handoff-avaliacao.md) | Contexto para uma sessão de avaliação sem histórico: decisões, fatos, riscos, checklist. |
| [07-fontes-entrega-e-generalidade.md](07-fontes-entrega-e-generalidade.md) | O papel de `seed/`, manifesto de fonte, entrega e vantagem, generalidade, tools de governança para terceiros, Langfuse, Context Hub, S11. |
| [08-toolkits-fontes-e-composicao.md](08-toolkits-fontes-e-composicao.md) | Papel de cada arquivo de `fontes/seif/`, quarentena, fontes CLI locais (como `gh`), módulos, composição, jornada do front, mudanças de modelo propostas. |
| [09-adaptadores-de-integracao.md](09-adaptadores-de-integracao.md) | Adaptadores de integração, porta `integracao`, projeto compartilhado entre ferramentas e contrato para quem integra. |
| [11-renomeacao-e-repositorio.md](11-renomeacao-e-repositorio.md) | Renomeação para `langchain-seif`, o que existe no repositório atual, colisões, opções de histórico e checklist. |
| [12-fluxo-de-papel-e-skills.md](12-fluxo-de-papel-e-skills.md) | Perfil de papel, fluxo de ancoragem do workspace, skills versionadas (Agent Skills, Langfuse), pacotes de estrutura. |
| [13-grafo-de-evidencia.md](13-grafo-de-evidencia.md) | Brainstorm: grafo de evidência, tipos de documento, fluxos herdáveis, recuperação (RAG) com `SqliteStore`. |
| [14-adaptador-seif-files.md](14-adaptador-seif-files.md) | Adaptador de contexto `seif-files`: como ligar, o formato conferido no corpus e o contrato da versão 1. |
| [15-workspace-composition-association.md](15-workspace-composition-association.md) | Caminho local e explícito para associar workspace materializado a uma composição sem misturar Stores ou conceder autoridade. |
| [16-sdk-quickstart.md](16-sdk-quickstart.md) | Quickstart executável do SDK (`Role`, `Team`, `FlowBinding`, `Remote`, exportação Layer 2). |
| [17-sdk-api-reference.md](17-sdk-api-reference.md) | Referência concisa de API de `langchain_seif.seif_editor` e `framework_assets`. |
| [18-sdk-package-examples.md](18-sdk-package-examples.md) | Exemplos validados de `seif.package.v1` e `seif.composition.v1` com digests JCS reais. |
| [19-deprecation-policy.md](19-deprecation-policy.md) | Política de depreciação, compatibilidade de leitura e itens legados vigentes. |
| [ReleaseManifest.schema.json](ReleaseManifest.schema.json) | JSON Schema language-neutral do manifesto de release. |
| [10-contrato-de-exportacao.md](10-contrato-de-exportacao.md) | Release: estrutura, construção, integridade, `carregar` e tabela de estabilidade para quem integra. |
| `openapi.json` | Contrato OpenAPI atualizado da API. |
| `relatorio-paridade.md` | **A gerar na S10.** |

Ordem de leitura sugerida: 06, 05, 01, 03, 04, 07, 08, 02.

Os documentos 01 a 04 descrevem o desenho. Onde algo é descrito como "requer aprimoramento" ou está em "Aprimorar depois", é um esboço básico, e não uma especificação fechada.
