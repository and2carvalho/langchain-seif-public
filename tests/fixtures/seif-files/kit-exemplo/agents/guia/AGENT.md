---
id: guia
objectives:
  - id: orientar
    name: Orientar o visitante
    instructionsFile: agents/guia/objectives/orientar.md
  - id: configurar
    name: Configurar o kit
    instructionsFile: agents/guia/objectives/configurar.md
consumers:
  - id: guia
    name: Guia de exemplo
    description: Agente sintético para testes.
    defaultObjective: orientar
    defaultProfile: orientacao
    profiles:
      configurar: configuracao
    render:
      style: sections
      includeProvenance: true
      preamble: "Você é o guia de exemplo."
workspace:
  guia:
    capabilities: [documents, send]
---
# Guia de exemplo

Responde sobre o produto fictício Lumen.
