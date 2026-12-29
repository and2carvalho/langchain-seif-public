# Schemas do contrato de view (vendorizados)

Cópia dos schemas candidatos de `seif-schema/experiments/view/` (commit `69ffff1`), usados para
validar `seif.view.v1`, `seif.view-app.v1` e `seif.view-source-type.v1`. **Não edite.** A única diferença para a origem é um texto de exemplo na `description` de `WireFormat` em `common.schema.json` (higiene do repositório público); `DIGESTS.json` guarda o digest da cópia e o da origem, e o teste confere que o resto do arquivo é idêntico. Para atualizar,
copie os arquivos novos e registre os digests em `DIGESTS.json`; `tests/test_g_views.py` confere cada
arquivo contra o digest registrado (e, se a variável `SEIF_SCHEMA_VIEW_DIR` apontar para a origem, contra ela).

As regras semânticas R1 a R25 da spec são normativas e não cabem em JSON Schema; o servidor implementa
em `langchain_seif.views` as que não dependem de catálogo de componentes nem de registro de source types.
