# Aprovações de escrita

Uma tool com `efeito: write` não roda porque o agente pediu. Ela roda quando **uma pessoa com a credencial de aprovador** decide a ação e o framework confere, no instante do despacho, que o que vai executar é exatamente o que foi aprovado.

## Papéis

| Papel | Cabeçalho | Na aprovação |
|---|---|---|
| Aprovador | `X-Approver-Token` | decide (`aprovar` ou `recusar`) e lê |
| Consumidor | `X-Consumer-Token` | lê, e **despacha** o que já foi decidido (`/retomar`); não decide |
| Operador | `X-Operator-Token` | cadastra aprovadores pela CLI; não decide |

Os três tokens são diferentes. Um token de aprovador igual ao de consumidor ou de operador é configuração inválida: o servidor recusa na partida e a checagem do papel responde 503 `configuracao_invalida`. Quem tenta decidir com o token de consumidor, de operador ou de observador recebe 403 `PAPEL_INVALIDO`; o uso do token de consumidor fica registrado como `aprovacao.autoaprovacao_recusada`. Nenhuma tool do servidor MCP nem o agente decide uma aprovação.

## Cadastrar aprovadores

```bash
uv run langchain-seif projeto aprovador adicionar ana     # mostra o token uma única vez
uv run langchain-seif projeto aprovador listar            # só os ids
uv run langchain-seif projeto aprovador remover ana
```

Os comandos exigem `OPERATOR_TOKEN` (ou `.langchain-seif/operator-token`), como os demais comandos de segurança. O token é gerado com `secrets.token_urlsafe(32)`. O projeto guarda só o SHA-256 em `aprovadores.yaml`, na raiz:

```yaml
- id: ana
  token_sha256: "<64 caracteres hexadecimais>"
```

`aprovadores.yaml` é um arquivo de segurança com aceite local, como `membros.yaml`. Os comandos acima já registram o aceite. Se o arquivo mudar por fora (outro editor, um merge), ele fica `pendente_de_aceite`, o papel de aprovador deixa de valer (503) e só volta com `projeto aceitar --arquivo aprovadores.yaml --motivo ...`. O arquivo é gravado com modo 0600.

## Fluxo

1. O agente pede uma escrita. O chat pausa e o framework cria uma aprovação `PENDENTE` **por ação**, todas, no mesmo pedido. O evento `aguardando` traz, para cada ação, `aprovacao_id`, `call_id`, `tool` e uma prévia dos argumentos (até 2.000 caracteres, com `truncado` indicando o corte da prévia).
2. O aprovador lê o conteúdo completo em `GET /api/aprovacoes/{id}` e decide:

   ```bash
   curl -X POST http://127.0.0.1:8000/api/aprovacoes/7/decidir \
     -H "X-Approver-Token: $TOKEN_DO_APROVADOR" -H "Content-Type: application/json" \
     -d '{"decisao": "aprovar", "motivo": "conferido"}'
   ```

   `decisao` é `aprovar` ou `recusar`; `motivo` é opcional (até 500 caracteres). O campo opcional `payload_digest` declara o digest que o aprovador viu: se for outro, a decisão é recusada com `APROVACAO_DESATUALIZADA`.
3. O consumidor chama `POST /api/chats/{id}/retomar` (sem `decisao`). A retomada só **despacha** o que já foi decidido. Com aprovação pendente, responde 409 `APROVACAO_PENDENTE` com os ids em `aprovacoes`. Enviar `decisao` na retomada de uma escrita responde 403 `PAPEL_INVALIDO`.
4. Recusadas não executam e voltam ao agente como recusa, com o motivo. Aprovadas passam pela conferência abaixo.

A leitura (`GET /api/aprovacoes?chat_id=&estado=` e `GET /api/aprovacoes/{id}`) aceita o token de consumidor, o de aprovador ou o de observador (`X-Observer-Token`, só leitura: `decidir` com ele dá 403 `PAPEL_INVALIDO`). A listagem não traz o `payload`; o item sim.

No terminal, `langchain-seif chat` pede o token de aprovador (sem eco) antes de mostrar a ação e perguntar se aprova.

## Conferência no despacho

Imediatamente antes de executar a tool, o framework recalcula o digest dos argumentos reais e consome a aprovação com uma única instrução `UPDATE ... WHERE estado = 'APROVADA' AND expira_em > agora AND payload_digest = ...`. Só `rowcount == 1` autoriza a execução. Por isso uma aprovação vale uma vez, mesmo com duas sessões tentando ao mesmo tempo.

O digest é o `sha256:` do JSON canônico (RFC 8785) de `{chat_id, call_id, tool, args}`. Números não inteiros em `args` entram como texto (`repr`).

| Código | Quando | Efeito |
|---|---|---|
| `APROVACAO_DESATUALIZADA` | os argumentos (ou a tool, ou o `call_id`) não são os aprovados | a tool não executa |
| `APROVACAO_EXPIRADA` | a aprovação passou da validade | a tool não executa |
| `APROVACAO_AUSENTE` | não existe, já foi consumida, foi recusada ou não foi decidida | a tool não executa |

Nos três casos a chamada fica registrada como `falhou` com o código (coluna `codigo` de `chamada_tool`) e o agente recebe a falha como resultado da tool. Uma tentativa divergente não gasta a aprovação.

## Estados

| Estado | Significado |
|---|---|
| `PENDENTE` | aguarda decisão |
| `APROVADA` | decidida a favor; ainda não executou |
| `RECUSADA` | decidida contra, ou argumentos acima de 64 KB |
| `CONSUMIDA` | usada no despacho |
| `EXPIRADA` | passou de `expira_em` sem ser consumida |

Transições: `PENDENTE` vai para `APROVADA`, `RECUSADA` ou `EXPIRADA`; `APROVADA` vai para `CONSUMIDA` ou `EXPIRADA`. Os demais estados são finais. A validade padrão é de 24 horas e se ajusta com `APROVACAO_TTL_HORAS`.

## Limites e conteúdo

- O `payload` guarda os argumentos completos como JSON, com segredos mascarados (campos de credencial e valores com forma de chave). O digest cobre os argumentos reais, sem máscara.
- Argumentos acima de 64 KB não são guardados: a aprovação nasce `RECUSADA` com `truncado: true` e a ação não executa. Nada truncado é aprovado.
- A auditoria registra `aprovacao.solicitada`, `aprovacao.decidida`, `aprovacao.consumida`, `aprovacao.recusada` (recusa automática por tamanho ou falha da conferência, com o `codigo`) e `aprovacao.autoaprovacao_recusada`. Cada linha traz ids, estado, digest e id do aprovador. Nunca o payload, o motivo ou o token.

## Chats pausados antes desta versão

Um chat que aguardava uma decisão sem registro de aprovação não é aprovado sozinho. Ao retomar, o framework cria novas aprovações `PENDENTE` a partir da pausa atual e responde 409 `APROVACAO_PENDENTE`.

## Fora do chat

Quem monta o agente direto em código (`construir_agente` sem o chat) continua respondendo à pausa do LangGraph com o `Command(resume=...)` que passar. A conferência e o aprovador valem para os chats do framework.
