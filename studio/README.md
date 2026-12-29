# LangChain SEIF Studio

Interface web local para **inspecionar** e **compor** um projeto langchain-seif **pela API do framework**. O Studio não tem regra de
domínio: preflight, policy, contexto, aceite e release vêm da API ou do CLI. O pacote Python não depende dele (`pip install` não vê
`studio/`).

![Explorador](docs/screenshots/01-explorar-composicao.png)

> **Nota (consolidação de interface):** a superfície unificada do produto está consolidada no **SEIF Studio** (`seif-editor` / `app.seifprotocol.com`). Este diretório permanece como interface local de referência enquanto a migração conclui; o Workstation legado (`:5173` / `:10000`) está sendo aposentado.

## Rodar

Precisa de Node 22 ou mais novo. Em dois terminais, na raiz do repositório:

```bash
# 1. a API, aceitando a origem do Studio (a porta do Studio é fixa: 5180)
LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS='["http://127.0.0.1:5180"]' langchain-seif servir --projeto ../meu-projeto

# 2. o Studio (só em 127.0.0.1)
cd studio && npm install && npm run dev      # http://127.0.0.1:5180
```

Na tela de conexão informe a API (padrão `http://127.0.0.1:8000`), o Workstation (padrão `http://127.0.0.1:5173`) e os tokens.
A API e o Workstation escutam em loopback. O modo HTTPS remoto abaixo expõe os serviços por um proxy reverso sem mudar o bind dos processos.

### Abrir o Studio por HTTPS em rede remota

Declare no `projeto.yaml` os nomes que o proxy publicará. A origem é o nome HTTPS do Studio (porta 443); o host autoriza a API pública na porta 8443:

```yaml
rede_confiavel:
  origens:
    - https://studio.example.test
  hosts:
    - studio.example.test
```

As declarações são opcionais e se somam a `LANGCHAIN_SEIF_API_HOSTS_PERMITIDOS` e `LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS`. Sem declaração, os hosts remotos e origens continuam recusados. O endpoint de leitura `GET /api/rede-confiavel` publica somente as URLs HTTPS declaradas para API (`:8443`) e Workstation (`:10000`), sem tokens nem caminhos locais. O Studio consulta esse endpoint sem credenciais e só aceita URLs que ele publicou. O HTTPS é obrigatório fora do loopback.

Inicie a API e o Studio como no exemplo local acima, mantendo a API em `127.0.0.1:8000` e o servidor do Studio em `127.0.0.1:5180`. O daemon do Workstation também precisa escutar em `127.0.0.1:10000`. O proxy HTTPS encaminha os serviços para o nome público escolhido.

Configure o proxy reverso HTTPS para encaminhar as portas públicas 443, 8443 e 10000 aos serviços locais 5180, 8000 e 10000, respectivamente. O proxy e o DNS dependem do ambiente de hospedagem.

Abra `https://studio.example.test` no navegador da outra máquina. A tela sugere os endereços da API e do Workstation para esse nome e confirma ambos com a lista publicada pela API antes de aceitar os tokens. Informe os tokens normalmente; eles permanecem só em memória e só seguem para a API HTTPS declarada. Não use `langchain-seif servir --host` fora do loopback: o proxy é quem recebe as conexões de rede. O proxy deve ser configurado pelo administrador da rede.

### Allowlist de CORS da API

A API só responde a um navegador cuja origem esteja em `rede_confiavel.origens` ou `LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS` (lista JSON; vazia por padrão, sem
CORS aberto). Para o Studio, coloque exatamente `http://127.0.0.1:5180` (sem barra final). Sem isso o navegador recebe 403 de origem
ou "sem resposta"; o Studio mostra esse motivo. Para acesso remoto, declare a origem HTTPS do proxy em `rede_confiavel.origens`; a API mantém o bind `127.0.0.1:8000`, aceita o Host público declarado em `:8443` e continua recusando outros hosts.

### Tokens

| Campo | Para quê |
|---|---|
| operador | todas as escritas (equipe, toolkit, liberação de tool, objetivo, view) e a lista de perfis |
| observador | leituras do projeto (descritor, grafo, execuções, pacote de views); o Studio prefere este ao do operador |
| aprovador | reservado: a fila de aprovações aparece quando houver token (`X-Approver-Token`) |

Os tokens ficam **só em memória** (campos `password`): nunca em `localStorage`, `sessionStorage`, cookie, IndexedDB nem na URL.
Recarregar a página os apaga. Um teste confere isso.

## O que ele faz

- **Explorar** (etapa B): árvore e cartões por granularidade (projeto → equipe → agente → objetivo → perfil, contexto e fonte;
  projeto → equipe → toolkit → fonte → tool → contrato; mais uma perspectiva de políticas), com breadcrumb e inspector. O mesmo
  recurso (um id `lcs:`) alcançado por vários pais aparece sob cada um marcado como "mesmo recurso", sem virar outro recurso.
  Dado ausente aparece como `UNKNOWN`, nunca preenchido.
- **Compor** (etapa C), só o que a API já expõe com o papel certo: editar equipe, editar toolkit, liberação e classificação de tool,
  criar agente, criar objetivo, definir o perfil de um objetivo e rodar o preflight de um agente. Toda escrita passa por **revisão
  com diff** antes de ser aplicada. Depois dela o descritor é relido e o **estado de aceite local** vem da API: o Studio mostra os
  arquivos pendentes e o comando `langchain-seif projeto aceitar ...`; ele não aceita nem contorna o aceite.
  O que não tem superfície (editar agente, editar objetivo, construir release, aceitar) aparece **indisponível com o motivo**, sem
  botão falso. Um teste falha quando a API passar a oferecer uma dessas rotas.
- **Views**: lista os `views/*.view.yaml` do descritor (válida, versão, digest, exige aceite) e embute o designer do Workstation.
  O manifesto exportado pelo designer volta como diff e é gravado por `PUT /api/projeto/views/{id}` (operador). O servidor valida
  com o schema `seif.view.v1` vendorizado e as regras R1 a R7, R12, R14 e R15; as regras que dependem do catálogo do player
  (R8 a R11, R13) ficam com o Workstation. Uma view que declara `exposure.evidence` é arquivo de segurança: depois de gravada fica
  pendente até `projeto aceitar`. O `project.ref` de uma view nova vem de `projeto.ref` do descritor, e o servidor recusa (422,
  `PROJECT_REF`) o `PUT` de uma view cujo `project.ref` não é o do projeto aberto.
- **Exportar** o pacote `seif.view-app.v1` (views, source types exigidos por id, versão e digest, sem credencial e sem caminho
  absoluto): botão "Montar pacote" (`GET /api/projeto/views/pacote`), com download do índice ou gravação numa pasta (File System
  Access API, onde houver), e pelo terminal `langchain-seif projeto views exportar --saida PASTA`. A exportação recusa view inválida,
  view com exposição de evidências ainda pendente de aceite e source type desconhecido.

![Views](docs/screenshots/05-views-designer-diff-do-exportado.png)

## Embed do designer (decisão D3)

O Studio não reimplementa o designer. Abre o Workstation num iframe `?embed=design|preview` e fala com ele por `postMessage`
`seif.view-embed.v1` (`ready`, `load`, `update`, `validation`, `exported`). Regras do lado do Studio:

- vale só a mensagem cuja `origin` é exatamente a origem configurada **e** cuja `source` é a janela do iframe que o Studio criou;
  qualquer outra é ignorada (e contada na tela);
- o Studio envia `load` só depois de `ready` e só para essa origem, nunca `*`;
- o iframe tem `sandbox` e `referrerpolicy="no-referrer"`; o manifesto que volta é dado, validado pelo servidor ao gravar.

O Workstation, por sua vez, precisa (1) listar `http://127.0.0.1:5180` nas origens de embed (lista do daemon, ou `VITE_EMBED_ORIGINS`
em `vite dev`) e (2) permitir o iframe dessa origem (`frame-ancestors`). Esse segundo ponto é configuração local do seif-cli,
desligada por padrão: enquanto não estiver ligada o iframe fica em branco e o Studio avisa "Aguardando o Workstation".
O teste do lado do Studio usa um iframe falso (`src/ui/EmbedFrame.test.tsx`) e `scripts/fake-workstation.html` nos screenshots.

## Cliente da API

`src/api/schema.d.ts` é gerado do OpenAPI do framework (`../docs/openapi.json`) com `openapi-typescript`:

```bash
npm run gen:api     # depois de regenerar docs/openapi.json
```

Um teste confere que o arquivo é o que o gerador produz hoje. As respostas do descritor e do grafo são tipadas à mão em
`src/api/types.ts` a partir dos JSON Schemas de `docs/`, porque o OpenAPI as descreve como objeto livre.

## Gate

```bash
npm run typecheck && npm run lint && npm run test && npm run build
```

## Projeto de exemplo (`scripts/servir_exemplo_studio.py`)

Para desenvolver o Studio sem um projeto seu, da raiz do repositório:

```bash
PYTHONPATH=src python scripts/servir_exemplo_studio.py --porta 8000 --studio-origem http://127.0.0.1:5180
```

O script cria o projeto de exemplo numa pasta temporária (`studio-exemplo-*` em `$TMPDIR`), sobe a API em `127.0.0.1` e **imprime
uma linha de JSON** antes de servir:

```json
{"api": "http://127.0.0.1:8000", "tokens": {"operator": "…", "observer": "…", "consumer": "…"}, "projeto": "/…/studio-exemplo-…/exemplo"}
```

- `api`: a URL para a tela de conexão.
- `tokens`: operador, observador e consumidor, gerados a cada execução. Valem só para ela e não existem fora da memória do
  processo. Cole o do operador (e o do observador) na tela de conexão. O `npm run screenshots` lê esta linha.
- `projeto`: o caminho absoluto da pasta temporária, só para você abrir os arquivos. Some junto com a pasta.

Essa linha contém credenciais (descartáveis) e um caminho da sua máquina: não a copie para issue, log nem commit. Ctrl+C e
SIGTERM encerram o servidor e apagam a pasta; `kill -9` não deixa o script limpar, e então a pasta fica em `$TMPDIR` e pode ser
apagada à mão.

## Screenshots

`docs/screenshots/` vem de `npm run screenshots`: sobe a API com `scripts/servir_exemplo_studio.py` (o projeto de exemplo de
`tests/helpers_release.py`, numa pasta temporária, tokens descartáveis), o build do Studio (`vite preview`) e um Workstation falso, e
tira as fotos com o Chromium (`STUDIO_CHROMIUM`, padrão `/Applications/Chromium.app/Contents/MacOS/Chromium`):

```bash
npm run build && STUDIO_PYTHON=/caminho/do/python-com-langchain-seif npm run screenshots
```
