# Composição de contexto com o SEIF

Opcional. Quando o projeto conta com outros workspaces do SEIF (documentação, infraestrutura, um repositório irmão), declare-os em `projeto.yaml`:

```yaml
composicao:
  workspaces:
    - {workspace: ws_docs, relacao: PEER, caminho: ../docs}                 # caminho: dica local
    - {workspace: ws_infra, relacao: IMPLEMENTATION_TARGET, acesso: READ}
```

`relacao` é uma de `CONTROL_OF`, `IMPLEMENTATION_TARGET`, `PEER` e `WORKSPACE_RESOURCE`; `caminho` é relativo ao projeto.

## Exportar e planejar

```bash
uv run langchain-seif composicao exportar --equipe 1 --objetivo responder --saida context-compose.yaml [--planejar]
```

O arquivo segue o formato `context-compose/v0` do `seif` em três partes: a composição portável (os workspaces), o overlay do host (os caminhos locais) e a perspectiva (o objetivo e o perfil de contexto). `--planejar` roda `seif compose plan --json`, que só normaliza e compara com a projeção de leitura; nunca concede, materializa nem aplica.

Com `composicao` declarada, o **preflight** faz o mesmo plano para cada objetivo: workspace pendente vira `COMPOSICAO_PENDENTE` (`READY_WITH_UNKNOWNS`), porque a autoridade da composição é do engine e nenhum padrão a preenche; sem o binário, `COMPOSICAO_NAO_VERIFICADA`; declaração inválida, `COMPOSICAO_INVALIDA` (`BLOCKED`). Projeto sem `composicao` não muda nada.

## Membros como condição de fluxo

A condição `membro_presente: <nome>` é verdadeira quando `seif workspace member list --json`, rodado no workspace, lista o membro. Sem o `seif` ou fora de um contêiner, é falsa. A consulta só acontece quando um passo usa a condição.

## Pod

O pod do engine é composição na conta (escrita remota) e fica fora do framework: os verbos `pod` e as mutações do `compose` (`up`, `push`, `pull`...) são recusados pelo executor do `seif`. Um pod entra só como referência, em `extensoes.yaml`:

```yaml
release:
  x-seif: {pod: dono/pod-de-contexto}
```
