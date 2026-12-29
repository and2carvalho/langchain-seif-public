# Coleção de defaults SEIF

`langchain_seif.defaults` expõe uma coleção versionada de skills, políticas de contexto e descrições declarativas de tools. O manifesto do pacote é `langchain_seif/defaults/collection.json`; seu contrato versionado está em `collection.schema.json` (`LANGCHAIN-SEIF-DEFAULTS-v1`). A coleção desta revisão tem versão `1.0.0` e digest `sha256:0a8f14f6ee6aa6a1c5ccd0d4f33d03899b4b0cf026d9f8b42dafcd2a4e1c0824`.

## Integridade e proveniência

Cada item contém ID de asset, origem SEIF (workspace, asset e caminho de origem), versão SEIF, digest do conteúdo empacotado, licença, classificação e ID/digest da decisão ratificada de promoção. Arquivos recebem SHA-256 e tamanho individual. O digest da coleção cobre seu manifesto canônico; o chamador também precisa fixar esse digest fora do pacote:

```python
from langchain_seif.defaults import load_default_collection

defaults = load_default_collection(expected_digest="sha256:<digest fixado pelo consumidor>")
```

Sem pin externo a carga recusa. Alterar manifesto, origem, decisão, classificação ou bytes empacotados invalida a âncora ou o digest dos arquivos. Isso detecta divergência; não é assinatura nem prova de publicação.

## Seleção explícita

Importar o módulo ou instalar o wheel não ativa conteúdo. O chamador precisa invocar `load_default_collection`, com digest pinado, e pode selecionar um subconjunto por `select_defaults(collection, include_ids=[...])`. Um override só estreita os IDs da coleção; ID desconhecido é recusado. Políticas podem ser lidas por referência/digest com `resolve_context_policy`; o merge com override só reduz orçamento, idade, limites por camada e expansão. Verbo ou camada novos são recusados. Uma declaração de tool não contém executor e continua exigindo autorização externa; nenhuma função deste módulo executa tools.

## Conteúdo desta versão

Esta versão inclui as versões promovidas e classificadas como INTERNAL de `seif-context-cascade`, `seif-headless-browser` e `seif-asset-promotion`. O conteúdo veio de exportações verificadas do store SEIF com `seif artifact export`; o `version_digest` aponta para o asset governado e `digest` para os bytes desta coleção.

Não incluí assets que citam paths ou estrutura operacional de um workspace específico. As policies orchestrator/executor/hotfix foram mantidas fora porque os arquivos atuais não trazem licença individual nem um registro de ativo promovido com classificação/proveniência comprováveis. O seed de tools existente é específico do toolkit SEIF e não tem decisão de promoção como default genérico. Por isso `context_policy` e `tool` são tipos suportados pelo schema, mas não há itens dessas categorias na coleção 1.0.0. Assets não elegíveis não são automaticamente absorvidos, transformados ou promovidos.

## Intake de candidatos

`stage_local_candidate` lê um Agent Skill, `AGENTS.md` ou catálogo JSON local e devolve metadados, origem, licença e digest com status `candidate`. É uma operação local de leitura: não consulta catálogos, executa scripts, copia arquivos, promove o candidato ou o adiciona ao release. Só um item já promovido pode ser serializado como default.

## Estado de entrega

Os testes de integração do wheel verificam que os recursos estão dentro do artefato local e que um cliente limpo consegue carregá-los com um pin. Isso não afirma que o wheel foi publicado, instalado num consumidor ou usado em produção. A coleção não é anexada automaticamente ao `ReleaseManifest` de um projeto; a ativação e o pin permanecem explícitos no consumidor.
