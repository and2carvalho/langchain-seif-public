# Destinos de execução

Um **destino** é um lugar fora do motor onde um consumer do release pode rodar (por exemplo um agente hospedado por outra plataforma ou um workflow). O framework só **propõe**: exporta o consumer no formato do destino e importa de volta como proposta. Nada aqui libera tool, dispensa aceite ou prova que algo executou.

## 1. Declaração

Em `projeto.yaml`:

```yaml
execucao:
  destinos:
    - tipo: trinity          # um adaptador por tipo
      modo: ponte            # hospedado | ponte | incorporado
      consumers: [atendimento]
```

`tipo` casa com o `nome` de um adaptador registrado; `consumers` são ids de consumer do release. Campos extras são recusados, e qualquer chave ou texto com cara de segredo (token, senha, URL com credencial) também: **segredos ficam no destino**. Dois destinos com o mesmo `tipo` e `modo` são recusados. A leitura está em `langchain_seif.destinos.ler_destinos`.

## 2. Adaptadores

Na porta `integracao`, registrados pelo operador em `INTEGRACOES_PERMITIDAS`:

| Namespace | Referência | Exporta |
|---|---|---|
| `x-trinity` | `langchain_seif.adaptadores.destino_trinity:Trinity` | um repositório de agente Trinity por consumer, `<pasta>/<projeto>-<consumer>/` (`seif.trinity-agent.v1`) |
| `x-openbot` | `langchain_seif.adaptadores.destino_openbot:OpenBot` | um pacote `seif.openbot-pack.v1` para todos os consumers exportados, direto em `<pasta>/` |
| `x-n8n` | `langchain_seif.adaptadores.destino_n8n:N8n` | `<consumer>.n8n-workflow.json` (Webhook e HTTP Request, sem URL e sem credencial) |

No `extensoes.yaml`, `consumer.<id>.x-<tipo>` aceita `modo` e `referencia` (id do agente no destino; no OpenBot vira `openbotAgent`, se tiver a forma `[A-Za-z0-9][A-Za-z0-9._:-]{0,99}`). Sem segredos.

- `exportar(release, pasta, exportado_em=, mcp_url=)` exporta todos os consumers; `exportar_destino(release, destino, pasta, ...)` exporta só os da declaração, no modo dela, e recusa consumer fora do release. `exportado_em` (`2026-01-31T12:00:00.000Z`) fixa o horário gravado, para uma exportação reproduzível; sem ele vale o relógio. `mcp_url` é só do Trinity: http(s), sem credencial, consulta ou fragmento.
- `importar(origem, raiz=, release=)` lê a origem e devolve uma **proposta** (`langchain-seif.destino-proposta.v1`), gravada em `.langchain-seif/propostas/` quando há `raiz`. Toda tool pedida entra em `quarentena` com aprovação `humana` e efeito vazio. Liberação, aprovação, efeito e estado que vierem da origem são ignorados e listados em `ignorados`. Com `release`, a proposta lista divergências: consumer ou tool fora do release, `release_digest` diferente, aprovação mais frouxa, `contrato_digest` diferente. Segredo na origem recusa tudo.

### Arquivo lateral

O que é só deste framework (`estado: proposta`, `verificado_no_destino: false`, digest do release, tools, nível de observação, `unknowns`) vai em `.langchain-seif/<consumer>.json`, e não dentro dos arquivos do formato real, que ficam sem campo inventado. Ele é oculto para o importador do pacote OpenBot e entra na lista de sha256 do Trinity. Sem ele (um repositório ou pacote gerado pelo workstation), a importação funciona e aponta "origem sem release_digest".

### Trinity (`seif.trinity-agent.v1`)

Segue o exportador real do workstation (`runtime/engine/trinity-export.mjs`): `template.yaml`, `CLAUDE.md`, `.mcp.json.template`, `.gitignore`, `.env.example`, `seif-trinity.json`, `README.md` e `.trinity-manifest.json` (lista de sha256 que o Trinity confere, na ordem de `localeCompare`), com os mesmos nomes, chaves e ordem. O nome do agente é o mesmo `slug` do exportador real (até 48 caracteres).

- `hospedado` exige `mcp_url` https. `ponte` inclui `seif/mcp-bridge.mjs` (o texto do exportador real, fixado por sha256) e deixa `SEIF_MCP_URL` para o destino quando não há `mcp_url`. Sem modo declarado, exporta como ponte e registra isso no arquivo lateral.
- `incorporado` é **recusado**: exige o engine de arquivo único e o recorte de contexto, que este framework não produz.
- Ficam de fora: a skill e o hook `context_compass` (dependem do servidor do workstation), o perfil e as camadas de contexto (`profile: null`, `layers: []`) e as tools do release. `observable` é `false`.
- Importar lê o repositório (ou uma pasta de repositórios): instruções de `CLAUDE.md`, conferência do `.trinity-manifest.json` (arquivo alterado, ausente ou fora da lista vira aviso), e hook, bridge e outros códigos que rodam no destino são listados em `ignorados` com aviso, nunca importados. Um repositório que afirma `observable: true` (o do workstation) vira `UNKNOWN`.

### OpenBot (`seif.openbot-pack.v1`)

Segue `runtime/engine/openbot-portability.mjs` e `docs/openbot-portability.md`: `openbot-pack.json` (`format`, `exportedAt`, `source`, `project`, `team`, `agents`, `flows`, `routines`, `notes`), `README.md`, `agents/<id>/AGENT.md` e `agents/<id>/context.json`. O pacote é dado puro (camada 1): o modo só consta no arquivo lateral e não há ponte nem recibo.

- Sem `team.yaml`, áreas de conhecimento, fluxos nem rotinas no release: `flows` e `routines` saem vazios, `team.lead`, `language`, `timezone` e `project.id` são `null`, `areas` e `abilities` são vazios e não há `shared/`. As tools do release não cruzam.
- Limites do formato, na exportação e na importação: 200 arquivos, 10 MiB no total, 1 MiB por arquivo.
- Importar lê só o pacote em pasta, e só os agentes que o manifesto lista (`folder` exatamente `agents/<id>`). `abilities` e `areas` são rótulos e entram em `ignorados`; fluxos e rotinas são só descritos. ZIP, JSON e o restante do pacote são da S21.

## 3. O que não está provado

- Os formatos exportados seguem o que o exportador real produz, mas **não foram conferidos contra o validador de cada destino**: nenhum arquivo rodou num Trinity, num OpenBot ou num n8n. Cada exportação diz `estado: proposta` e `verificado_no_destino: false`.
- Segundo o comentário do exportador real, o validador do Trinity recusa `http` e endereço privado para servidor MCP HTTP; por isso `hospedado` exige https. Isso não foi conferido num Trinity. Não foi testado se o bridge (`seif/mcp-bridge.mjs`, que envia `accept: application/json`) conversa com o servidor MCP deste framework.
- Os arquivos do destino citam o servidor MCP `seif`; este framework não tem `context_compass` nem as rotas de turno que o hook do workstation usa.
- Não há observação externa. O nível é `UNAVAILABLE` (nada informado) ou `UNKNOWN` (o destino afirma recibo, trace, execução ou observação que nenhum driver conferiu); `observado_por` fica vazio. Resposta 2xx de um webhook prova só "aceito". A observação de verdade espera um driver que veja os bytes do destino.
- O `exportedAt` e o `updated` usam o relógio, a menos que `exportado_em` seja passado.
- O formato do n8n não foi comparado com o do exportador do workstation (`seif.n8n-workflows.v1`).
