# Adaptadores e integração

## 1. Princípio

O **projeto** (pasta com `projeto.yaml`, `fontes/`, `skills/`, `grafos/`, `liberacoes.yaml`, `context/`) é a fonte da verdade, e o formato dele é o deste framework. Qualquer outra ferramenta (um desktop, um serviço, um editor) pode:

- **abrir o mesmo projeto** e ter fluxos próprios que o complementam;
- **usar o framework como biblioteca** (`carregar(release)`) ou ler o release e o JSON Schema publicado;
- **escrever um adaptador** na porta `integracao` e guardar o que for dela em `extensoes` do próprio namespace (`x-<adaptador>`).

O framework **não** conhece nenhum consumidor e não carrega regras dele. Cada adaptador reaplica as regras que lhe cabem, **fora** deste repositório.

## 2. Porta `integracao`

`Protocol Integracao`: `nome`, `namespace`, `schema_extensao` (modelo Pydantic do que o adaptador aceita em `extensoes`), `validar(release) -> relatorio` e `exportar(release) -> artefatos`. Registro por lista permitida do operador. Namespace sem adaptador registrado vira aviso do preflight, não erro. As extensões ficam fora do `contrato_digest` e dentro do digest do release. Implementado em `langchain_seif.integracao` (`INTEGRACOES_PERMITIDAS`, `extensoes.yaml`); detalhes no [contrato do release](contrato-do-release.md), seção 7.

## 3. Dois produtos no mesmo projeto

Quando outra ferramenta altera o projeto, o framework **reconhece o que foi feito** comparando o **banco** com o **declarado nos arquivos**:

- `projeto diff` (somente leitura) lista as diferenças entre o banco e os arquivos: comandos, relações, liberações, efeitos, toolkits, skills e grafos.
- Arquivos de segurança (`liberacoes.yaml`, `efeitos.yaml`) só valem depois do **aceite local do operador**: uma ferramenta externa propõe, o operador aceita.
- O banco é derivado dos arquivos (`projeto reconstruir`), nunca o contrário.

## 4. Contrato para quem integra

1. Identificar recursos por **id e pin**, nunca por caminho; dicas locais ficam em `locais.yaml`, fora do digest.
2. Não gravar caminhos absolutos no release nem nas extensões (o manifesto recusa).
3. Escrever liberações e efeitos pela **API autenticada** ou pela CLI com token; escrever os arquivos à mão gera uma pendência de aceite, não uma liberação.
4. Testar contra o JSON Schema (`ReleaseManifest.schema.json`) e os releases de exemplo, no repositório do adaptador.

## 5. Projetos e conteúdos anteriores

A arquitetura deste framework prevalece. Repositórios e desktops anteriores (formato `seif.files.v1`: `seif.yaml`, `agents/<id>/AGENT.md`, `objectives/`, `context.yaml`, `knowledge/`, `policies/`, `tests/*.ctx.md`, `builds/`) **se adaptam**; o framework não muda por eles. Caminhos, na ordem:

1. **Ler no lugar:** adaptador de contexto `seif-files`, somente leitura, fora do núcleo e registrado por lista permitida. O conteúdo continua onde está; a governança (liberação, efeitos, aceite) é do projeto. Serve também de **corpus de conformidade** para o validador de skills e o `PastaResolver`.
2. **Importar a governança, em uma só direção** (`langchain-seif importar projeto` e `importar invariantes`): agentes viram perfis de papel, conexões viram fontes em quarentena, tudo sujeito ao aceite local.
3. **Migrar o conteúdo** apenas se for desejado.

Regras: o conteúdo antigo mora no projeto do cliente, não no repositório do framework; passa pelo filtro de segredos e pela classificação antes de entrar; caminhos absolutos viram id e pin; dado antigo vale como não confirmado até alguém revalidar. O que for específico do formato antigo (`world:`, retenção de traces, federação) fica em `extensoes` de um adaptador.

## 6. Proveniência de ativos do SEIF (`x-seif`)

O namespace `x-seif` em `extensoes` é reservado para **proveniência** de ativos importados do SEIF (rótulo observado, decisão de promoção, digest de captura). É informação, não autoridade: não substitui o aceite local nem o pin `fixo`. Ativos importados de exports (Langfuse, LangSmith Hub) entram como `candidata`. A integração `x-seif` também guarda aqui a identidade de protocolo das skills (`identidade`), quando ligada.
