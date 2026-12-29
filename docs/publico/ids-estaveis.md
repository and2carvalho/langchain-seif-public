# Ids estáveis (`lcs:<projeto>/<kind>/<slug>`)

O descritor e o grafo v2 identificam cada recurso por um id que **não vem do banco**. O banco pode ser recriado a partir dos arquivos do projeto (por exemplo num checkout novo, ou com `projeto reconstruir` sobre um banco novo) e as linhas mudam de número; o id nomeia o recurso pelo que o arquivo declarativo diz. O inteiro do banco continua disponível em `db_id`, só como informação: não o guarde como identidade.

```
lcs:<projeto>/<kind>/<slug>
```

- `<projeto>`: o `nome` do `projeto.yaml`, **não** o nome da pasta. Renomear a pasta não muda nenhum id.
- `<kind>`: o tipo do recurso no vocabulário de inspeção do SEIF (tabela abaixo).
- `<slug>`: o identificador declarado, em *percent-encoding* de tudo que não é `[A-Za-z0-9._-]` (UTF-8, caixa preservada). A codificação é injetiva (nomes diferentes nunca dão o mesmo slug) e nunca gera `/` nem `:`. Por isso `/` separa os três segmentos do id e `:` separa as partes de um slug composto.

| `tipo` do grafo | `kind` | Slug (identificador declarado) |
|---|---|---|
| `projeto` | `project` | `nome` do `projeto.yaml` |
| `equipe` | `team` | nome da equipe (o `equipe` do release) |
| `agente` | `agent` | `<equipe>:<consumer_id>` (sem consumer, o nome do agente) |
| `objetivo` | `objective` | `<equipe>:<consumer_id>:<objetivo>` |
| `perfil` | `profile` | nome do perfil de papel |
| `fluxo` | `flow` | `id` do `fluxos/<id>.yaml` |
| `toolkit` | `toolkit` | nome do toolkit |
| `fonte` | `source` | nome da fonte |
| `invariante` | `invariant` | código do invariante |
| `capacidade` | `capability` | nome da capacidade |
| `contexto` | `context` | `<consumer_id>:<pasta do objetivo>` (de `context/<consumer>/<pasta>/`) |
| `skill` | `skill` | nome da pasta em `skills/` |
| `tool` | `tool` | `nome_tool` (ou o nome) da tool, o mesmo do release |
| `membro` (descritor) | `member` | `caminho` em `membros.yaml` |
| `destino` (descritor) | `destination` | `<tipo>:<modo>` de `execucao.destinos` |
| `release` (descritor) | `release` | **exceção**, no formato do `seif`: `lcs:<projeto do release.json>/<64 hex do digest declarado>`, sem segmento de kind e sem percent-encoding (ver abaixo) |

**Id de release.** É o id que o `seif` usa para o kind `release` (contrato de leitura de release do `seif-cli`): `lcs:<projeto>/<hex>`, em que `<projeto>` é o campo `projeto` do `release.json` do release (não o `nome` do projeto que o descreve) e `<hex>` é o `digest` declarado sem `sha256:`. Um release adulterado, que não confere consigo mesmo, mantém o id do que declara. Sem `release.json` legível, o id é `lcs:unknown/entry-<N>`, com `N` a posição (de zero) da pasta na lista ordenada de `releases/`. Dois releases com o mesmo id ganham `~1`, `~2` na ordem da lista e o descritor traz `ID_DUPLICADO`. O nome do projeto só entra se tiver letras, dígitos, espaço e `._:-` (a regra do `seif`); fora disso o `seif` usa `unknown`, e este emissor também. O teste `test_id_do_release_e_o_do_seif_cli` fixa `lcs:exemplo/c87a7c558fea411be3011f492b8fef1a238a51f2799003b196dcc5269596c094` para a fixture `tests/fixtures/release-exemplo`.

Exemplos: `lcs:exemplo/team/atendimento`, `lcs:exemplo/agent/atendimento:atendimento`, `lcs:exemplo/tool/consultar_pedido`, `lcs:exemplo/team/Time%20A%2FB`.

**O que muda e o que não muda.** Um id muda se o identificador declarado muda (renomear a equipe, o `consumer_id`, a tool ou o `nome` do projeto). Não muda com `projeto reconstruir`, com a recriação do banco, com outra pasta, com outra ordem de criação ou com outros inteiros do banco. Se dois recursos diferentes gerarem o mesmo id (por exemplo, dois agentes da mesma equipe com o mesmo `consumer_id`), só o primeiro entra no grafo e `unknowns` traz `ID_DUPLICADO`.

**Compatibilidade.** O formato sobe para v2 (`langchain-seif.project-graph.v2` e `langchain-seif.project-descriptor.v2`). O emissor v1, com os ids do banco, continua atrás de `--formato v1` por uma versão e some depois. Os ids `lcs:` dos recursos **dentro** de um release (`lcs:<projeto>/<consumer_id>` e afins, lidos pelo `seif`) são outra camada: um release nomeia o que ele contém; este id nomeia o recurso do projeto. Só o id do próprio release é o mesmo nas duas camadas.
