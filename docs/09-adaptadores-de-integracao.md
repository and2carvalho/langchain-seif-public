# 09. Adaptadores de integração e projetos compartilhados

**Decisões do dono:** 55 (agnosticismo), 72 (a fonte da verdade é o projeto deste framework; outros implementadores integram por adaptador) e 71 (aceite local).

## 1. Princípio

O **projeto** (pasta com `projeto.yaml`, `fontes/`, `skills/`, `grafos/`, `liberacoes.yaml`, `context/`) é a fonte da verdade, e o formato dele é o deste framework. Qualquer outra ferramenta (um desktop, um serviço, um editor) pode:

- **abrir o mesmo projeto** e ter fluxos próprios que o complementam;
- **usar o framework como biblioteca** (`carregar(release)`) ou ler o release e o JSON Schema publicado;
- **escrever um adaptador** na porta `integracao` e guardar o que for dela em `extensoes` do próprio namespace (`x-<adaptador>`).

O framework **não** conhece nenhum consumidor e não carrega regras dele (decisão 55). Cada adaptador reaplica as regras que lhe cabem, **fora** deste repositório.

## 2. Porta `integracao`

`Protocol Integracao`: `nome`, `namespace`, `schema_extensao` (modelo Pydantic do que o adaptador aceita em `extensoes`), `validar(release) -> relatorio` e `exportar(release) -> artefatos`. Registro por lista permitida do operador. Namespace sem adaptador registrado vira aviso do preflight, não erro. As extensões ficam fora do `contrato_digest` e dentro do digest do release. **Implementado na S9c** (`langchain_seif.integracao`, `INTEGRACOES_PERMITIDAS`, `extensoes.yaml`); detalhes em [10](10-contrato-de-exportacao.md), seção 7.

## 3. Dois produtos no mesmo projeto

Quando outra ferramenta altera o projeto, o framework **reconhece o que foi feito** comparando o **banco** com o **declarado nos arquivos**:

- `projeto diff` (somente leitura) lista as diferenças entre o banco e os arquivos: comandos, relações, liberações, efeitos, toolkits, skills e grafos.
- Arquivos de segurança (`liberacoes.yaml`, `efeitos.yaml`) só valem depois do **aceite local do operador** (decisão 71): uma ferramenta externa propõe, o operador aceita.
- O banco é derivado dos arquivos (`projeto reconstruir`), nunca o contrário.

## 4. Contrato para quem integra

1. Identificar recursos por **id e pin**, nunca por caminho; dicas locais ficam em `locais.yaml`, fora do digest.
2. Não gravar caminhos absolutos no release nem nas extensões (o manifesto recusa).
3. Escrever liberações e efeitos pela **API autenticada** ou pela CLI com token; escrever os arquivos à mão gera uma pendência de aceite, não uma liberação.
4. Respeitar os eixos epistêmicos, o `INFERRED` das arestas derivadas de embedding e o histórico de mudança de status ([13](13-grafo-de-evidencia.md)).
5. Testar contra o JSON Schema (`ReleaseManifest.schema.json`) e os releases de exemplo, no repositório do adaptador.

## 5. Primeiro consumidor de referência (issue #2)

Um laboratório externo propõe exportar artefatos de releases imutáveis como fixtures sintéticas de avaliação, em repositório separado. Serve de teste do contrato acima. Estado das respostas (confirmadas pelo dono, decisão 76, e postadas na issue):

| Pergunta da issue | Resposta |
|---|---|
| O limite é um adaptador externo sobre releases e esquemas publicados? | Sim (decisões 55, 69 e 72) |
| Quais campos são estáveis para referenciar artefatos? | Estáveis em `versao_formato = 1`: `versao_formato`, `projeto`, `equipe`, referências de `fontes`, `toolkits`, `skills` e `grafos` (`id` e `pin` `sha256` ou `commit`), `policy_digest`, `tools[]` (`nome`, `max_chamadas`, `timeout_ms`, `aprovacao`). **Variam:** `runtime` (versões do ambiente de construção, que também mudam o `digest` do release; não usar o `digest` sozinho como chave de divisão treino/validação/teste, e sim `projeto` mais os pins), `adaptadores`, `observabilidade`, `extensoes` (do adaptador) |
| O exportador vive fora, sem mudança no núcleo? | Sim |

**Estado (S9a):** o release traz o **conteúdo** dos artefatos, cada arquivo com `sha256` (`artefatos[]`), além das referências; a tabela de estabilidade por `versao_formato` está em [10](10-contrato-de-exportacao.md), seção 5, e o release sintético de referência em `tests/fixtures/release-exemplo/`. Fluxos e perfis de papel já entram no release; as arestas de evidência seguem no roadmap futuro (S12). Licença, revisão de origem e estado de redação são **metadados do exportador**, não do framework.

## 7. Projetos e conteúdos anteriores (decisão 79)

A arquitetura deste framework prevalece. Repositórios e desktops anteriores (formato `seif.files.v1`: `seif.yaml`, `agents/<id>/AGENT.md`, `objectives/`, `context.yaml`, `knowledge/`, `policies/`, `tests/*.ctx.md`, `builds/`) **se adaptam**; o framework não muda por eles. Caminhos, na ordem:

1. **Ler no lugar:** adaptador de contexto `seif-files`, somente leitura, fora do núcleo e registrado por lista permitida. O conteúdo continua onde está; a governança (liberação, efeitos, aceite) é do projeto. Serve também de **corpus de conformidade** para o validador de skills e o `PastaResolver`.
2. **Importar a governança, em uma só direção** (S6b): agentes viram perfis de papel (S7b), conexões viram fontes em quarentena, tudo sujeito ao aceite local.
3. **Migrar o conteúdo** apenas se for desejado.

Regras: o conteúdo antigo mora no projeto do dono, não no repositório do framework; passa pelo filtro de segredos e pela classificação antes de entrar; caminhos absolutos viram id e pin; dado antigo vale como não confirmado até alguém revalidar. O que for específico do formato antigo (`world:`, retenção de traces, federação) fica em `extensoes` de um adaptador.

## 6. Notas de trabalho

O mapa de campos feito para um consumidor desktop concreto está em `notepad/adaptadores/mapeamento-consumidor-desktop.md`. É uma nota, não parte do contrato.

## Proveniência de ativos do `seif-cli` (`x-seif`)

Decisão 92 (P1): o namespace `x-seif` em `extensoes` é reservado para **proveniência** de ativos importados do `seif-cli` (rótulo observado, decisão de promoção, digest de captura). É informação, não autoridade: não substitui o aceite local (decisão 71) nem o pin `fixo`. Os adaptadores Langfuse e LangSmith Hub do CLI são importadores offline de export; seus ativos entram aqui como `candidata`.
