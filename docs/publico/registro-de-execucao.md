# Registro de execução (`execucao.json`)

Cada execução (um chat no estúdio ou um `thread_id` de um agente de release) pode deixar um registro que liga as identidades que já existem. Ele **só guarda referências**: mensagens, argumentos e saídas não entram.

| Campo | O que é |
|---|---|
| `formato` | `langchain-seif.execucao.v1` |
| `execucao_id` | O `thread_id` |
| `release_digest` ou `snapshot_digest` | O release carregado ou o snapshot do chat |
| `policy_digest` | As policies efetivas |
| `tools[]` | Tools usadas: `nome`, `contrato_digest` e o `pin` da fonte |
| `funcoes_revisao` | Revisão do pacote de funções Python do cliente (o release não leva esse código) |
| `trace_ref` | Referência do rastro na observabilidade (por exemplo, a sessão do Langfuse) |
| `observado_por` | Quem observou as chamadas: `langchain-seif` ou um destino externo `x-<adaptador>` |
| `chamadas[]` | `call_id`, tool, estado (`ok`, `falhou`, `desconhecido`, `pendente`) e `nivel` de observação |
| `resultado_digest` | `sha256` da última resposta |
| `extensoes` | Custo, impacto e afins, sob `x-<adaptador>` |
| `digest` | `sha256` do registro canônico |

## Níveis de observação

O `nivel` diz até onde a chamada foi observada, e nunca afirma mais do que isso:

| Estado | Nível |
|---|---|
| `pendente` | `chamada-aceita` (intenção gravada; o despacho não concluiu) |
| `desconhecido` | `iniciada` (despacho sem desfecho conhecido) |
| `ok`, `falhou` | `terminou` |
| `ok` verificado por fora | `resultado-verificado` |

`resultado-verificado` só aparece quando quem registra informa a verificação (`verificadas=[call_id, ...]`), e só para chamada `ok`. Nada que venha da saída da tool sobe o nível. A conferência recusa um nível acima do que o estado permite.

## Gravação

No estúdio, cada rodada de um chat atualiza `.langchain-seif/execucoes/<thread_id>.json` e registra `execucao.registrada` na auditoria. Na aplicação do cliente:

```python
final = agente.invoke(..., config)
release.registrar_execucao(final, thread_id="conversa-1", funcoes_revisao="git:abc1234", destino=Path("."),
                           verificadas=["call-1"])  # opcional: resultados conferidos pelo cliente
```

## Conferência

```bash
uv run langchain-seif execucao verificar execucao.json                       # digest e formato
uv run langchain-seif execucao verificar execucao.json --release releases/<hex> --digest sha256:...
```

Com o release, confere também o `release_digest`, a `policy_digest` e o `contrato_digest` de cada tool contra o release.

**Limite:** `execucao verificar` confere a **coerência** do registro (formato, digest, níveis compatíveis com os estados e, com o release, as identidades), não a sua **autenticidade**. Quem grava o arquivo pode recalcular o `digest`; o registro não é assinado. `observado_por` é uma declaração de quem gravou, não uma prova de quem observou.

## Schema e leitura por HTTP

O formato tem JSON Schema em [`Execucao.v1.schema.json`](../Execucao.v1.schema.json); os testes validam registros reais contra ele. O schema confere a forma, não o digest: `execucao verificar` continua sendo a conferência de coerência.

Quem exibe execuções lê pela API, só leitura e sem criar nada (com `X-Operator-Token` ou `X-Observer-Token`):

- `GET /api/execucoes?limit=&offset=` lista os registros de `.langchain-seif/execucoes/`, os mais recentes primeiro, com `execucao_id`, `registrado_em`, os digests, `observado_por`, o número de `chamadas` e `integro` (o `digest` confere com o registro). Um arquivo ilegível fica fora da lista e vira `unknowns` `EXECUCAO_ILEGIVEL`.
- `GET /api/execucoes/{execucao_id}` devolve o registro como está no disco. O id precisa ter a forma do `execucao_id`; links simbólicos e arquivos maiores que 2 MB são recusados.

