# Vetores dos exportadores reais (S20)

Saída dos exportadores do workstation, usada pelos testes da S20 para comparar a forma dos arquivos
(chaves, ordem, `.trinity-manifest.json`) e para provar que os importadores leem o que o exportador
real escreve. Não há segredo: tokens ficam em variáveis (`${SEIF_MCP_TOKEN}`) e os endereços são de exemplo.

- Origem: o repositório do workstation, commit `19cc05697c9e48ab17f0fb988e02d27f4c8f96bb`,
  `runtime/engine/trinity-export.mjs` (`exportForTrinity`) e `runtime/engine/openbot-portability.mjs`
  (`exportForOpenBot`), Node 26.8.1.
- `trinity-hosted.json` e `trinity-bridge.json`: `exportForTrinity(examples/reference-team, {agent: 'prospector', mcpUrl})`
  com `https://seif.example.com/acme/proj/mcp` e `http://host.docker.internal:4390/acme/proj/mcp`.
- `openbot.json`: `exportForOpenBot` de uma equipe criada por `createTeam` (rotinas ligadas, `agentMap: {closer: 'agent-sales-123'}`).
- Cada arquivo guarda `{format, files}` (o mapa caminho → texto). O pacote `@and2carvalho/*` do workstation
  não estava instalável; os imports dele foram substituídos por módulos vazios só para carregar os
  exportadores, que não os usam.
- O `exportedAt` e o `updated` são os do dia da geração.
- Dois valores foram trocados para o arquivo poder ficar no público: `{HOME}` no lugar do diretório do agente
  no Trinity (o teste devolve `/home/developer` ao carregar, então os sha256 do `.trinity-manifest.json` seguem
  valendo) e `origem-externa` no campo `source` do manifesto do OpenBot (o teste não o compara).
