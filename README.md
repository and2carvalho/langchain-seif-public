# langchain-seif

Framework para catalogar ferramentas (CLIs, servidores MCP, funções Python), **governá-las** (quarentena, classificação de efeito, invariantes, preflight, aceite local) e **compor equipes de agentes** em LangChain e LangGraph, com observabilidade opcional no Langfuse. Cada cliente tem o seu **projeto**; o resultado entregue é um **release** imutável que a aplicação do cliente carrega como biblioteca.

O SEIF é opcional: quando o binário `seif` está presente, o framework usa o catálogo, o contexto, a auditoria e o transporte dele por adaptadores; sem ele, tudo funciona com os adaptadores locais (`pasta`, `arquivo`, `memoria`).

## Documentação

Documentação canônica pública do produto: https://seifprotocol.com/docs. Esta página mantém os detalhes específicos do SDK e os contratos locais.

Em português, em [docs/publico/](docs/publico/README.md):

- [Visão geral](docs/publico/visao-geral.md) e [conceitos](docs/publico/conceitos.md) (projeto, fonte, toolkit, equipe, agente, policy, release)
- [Instalação e primeiros passos](docs/publico/instalacao.md)
- [Guia de segurança](docs/publico/seguranca.md) (quarentena, aceite local, tokens, servidor exposto)
- [LangChain, LangGraph e Langfuse](docs/publico/integracao-langchain.md)
- [Perfis de papel, fluxos e skills](docs/publico/papeis-fluxos-e-skills.md)
- [Contrato do release](docs/publico/contrato-do-release.md), [adaptadores e integração](docs/publico/adaptadores-e-integracao.md) e [adaptador `seif-files`](docs/publico/adaptador-seif-files.md)
- [Coleção versionada de defaults SEIF](docs/publico/defaults-genericos.md)
- Contratos gerados: [openapi.json](docs/openapi.json), [ReleaseManifest.schema.json](docs/ReleaseManifest.schema.json), [relatório de paridade](docs/relatorio-paridade.md)

Segurança: [SECURITY.md](SECURITY.md). Contribuição: [CONTRIBUTING.md](CONTRIBUTING.md).

## Studio

`studio/` tem o **LangChain SEIF Studio**, uma interface web local (Vite, React, TypeScript) para inspecionar e compor um projeto pela API
do framework, embutir o designer de views do Workstation e exportar o pacote `seif.view-app.v1`. É opcional e separado: o pacote Python
não depende dele. Veja [studio/README.md](studio/README.md). Os source types que o framework publica para os players estão em
[docs/view/source-types/](docs/view/source-types/); as views do projeto (`views/*.view.yaml`) e o `projeto views exportar` estão no
[descritor de projeto](docs/publico/descritor-de-projeto.md#views).

## Início rápido

Requisitos: Python 3.12, 3.13 ou 3.14 e [`uv`](https://docs.astral.sh/uv/). Python 3.15 ainda não é suportado. O binário `seif` é opcional.

```bash
git clone https://github.com/and2carvalho/langchain-seif-public.git
cd langchain-seif
uv sync
cp .env.exemple .env            # ajuste LLM_*, OPERATOR_TOKEN e CONSUMER_TOKEN

uv run langchain-seif projeto novo ../meu-projeto --nome "Meu projeto"
uv run langchain-seif projeto abrir ../meu-projeto
uv run langchain-seif projeto descrever --projeto ../meu-projeto
# Depois de criar a primeira equipe e agentes (API ou import):
# uv run langchain-seif preflight --equipe 1 --projeto ../meu-projeto
```

A CLI funciona sem servidor HTTP: `preflight`, `chat`, `export`, `import`, `release construir|verificar`, `contexto testar` e `mcp serve`. A API HTTP (`langchain-seif servir`) e o servidor MCP (`langchain-seif mcp serve`, stdio por padrão) são opcionais. Detalhes em [instalação](docs/publico/instalacao.md).

Na aplicação do cliente:

```python
from langchain_seif.runtime import carregar

release = carregar("releases/<hex>", digest_esperado="sha256:<64 hex>")  # o pin vem da configuração do cliente
agente = release.grafo(model_factory=minha_fabrica, funcoes={"minha_tool": minha_funcao})
agente.invoke({"messages": [...]}, release.config_de_execucao(thread_id="conversa-1"))
```

## Princípios

- Tool desconhecida nasce em **quarentena** (negação por padrão); liberar e classificar exige o token de operador.
- Escrita só com **aprovação humana**; o texto de uma tool, de uma skill ou de um contexto nunca concede permissão.
- Arquivos de segurança editados por fora ficam **pendentes de aceite local** até o operador aceitar.
- O núcleo não conhece nenhum cliente: integrações entram pela porta `integracao` e por `extensoes` com namespace próprio.
- Observabilidade só com Langfuse, opcional; sem serviços pagos da LangSmith.

## Testes

```bash
uv run ruff check .
uv run pytest -q                                  # sem rede e sem LLM; os testes @seif rodam se o binário existir
uv run pytest -q --cov=langchain_seif --cov-report=term
uv run python -m scripts.check_parity             # relatório de paridade do catálogo MCP
uv run python -m scripts.demo_grafo               # demo do grafo com modelo falso
```

## Estrutura

```
src/langchain_seif/   núcleo, CLI, API, servidor MCP e o seed mínimo do toolkit seif
src/langchain_seif/adaptadores/   adaptadores opcionais (seif-files, seif-ctx, x-seif, importadores)
scripts/              paridade, sincronização, OpenAPI, schema e release de exemplo
tests/                testes, fakes (seif, CLI, MCP) e fixtures sintéticas
docs/publico/         documentação pública
```

## Licença

MIT (ver `LICENSE`).

Ao migrar projetos para o digest JCS, execute `langchain-seif projeto reconstruir` e `langchain-seif projeto aceitar --motivo "migração JCS revisada"` e renove a âncora dos releases reconstruídos. Consulte o [contrato do release](docs/publico/contrato-do-release.md).
