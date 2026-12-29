# Perfis de papel, fluxos e skills

## Perfil de papel

Um perfil de papel reúne as instruções, o **fluxo de ancoragem**, os toolkits, a policy e as invariantes de um papel. Objetivos referenciam o perfil; a policy do perfil só estreita a do agente.

## Fluxo

Um fluxo é um arquivo do projeto, `fluxos/<id>.yaml`, separado das skills: ele **executa** (chama capacidades em ordem, com condições), enquanto uma skill é texto que o modelo escolhe ler. Da mesma declaração saem um `StateGraph` determinístico e um texto de instruções.

```yaml
id: ancoragem
passos:
  - id: verificar-store
    tipo: verificacao
    verifica: {existe: ".seif"}
    em_sucesso: governanca
    em_falha: propor
  - id: governanca
    capacidade: ler_regras_de_governanca
    grava_em: regras
    em_sucesso: fim
  - id: propor
    capacidade: propor_init
    em_sucesso: fim
```

- **Passo:** `id`, `capacidade` (ou `tool`), `quando`, `em_sucesso`, `em_falha`, `grava_em`; tipos `verificacao`, `humano`, `skill`. Fluxos podem estender outro (`extends`, `remover`) e chamar subfluxos.
- **Condições** (conjunto fechado, sem execução de código): `existe(caminho)`, `glob(padrão)`, `perfil == x`, `papel == x`, `capacidade_presente(x)`, `membro_presente(x)` (ver [composição](composicao.md)), `nao` e listas (E). Caminhos são relativos e confinados ao workspace.
- **Ligação:** cada capacidade abstrata (`detectar_workspace`, `ler_regras_de_governanca`, `verificar_saude`, `listar_pendencias`, `garantir_estrutura`, `registrar_decisao`, `propor_init`, `buscar_memoria`, `propor_memoria`) é ligada pelo operador a uma tool do projeto. Trocar a tool é trocar a ligação, sem editar o fluxo; a ligação recusa tool de efeito maior que o da capacidade. `detectar_workspace` tem uma ligação padrão por sondagem de arquivos.
- Passo com efeito `write` segue as regras de qualquer tool: quarentena, aprovação humana, `call_id`. O fluxo não é atalho.
- Fluxos são arquivos de segurança (aceite local) e entram no release fixados por `sha256`.

O `projeto novo` traz um fluxo de ancoragem de exemplo (`fluxos/ancoragem.yaml`), enxuto e editável; nenhum passo é obrigatório.

## Skills

Uma skill é uma pasta no formato [Agent Skills](https://agentskills.io/specification): `SKILL.md` com `name` (igual ao nome da pasta) e `description`, e arquivos opcionais. Divulgação progressiva: nome e descrição entram no prompt; o corpo é lido sob demanda por uma tool.

- Fontes: `pasta` (`skills/` do projeto, padrão) ou `langfuse` (por versão ou rótulo).
- Seleção: `fixo` (versão e `sha256`; obrigatório em release e em produção) ou `rotulo` (só em desenvolvimento; `LANGCHAIN_SEIF_AMBIENTE=producao` bloqueia).
- **Skill nunca concede nem estreita tools.** `allowed-tools` da especificação é apenas uma dica não autoritativa (`c20-decision-2026-12-28-sweep-lote-2#27`); o acesso a tools é sempre toolkit, policy e liberação.
- `render.preamble` e textos de terceiros nunca viram instrução de sistema.
