# Kit de operação comercial (repositório privado): mapa com o `langchain-seif`

Nota interna de trabalho. O framework não cita este repositório. Fonte lida em 2026-12-05 por `gh` (somente leitura, clone descartável em `/tmp`, apagado): `and2carvalho/seif-revenue-ops`, privado, último push 2026-10-24, commit `e920052`.

## O que é

Uma operação pequena de venda e entrega de "confiabilidade de agentes de IA", com cinco papéis (scout, vendas/proposta, entrega, qualidade, engenheiro de confiabilidade de contexto). Roda em Node, sem dependências, sobre um **checkout do seif-context-workstation** (`fc639ea`) e seu motor (`runtime/engine/cli.mjs`). Inclui um coordenador (SQLite: tarefas, leases, retries, orçamento, disjuntor, cadeia de auditoria), um Mission Control local e um produto separado (o Radar de Maturidade, com pagamentos desligados). Depois foi absorvido como kit pelo workstation (apps Vendas e Equipe da suíte).

## Onde se encaixa

É um **projeto consumidor** (uma vertical), do mesmo tipo do laboratório de treino: fica fora do framework e se liga por adaptador. Ele serve de **segunda prova de generalidade** além do `oracle-course` (S11), e é o caso mais forte para a S6c e para o perfil de papel: cinco consumers isolados, com testes que exigem que um papel **não** receba o contexto de outro.

## Formato do contexto e o que não casa hoje

| Kit (`seif-context-workstation.project.v1`, `context/context-project.json`) | Nosso modelo |
|---|---|
| `sources` (pastas) | `context/` com `_comum` e `<consumer>/<objetivo>` (adaptador `pasta`) |
| `layers` com `kind` e `bindings` | camadas e prioridade do resolvedor |
| `profiles[].rules` (`participation`, `mode` inline/retrieve/onDemand, `priority`, `maxItems`, `required`) | prioridade, obrigatória e corte por orçamento; **não há `mode`** |
| `consumers` (objetivo e perfil padrão, orçamento, `render.preamble`) | agente, objetivo, orçamento |
| `tests` (`consumer`, `objective`, `input`, `at`, `expect.include/exclude/includeItems`) | S6c `context/tests/*.yaml` (`deve_incluir`, `nao_deve_incluir`); **sem campo `at`** |

Verificado em sandbox (`HOME` e `SEIF_HOME` temporários):
- `seif ctx` do binário atual **recusa** a pasta com `PROJECT_MANIFEST_REQUIRED: ... Add seif.yaml`. O formato `context-project.json` não é o `seif.yaml` do `seif-cli` 0.8.5.
- Nosso `propor_importacao` (migration scan) devolveu persona, regras e fontes **vazias** para esta pasta: o importador cobre o layout `.ctx.md`, não o `context-project.json`.
- Conclusão: falta um **importador do formato do workstation** (leitura única, proposta, sem aplicar), análogo ao do backlog para `.ctx.md`.

## Peças do kit que valem para o framework (agnósticas)

1. **Aprovação ligada ao payload.** `requestApproval` e `authorize` ligam a aprovação ao `payload_digest`, a validade (14 dias) e o consumo único (`CONSUMED`); agentes não aprovam (`SELF_APPROVAL_FORBIDDEN`); a identidade que decide é o dono, com senha. No nosso lado, `/chats/{id}/retomar` exige o token de **consumidor** e não registra quem decidiu, validade nem digest da chamada aprovada (**não verificado** se o estado pendente já carrega os argumentos; o interrupt os mostra). Vale um brainstorm: princípio de "aprovador" distinto do agente.
2. **Níveis de autonomia 0 a 3** (observar, seguro automático, candidato isolado, efeito governado). Nosso `read` e `write` + aprovação cobre 0 e 3; o nível 2 (candidato em área isolada, aplicado só com aprovação do digest do patch) lembra `escrever_contexto` em quarentena.
3. **Frescor do contexto.** O arquivo de preços tem `updated`, `status: HYPOTHESIS` e `owner_confirmed: false`, com janela de 30 dias. Não temos validade de fonte de contexto; seria `unknown` por obsolescência. É uma lacuna real, genérica.
4. **Varredura de instruções em material não confiável** (padrões de injeção, `UNTRUSTED` marcado, sinalizadores só para revisão humana). Nós escapamos e delimitamos (`<untrusted-context>`), mas não sinalizamos. Possível `unknown` informativo.
5. **Teste de contexto "em um instante"** (`at`): combina com o frescor.
6. **Limites que o kit proíbe sempre** (enviar sem aprovação do texto, destinatário e canal exatos; reescrever evidência histórica; aprovar a si mesmo). Boa lista de invariantes para o modelo de invariantes executáveis.

## Dependência frágil do kit

O kit exige `../seif-context-workstation` em um commit antigo e chama o motor dele. O `seif-cli` agora **carrega o motor próprio** (engine 0.8.5, fixado por sha256) e avisa que os scripts de sincronização do workstation não devem rodar. Para o kit seguir vivo, o contexto precisa ir para `seif.yaml` e `seif ctx`, ou para o nosso release.

## Cuidados

- Contém preços, textos de oferta e rascunhos de abordagem: **não** entram em fixture pública, em docs públicas nem no seed. Os nomes `revenue-ops` e `seif-revenue-ops` devem entrar na lista de nomes sensíveis da S13a/S13c.
- O Radar (pagamentos, site, LGPD) é outro produto e fica fora desta integração.
