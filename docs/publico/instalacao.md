# Instalação e primeiros passos

## Requisitos

- Python 3.12, 3.13 ou 3.14 e [`uv`](https://docs.astral.sh/uv/). Python 3.15 ainda não é suportado.
- Para a instalação publicada, use `python -m pip install langchain-seif==0.1.0` após o release no PyPI. Antes do release, instale pelo checkout público com `python -m pip install .`.
- Um modelo compatível com a API da OpenAI (por exemplo, Ollama local) em `LLM_BASE_URL`, `LLM_API_KEY` e `LLM_MODEL`. Os testes não precisam de modelo.
- Opcional: o binário `seif` no `PATH` para o toolkit `seif` e os adaptadores SEIF. O motor de contexto do `seif ctx` exige Node 24 (`SEIF_NODE`).
- Opcional: Langfuse (`uv sync --group observabilidade`).

```bash
uv sync
cp .env.exemple .env
```

## Configuração

| Variável | Uso |
|---|---|
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Modelo dos agentes (qualquer API OpenAI-compatível). Em HTTP loopback (ex.: Ollama local), `LLM_API_KEY` pode ficar vazia. |
| `OPERATOR_TOKEN` | Papel de operador (liberar, classificar, aceitar, importar). Gere com `openssl rand -hex 32` |
| `CONSUMER_TOKEN` | Papel de consumidor (chats e `executar_comando` do MCP); diferente do de operador |
| `OBSERVER_TOKEN` | Papel de observador (só lê o descritor, o grafo e as execuções); diferente dos demais |
| `LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS` | Origens de navegador aceitas pela API, lista JSON (vazia por padrão; ver [segurança](seguranca.md#host-e-origin-da-api-rest)) |
| `LANGCHAIN_SEIF_API_HOSTS_PERMITIDOS` | Nomes de `Host` aceitos com o servidor exposto, lista JSON |
| `TOKEN_REF_ENV_PERMITIDAS` | Variáveis que `token_ref: env:<VAR>` pode citar, além de `SEIF_ENGINE_TOKEN` (lista JSON) |
| `LANGCHAIN_SEIF_PROJETO` | Projeto ativo (ou `--projeto`, ou a busca por `projeto.yaml` acima do diretório atual) |
| `LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS` | Teto opcional do operador para Context Projects externos confirmados no manifesto (lista JSON; ausente ou vazia não autoriza um Context Project sem confirmação no projeto) |
| `LANGCHAIN_SEIF_AMBIENTE` | `producao` bloqueia skill por rótulo no preflight |
| `FONTES_COMANDOS_PERMITIDOS` | Lista permitida de binários e argumentos das fontes CLI e MCP stdio |
| `ADAPTADORES_PERMITIDOS`, `INTEGRACOES_PERMITIDAS` | Adaptadores próprios (`modulo:Classe`) que o operador autoriza |
| `SEIF_BIN`, `SEIF_NODE`, `SEIF_WORKSPACE` | Binário `seif`, Node 24 e workspace dos adaptadores SEIF |
| `LANGCHAIN_SEIF_SEED_SEIF` | Pasta com um seed completo do toolkit `seif` (no lugar do mínimo do pacote) |

### Exemplo com Ollama local (sem chave real)

```bash
export LLM_BASE_URL=http://127.0.0.1:11434/v1
export LLM_MODEL=qwen2.5
# Opcional: LLM_API_KEY pode ser omitida em endpoints HTTP loopback (127.0.0.1 / localhost / ::1).
```

Endpoints remotos continuam exigindo `LLM_API_KEY` configurada (fail-closed).

## Projeto

```bash
uv run langchain-seif projeto novo ../meu-projeto --nome "Meu projeto" [--liberar nada|leitura|classificadas] [--sem-seif]
uv run langchain-seif projeto abrir ../meu-projeto
uv run langchain-seif projeto diff                  # arquivos × banco, somente leitura
uv run langchain-seif projeto reconstruir           # aplica os arquivos ao banco (pendências ficam pendentes)
OPERATOR_TOKEN=... uv run langchain-seif projeto aceitar --motivo "revisado"
OPERATOR_TOKEN=... uv run langchain-seif projeto liberar <id> liberado --motivo "..."
```

### Criar a partir de um modelo

```bash
uv run langchain-seif projeto novo ../meu-projeto --de ./modelo
uv run langchain-seif projeto novo ../meu-projeto --de ./modelo.json --digest-esperado sha256:<hex>
```

A pasta do modelo precisa de um `projeto.yaml` com `formato_versao: 1` e `nome`.
Use `--nome` para escolher outro nome no destino. Um pacote JSON usa
`{"formato":"langchain-seif.modelo.v1","arquivos":{...}}`. No mapa `arquivos`,
cada caminho relativo aponta para o texto UTF-8 completo do arquivo. Informe o
SHA-256 dos bytes desse JSON em `--digest-esperado`, obtido por um canal confiável.

O modelo pode incluir `equipe.seif-equipe.json` gerado por `langchain-seif export`,
documentos em `context/`, fluxos YAML em `fluxos/`, `grafos/tipos.yaml`,
`skills/fontes.yaml`, arquivos `skills/<skill>/SKILL.md`, manifestos e efeitos em
`fontes/<fonte>/` e `liberacoes.yaml`. As fontes declaradas precisam constar na
lista permitida do operador. Efeitos, fluxos e liberações fornecidos entram
pendentes de `projeto aceitar`. O novo projeto começa com todas as tools em
quarentena.

## Catálogo do `seif`

O pacote traz um seed mínimo do toolkit `seif` (formato e um exemplo pequeno). Para o catálogo completo do binário instalado:

```bash
uv run langchain-seif seed gerar [--base <seed com efeitos auditados>] [--sem-mcp]
uv run langchain-seif projeto reconstruir
OPERATOR_TOKEN=... uv run langchain-seif projeto aceitar --motivo "seed gerado"
```

O gerador lê o catálogo de capacidades embutido no binário (sem executá-lo) e consulta `tools/list` de `seif mcp serve` e `seif ctx mcp` numa área descartável, com `HOME` e `SEIF_HOME` temporários. Sem `--base`, tudo nasce `write`, com aprovação humana e em quarentena. Com `--base`, só é reaplicada a classificação auditada no mesmo commit do binário instalado (`auditado_em_commit`, ou o commit citado no revisor); as demais ficam `write` e aparecem em `de_outro_commit`, a menos que o operador use `--aceitar-base-diferente`. Quem já tem um seed completo pode apontá-lo em `LANGCHAIN_SEIF_SEED_SEIF`. A classe de efeito que o próprio `seif` declara (`effect`, `writes`) vai para `efeitos_propostos.yaml` só como proposta: nunca classifica nem libera, e `unknown` vale como o mais restritivo. `uv run python -m scripts.sync_catalog --report` mostra a deriva entre o seed e o binário instalado (ou o checkout do clone), incluindo `divergencias_de_efeito` (verbos em que a classe do CLI discorda da nossa classificação) e a contagem da classe `engine` (`none`, `optional`, `required`), que é só informação; com `--contra-pin`, compara com o catálogo do commit do pin do seed, lido do clone por `git show`; quando o seed muda, reconstrua e repita o aceite local em cada projeto.

## Equipe pela CLI (sem servidor HTTP)

```bash
uv run langchain-seif preflight --equipe 1                      # saída 1 se algum agente está BLOCKED
uv run langchain-seif chat --equipe 1 --consumer atendimento     # uma mensagem por linha; a escrita pede o token de aprovador
uv run langchain-seif export --equipe 1 --saida equipe.seif-equipe.json
OPERATOR_TOKEN=... uv run langchain-seif import equipe.seif-equipe.json --nome copia
uv run langchain-seif contexto testar
uv run langchain-seif skills fixar [--fonte pasta|langfuse]
uv run langchain-seif release construir --equipe 1               # imprime o digest para o pin do cliente
uv run langchain-seif release verificar releases/<hex> --digest sha256:...
```

`contexto testar` executa tanto os arquivos locais `context/tests/*.yaml` quanto os testes declarados no Context Project SEIF (`seif ctx test --project <contexto> --json`). Context Projects configurados no manifesto também são testados sem agentes cadastrados. A saída inclui `fontes_seif`; se nenhum teste for encontrado, `sem_testes` fica `true` e a CLI explica os formatos aceitos. Uma fonte SEIF indisponível ou qualquer teste com falha ou `UNKNOWN` faz o comando sair com código 1. O preflight e a construção de release mantêm seus gates próprios: só falhas de testes obrigatórios bloqueiam essas etapas.

## API HTTP

```bash
uv run langchain-seif servir --projeto ../meu-projeto [--host 127.0.0.1] [--porta 8000]
```

No loopback, as leituras de catálogo e a documentação interativa ficam abertas; consumo e operação exigem os tokens. Fora do loopback, ver o [guia de segurança](seguranca.md).

## Servidor MCP

```bash
uv run langchain-seif mcp serve --projeto ../meu-projeto            # stdio
uv run langchain-seif mcp serve --http --porta 8765                 # Streamable HTTP em /mcp, só loopback, com tokens
```

Exemplo de cliente MCP por stdio:

```json
{"mcpServers": {"langchain-seif": {"command": "uv", "args": ["run", "--directory", "/caminho/langchain-seif",
  "langchain-seif", "mcp", "serve", "--projeto", "/caminho/meu-projeto"]}}}
```

Tools de orientação: `listar_categorias`, `listar_comandos_da_categoria`, `listar_relacoes`, `obter_schema_langchain`, `listar_equipes`, `obter_preflight` e `executar_comando` (delega ao provedor; só tools liberadas, classificadas e sem aprovação humana; no máximo 3 execuções por tool e processo, ajustável com `--limite-por-tool`; `--equipe` restringe às tools de uma equipe). Tools de governança: `projetar_catalogo`, `listar_fontes`, `listar_tools`, `importar_fonte` (só em quarentena), `propor_classificacao` (só proposta), `comparar_contrato`, `preflight` e `exportar_pacote`. Nenhuma libera, classifica, aprova escrita ou altera policy.

## Contexto com o SEIF (opcional)

- `adaptadores: {contexto: seif-ctx}`: o contexto vem de `seif ctx resolve` sobre o projeto SEIF ctx em `context/` — ou sobre o Context Project escolhido para este projeto. Para escolher um existente ao criar um projeto, use `projeto novo ... --contexto-seif-ctx <pasta> --confirmar-contexto`; em projeto existente, use `contexto iniciar-seif-ctx --nome ... --caminho <pasta> --confirmar-caminho`. A confirmação grava a raiz e `adaptadores.contexto: seif-ctx` no `projeto.yaml`, fazendo equipes sem adaptador explícito (e novas equipes) herdarem `seif-ctx` sem alterar outros projetos que compartilhem o mesmo banco. Um override explícito por equipe (incluindo `pasta` ou `desligado`) é preservado. O chat/preflight usam essa escolha sem exigir uma variável de ambiente. Sem `--caminho`, `contexto iniciar-seif-ctx` cria `context/` e também registra essa raiz.
- `LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS`, quando configurada, continua sendo o teto do operador: o Context Project confirmado precisa estar dentro de uma das raízes da lista JSON. A variável não substitui a confirmação por projeto. A equipe pode omitir `ctx_caminho` para usar a raiz confirmada; se definir esse campo, o caminho precisa corresponder à mesma raiz, preservando o isolamento entre projetos/tenants.
- O `consumer_id` e o objetivo da equipe precisam existir no `seif.yaml` / `agents/` do projeto de contexto; se houver divergência, o `preflight` bloqueia (`CONSUMER_SEM_CONTEXTO`) e lista os pares disponíveis.
- Se `ctx_caminho` for definido enquanto o adaptador continuar `pasta`, o `preflight` avisa com `CTX_CAMINHO_IGNORADO` em vez de reportar `READY` em silêncio.
- Use `uv run langchain-seif chat --equipe 1 --explain-context` para ver em `stderr` quais fontes foram entregues em cada invocação (adaptador, status, `consumer`, `objetivo`, rótulo do projeto, digests e motivos), sem expor conteúdo de outros tenants nem caminhos absolutos do host.
- O preflight roda `seif ctx test`; o release congela o texto resolvido (sem `ctx_caminho` absoluto no manifesto).
- `importar invariantes <registro.seif>` (operador) cria as invariantes de um registro `SEIF-PIR-v1` sem tocar `.seif/`; `importar projeto <pasta>` faz o inventário de um projeto existente e propõe persona, regras e fontes, sem aplicar nada.
- `detectar_workspace` usa a sonda de arquivos; com `LANGCHAIN_SEIF_WORKSPACE_KIND_CLI=1`, pergunta antes a `seif workspace kind --json`.
