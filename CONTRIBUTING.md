# Como contribuir

## Ambiente

```bash
uv sync
uv run ruff check .
uv run pytest -q
```

A suíte roda sem rede e sem modelo de linguagem: o `seif`, as CLIs e os servidores MCP têm versões falsas em `tests/fakes/`. Testes marcados `@pytest.mark.seif` usam o binário real numa área descartável, com `HOME` e `SEIF_HOME` isolados, e são pulados se ele não estiver no `PATH`.

## Regras do código

- **Negação por padrão:** nada novo pode liberar tool, classificar efeito, aprovar escrita ou dispensar o aceite local sem o papel de operador. Mudança de segurança vem com teste do caminho recusado.
- **O núcleo não conhece clientes:** nenhum nome de cliente ou vertical em `src/`; integrações usam a porta `integracao` e `extensoes` com namespace `x-<nome>`; adaptadores opcionais ficam em `langchain_seif.adaptadores` e só entram por lista permitida.
- **FastAPI só na camada web** (`api.py`, `api_operador.py`, `main.py`, `security.py`); CLI, MCP e runtime não importam FastAPI.
- **Fixtures sintéticas:** dados reais, credenciais e conteúdo de infraestrutura não entram no repositório.
- **Nunca** `seif ctx ... --help` nem `seif ctx init` na raiz de um repositório em testes ou código.
- `ruff check .` limpo; mensagens, docstrings e documentação em português.

## Contratos gerados

Se mudar a API, o manifesto do release ou o release de exemplo, regenere e inclua no commit:

```bash
uv run python -m scripts.export_openapi
uv run python -m scripts.export_release_schema
uv run python -m scripts.gerar_release_exemplo
```

## Pacote

Antes de construir o pacote, apague `build/` e `dist/`: o setuptools reaproveita `build/lib` e levaria para o wheel arquivos que já saíram do código. O teste `test_wheel_so_leva_arquivos_rastreados_do_pacote` falha nesse caso.

```bash
rm -rf build dist && uv build
```

### Checklist de preparação para publicação (PyPI — pendente SCRUM-136)

1. Confirmar `requires-python = ">=3.12,<3.15"` e metadados PEP 621 em `pyproject.toml`.
2. Construir sdist e wheel limpos: `rm -rf build dist && uv build`.
3. Validar metadados: `uvx twine check dist/*`.
4. Testar instalação limpa em venv novo:
   ```bash
   python3.12 -m venv /tmp/lc-seif-clean
   /tmp/lc-seif-clean/bin/pip install dist/langchain_seif-*.whl
   /tmp/lc-seif-clean/bin/langchain-seif --help
   ```
5. **Não publicar antes do release (SCRUM-136).** No release, publicar via `uv publish` ou Trusted Publishing (OIDC) e atualizar a documentação pública para `pip install langchain-seif==<versão>`.

## Pull requests

Um assunto por PR, com a descrição do comportamento, o teste que o prova e, se tocar em segurança, o caso recusado.
