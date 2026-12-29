# Espacial euclidiano

Recursos de contexto podem ter posição num **espaço** nomeado, e um seletor opcional usa a posição do ator e do agente para **reordenar** o que já foi selecionado. O espaço nunca amplia permissão: nada entra nem sai do contexto, nenhuma tool muda.

## Posição do recurso

No front matter do arquivo de contexto:

```markdown
---
espacial: {espaco: contexto, nexusId: n1, location: {x: 1, z: 2}, gravity: 1, magnetism: 0.5}
---
# Regras de devolução
```

Ou num `.espacial.yaml` da pasta (o front matter vence):

```yaml
espaco: contexto
recursos:
  regras.md: {location: {x: 1, z: 2}, gravity: 1, magnetism: 0.5}
```

`espaco` diz qual espaço é (pesos, contexto, topologia e layout visual são espaços distintos). Valor ausente ou inválido deixa o recurso sem posição. Os limites são os do motor de contexto do SEIF: `|x|` e `|z|` até 100, `gravity` e `magnetism` de 0 a 100. Os adaptadores `pasta` e `seif-files` leem a posição; ela vai para `fontes[].espacial` e não para o texto que o modelo lê. No release, o `.espacial.yaml` da pasta entra como `espacial.yaml`.

## Seletor

A dica de execução nomeia o espaço e traz a posição do ator e do agente, nas entradas do grafo:

```python
espacial = {"espaco": "contexto", "nexusId": "n1", "ator": {"x": 0, "z": 0}, "agente": {"x": 10, "z": 0}}
agente.invoke({"messages": [...], "inputs": {"input": "...", "espacial": espacial}}, config)
```

`espaco` é obrigatório e `nexusId` é opcional. Só é pontuado o recurso do mesmo espaço e do mesmo nexus: com `nexusId` na dica, o do recurso tem de ser igual; sem ele, um recurso que declara nexus fica de fora. Dica sem espaço, sem ator, sem agente ou fora dos limites é ignorada.

Cada recurso elegível recebe `score = g/(1 + d_ator) + m/(1 + d_agente)`, com `d` a distância euclidiana (`hypot`), `g` a `gravity` e `m` o `magnetism`. Os elegíveis trocam de lugar entre si por score, com desempate pela ordem original; os demais (sem posição, de outro espaço ou de outro nexus) ficam onde estavam; a entrada do usuário continua por último. Sem a dica, nada muda. A evidência (com `espaco`, `nexusId`, `reordenadas` e `fora_do_espaco`) fica em `context_ref.espacial` e o score em `fontes[].espacial.score`.

Pesos ausentes valem 1; zero explícito continua válido. Se um recurso do espaço e nexus solicitados declarar posição inválida, a ordenação não é aplicada e a evidência registra `aplicado: false` e `motivo: posicao_invalida`. O engine coloca pontuados antes dos demais; aqui os pontuados trocam apenas entre si, preservando os lugares dos outros recursos.

A dica não entra no release, no digest nem no aceite. Testes de contexto aceitam `espacial` (a dica) e `ordem_esperada` (a ordem relativa das fontes).
