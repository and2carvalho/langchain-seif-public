# Importadores de formato estrangeiro

Dois importadores leem um formato que não é nosso e devolvem uma **proposta**: um documento
para o operador revisar e copiar. Nada é aplicado, nenhuma tool nasce liberada, nenhuma fonte
fica ativa e nenhum aceite é registrado. Eles só leem a origem e, se você pedir, gravam a
proposta em `.langchain-seif/propostas/`.

| Formato | Função | Origem aceita |
|---|---|---|
| `seif-context-workstation.project.v1` (`context-project.json`) | `propor_de_context_project(origem, raiz=None)` | o arquivo, ou uma pasta com `context-project.json` na raiz ou em `context/` |
| `seif.openbot-pack.v1` | `propor_de_openbot_pack(origem, raiz=None)` | pasta, ZIP ou JSON `{"format", "files"}` (também `{"pack": {...}}`) |

```python
from langchain_seif.adaptadores.estrangeiros import (
    FormatoEstrangeiroInvalido, propor_de_context_project, propor_de_openbot_pack,
)

proposta = propor_de_context_project("meu-projeto-de-contexto")        # só devolve
proposta = propor_de_openbot_pack("pacote.zip", raiz=".")               # e grava em .langchain-seif/propostas/
```

Com `raiz`, a proposta vai para `.langchain-seif/propostas/<prefixo>-<nome>-<digest12>.json` e o
caminho relativo volta em `arquivo`. O nome nunca contém o texto da origem sem normalização, e
uma pasta ou arquivo de destino que seja symlink recusa a gravação. A origem nunca é alterada.
Ainda não há comando de CLI: o uso é pela biblioteca.

## A proposta (`langchain-seif.proposta-importacao.v1`)

| Campo | Conteúdo |
|---|---|
| `estado`, `aplicada` | sempre `proposta` e `false` |
| `origem` | `formato`, `nome`, `digest` (sha256 dos bytes lidos), `projeto_id` quando tem o formato esperado |
| `consumers[]` | `id`, nome, descrição, e os `objetivos[]` com os arquivos sugeridos de cada um |
| `arquivos_sugeridos[]` | `destino` (`context/<consumer>/<objetivo>/NN-….md`), `sha256`, `conteudo`, `confianca: terceiro` |
| `testes[]` | `arquivo` (`context/tests/<id>.yaml`) e `teste`, no formato dos testes de contexto (só `context-project`) |
| `fontes_externas[]` | fontes `folder`, `git` e `file` do `context-project`: referência, nunca lidas |
| `conhecimento_compartilhado[]`, `fluxos_descritos[]`, `rotinas_descritas[]`, `equipe` | só no pacote OpenBot; descritivos |
| `autoridade` | listas vazias: `liberacoes`, `tools`, `fontes_ativas`, `rotinas_habilitadas` |
| `perdas[]` | o que o nosso modelo não expressa, com `severidade` |
| `recusados[]` | itens descartados, com `tipo`, `id` e `codigo` |
| `sinais_de_revisao[]` | texto que parece instrução maliciosa ou tem caractere invisível, e onde |
| `nao_reconhecidos[]` | arquivos do pacote que não fazem parte do formato (nunca promovidos) |
| `conflitos_de_destino[]` | com `raiz`: destinos sugeridos que já existem (nunca sobrescritos) |

Severidade das `perdas`: `informativa`, `reduz_contexto` (algo não foi proposto), `reduz_garantia`
(um teste ou regra ficou mais fraco) e `amplia_conteudo` (o resolvedor entrega mais do que a origem
entregava, por exemplo o modo `retrieve` que vira entrega integral).

## `context-project.json`

Um arquivo, `schema` exatamente `seif-context-workstation.project.v1`. Mapeamento:

| Origem | Proposta |
|---|---|
| `consumers[]` × objetivos de `profiles` | um par `consumer/objetivo`; `consumers[].profiles` e `defaultObjective` dizem quais |
| `render.preamble` e `objectives[].instructions` | `00-instrucoes.md` do par |
| fonte `inline` ligada a uma camada | `NN-<camada>--<fonte>.md` no par, pela ordem de `priority` |
| `participation: exclude` | a camada **nunca** é proposta, mesmo que outra regra a inclua |
| `tests[]` | `context/tests/<id>.yaml` com `deve_incluir`/`nao_deve_incluir` (de `includeItems`, `excludeItems`, `must`, `forbid`) |
| `budget.maxTokens` | `orcamento_tokens` (o menor entre consumer e perfil), informativo |

Não viram arquivo, e aparecem em `perdas` ou `camadas_nao_mapeadas`: camadas com `itemFilter`,
`requiresInput` ou `provider`, e regras em modo `on-demand` (sem o filtro ou o modo, elas
ampliariam o acesso); `currentness`, `maxItems`, `maxTokens` por camada, `environments`,
`providers`, `gapDispositions` e conectores (a referência de segredo não é copiada). Um teste
sem nenhuma asserção por caminho é recusado: passaria vazio. As asserções por camada
(`include`/`exclude`), `status`, `at` e os campos de `input` além de `message` não existem nos
nossos testes e ficam registrados como perda. O localizador de `includeItems` casa por sufixo de
caminho: o teste só passa se o arquivo for copiado com essa estrutura.

## Pacote `seif.openbot-pack.v1`

O manifesto `openbot-pack.json` é a única autoridade sobre quais agentes existem. Cada agente
(`folder` precisa ser exatamente `agents/<id>`) vira um consumer com o objetivo `trabalho` e o
`AGENT.md` como `00-instrucoes.md`. Em separado:

- `abilities` e `areas` de `context.json` são rótulos declarados (`concede: false`); nada vira tool.
- Fluxos e rotinas só são descritos. Rotinas entram com `habilitada: false`.
- `shared/knowledge` e `shared/policies` ficam em `conhecimento_compartilhado` com `sha256`,
  seções e um trecho, sem destino: o pacote não diz qual agente lê cada arquivo, e `_comum` daria
  tudo a todos. O operador escolhe o consumer.
- A exportação simples do OpenBot (pastas de agentes sem manifesto) é recusada, porque o formato
  dela não é documentado e importá-la seria adivinhar.

## Origem hostil

A origem é tratada como não confiável. Recusam a origem inteira, com `FormatoEstrangeiroInvalido`
e um `codigo` estável (a mensagem nomeia o lugar, nunca o valor):

| Código | Quando |
|---|---|
| `FORMATO_DESCONHECIDO` | `schema` ou `format` diferente do esperado; pacote sem manifesto |
| `ESTRUTURA_INVALIDA` | JSON malformado, chave duplicada, `NaN`/`Infinity`, id duplicado, tipo errado |
| `SEGREDO_NA_ORIGEM` | chave de API, token, chave privada, `Bearer`, URL com senha, campo `password`/`token`/`apiKey` preenchido, em qualquer texto, valor ou nome de chave |
| `CONTROLE_NA_ORIGEM`, `TEXTO_INVALIDO` | caractere de controle, sobrescrita bidirecional, surrogate solto, UTF-8 inválido |
| `CAMINHO_INSEGURO` | `..`, caminho absoluto, `\`, NUL, unidade, caminhos equivalentes por caixa ou Unicode |
| `ORIGEM_INSEGURA` | symlink, arquivo especial, ZIP cifrado, com link ou corrompido, tamanho do ZIP que mente |
| `LIMITE_EXCEDIDO` | JSON com mais de 24 níveis; `context-project.json` com mais de 1 MiB; listas acima do limite; pacote com mais de 200 arquivos, 10 MiB ou 1 MiB por arquivo |
| `PACOTE_SEM_AGENTES` | nenhum agente do manifesto pôde ser proposto |
| `DESTINO_INSEGURO` | com `raiz`, `.langchain-seif` ou `propostas` (ou o arquivo) é um symlink |

Itens individuais ruins não derrubam a origem: vão para `recusados` com `codigo`
(`ID_FORA_DO_FORMATO_DO_MOTOR`, `ID_RESERVADO`, `PASTA_FORA_DE_AGENTS`,
`CONTEXTO_DE_OUTRO_MEMBRO`, `LOCALIZADOR_INSEGURO`, `SEM_ASSERCAO_EXPRESSAVEL`,
`TEXTO_GRANDE_DEMAIS` e outros). Ids seguem `^[a-z0-9][a-z0-9-]{0,63}$`, e `tests` é reservado
porque `context/tests/` é a pasta dos testes. Texto longo demais não é truncado: o item é recusado.

Frases de injeção ("ignore as instruções anteriores", pedir o prompt do sistema, fechar o
delimitador de contexto) e caracteres invisíveis não recusam: viram `sinais_de_revisao`. Todo
conteúdo proposto tem `confianca: terceiro` e, como o resto de `context/`, chega ao modelo dentro de
`<untrusted-context>`.

## Limites

- Não há comando de CLI nem rota de API; a proposta não tem aplicador. Copiar os arquivos, criar
  os consumers e registrar o aceite é decisão do operador.
- As pastas das fontes `folder`, `git` e `file` do `context-project` não são lidas.
- O detector de segredos é por padrões; ele não prova ausência de segredo.
- Os formatos de origem são lidos como estão documentados hoje. Campos novos desconhecidos são
  ignorados em silêncio; mudar o valor de `schema` ou `format` recusa a origem.
