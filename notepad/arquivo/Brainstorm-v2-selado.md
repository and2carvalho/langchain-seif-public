# Brainstorm v2

Aberto em 2026-12-03, depois de selar o [v1](arquivo/Brainstorm-v1-selado.md). Desenho e fatos do tema atual: [docs/12](../docs/12-fluxo-de-papel-e-skills.md). Decisões 1 a 64: [docs/06](../docs/06-handoff-avaliacao.md).

**Regras deste arquivo**
- Só entra o que **não foi respondido** pelos docs nem pelas decisões.
- Ao responder, a decisão vai para `docs/06` e a pergunta sai daqui (o histórico fica no git).
- Fatos verificados trazem a fonte. O que não foi verificado diz isso.

---

## Parte C. Skills, contexto versionado e pacotes de estrutura

Contexto: o dono quer mudar contexto e skills **sem deploy de código**, por nova versão, e absorvê-los na store SEIF (ingestão, compressão), com qualquer integração do LangChain e do LangGraph. Fatos e desenho: `docs/12`, seções 2 a 4.

| # | Pergunta | Recomendação | Estado |
|---|---|---|---|
| C3 | Skill nunca concede tool (**implementado e testado**). Pode uma skill **estreitar** o conjunto de tools enquanto está ativa (nunca ampliar)? | Só depois da S7b, se houver caso de uso | adiada |
| C7 | Pods do `seif` como fonte opcional de condições (backlog; sem dependência, decisão 65). **Não verificado** se uma pasta lite pode ser membro de um pod. | Backlog | backlog |

## Parte E. Grafo de evidência, fluxos herdáveis e RAG

Todas respondidas (decisões 69 e 70); a implementação é o roadmap futuro **S12**. Sem pendências nesta rodada. Antes do código: ler o código do `seif evidence` e um store real para validar a tipologia ([docs/13](../docs/13-grafo-de-evidencia.md)).

## Parte D. Pendências que seguem abertas

| # | Pergunta | Recomendação | Estado |
|---|---|---|---|
| H1 | **Testes de contexto por seção** (inspirados nos `tests/*.ctx.md` do formato anterior: uma `query` e uma lista `must` de seções que devem aparecer no contexto resolvido): queremos uma versão **nossa** e agnóstica, rodando contra `resolver_contexto`? Exigiria endereçar por título do Markdown (`arquivo.md#secao`) e registrar as seções em `fontes`. | Sim, depois da S7b; sem depender do formato antigo | aberta |
| D2 | **Verificações do spike do Workstation** (`docs/09`, seção 6) | Só quando houver o adaptador | em espera |

---

## Como usar este arquivo

Responda por número (`C1: sim`, `D1: ok`). Respostas parciais servem.
