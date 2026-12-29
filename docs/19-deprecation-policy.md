# 19. Política de depreciação e compatibilidade

## Regras gerais

1. **Leitura compatível, escrita canônica:** identificadores ou assinaturas substituídos continuam aceitos apenas na leitura durante a janela de transição, sempre emitindo `DeprecationWarning` (com `stacklevel` apontando para o frame do chamador); novos casos de schema legado também registram `logger.warning`. Todo escritor emite **exclusivamente** o formato canônico vigente.
2. **Sem fallback silencioso de segurança:** mudanças que endurecem validação, digest ou fronteiras de autoridade falham fechado imediatamente; depreciações nunca preservam bypass de integridade ou permissão.
3. **Janela de remoção:** um item depreciado permanece suportado na leitura por pelo menos um ciclo de release completo após a publicação do substituto canônico e só é removido após registro em changelog e verificação dos consumidores conhecidos.
4. **Contratos de protocolo (`seif.*.v1`):** alterações incompatíveis exigem nova versão de schema (`v2`), nunca mutação silenciosa de um identificador `v1`.

## Depreciações vigentes

| Item legado | Substituto canônico | Comportamento atual | Critério de remoção |
|---|---|---|---|
| Schema `"seif-composition.v1"` (`LEGACY_COMPOSITION_SCHEMA_V1`) | `"seif.composition.v1"` (`COMPOSITION_SCHEMA_V1`) | Aceito apenas na leitura em `Composition.__init__`, `Composition.from_dict`, `Composition.from_protocol_dict` e `parse_composition_v1`, emitindo `DeprecationWarning` (no frame do chamador) e `logger.warning`. Escritores (`to_dict`, `to_protocol_dict`, `parse_composition_v1`) emitem somente `"seif.composition.v1"`. | Após todos os consumidores do ecossistema migrarem e um ciclo completo de release sem leituras legadas. |
| `Surface.boot.save(preset=...)` | `Surface.boot.load(preset=..., workspace=...).save(workspace)` | Emite `DeprecationWarning` e delega para o fluxo explícito. | Próxima revisão minor após migração dos testes/clientes. |
| `Workstation` (`seif_editor.boot`) | `Studio` | `Workstation` continua exportado como subclass compatível, emite `DeprecationWarning`, e usa os presets canônicos `studio` (`home`, `compose`, `graph`, `explore`). O `SurfaceBootManager` resolve a classe-base `Workstation` para `Studio`; aplicações existentes que liam `workstation`/`mundo` passam a receber `studio`/`/explore`. | Remover em 2027-01-31, após a migração dos consumidores. |

## Como verificar avisos

Execute sua suíte com `pytest -W error::DeprecationWarning` (ou filtre por `langchain_seif`) para detectar usos legados antes da remoção.
