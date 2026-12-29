# Contrato do release

Implementado em `langchain_seif.release_build` e `langchain_seif.runtime`. Formato `versao_formato = 1`. O JSON Schema do manifesto está em [ReleaseManifest.schema.json](../ReleaseManifest.schema.json), e um release sintético de referência está em `tests/fixtures/release-exemplo/`.

## 1. O que é

Um release é um diretório imutável, endereçado pelo conteúdo, que um cliente carrega sem o estúdio (CLI, API, projeto) e sem o banco do projeto.

```
releases/<hex do digest>/
  release.json          ReleaseManifest (o índice, com o digest)
  artefatos/
    equipe.json         equipe, agentes, objetivos, tools, relações, invariantes, perfis, ligações
    fluxos/<id>.yaml    fluxos usados pelos perfis da equipe (com herança e subfluxos)
    skills/<nome>/...   arquivos das skills (pasta ou Langfuse), sempre fixas
    context/...         _comum e as pastas <consumer>/<objetivo> da equipe (adaptador pasta)
    grafos/tipos.yaml   tipos de aresta
```

## 2. Construção

`langchain-seif release construir --equipe <id> [--destino <pasta>]` (ou `construir_release(sessao, raiz, equipe_id)`). O construtor:

1. roda o **preflight** de cada agente da equipe e recusa se houver `BLOCKED`;
2. inclui só tools **liberadas** e classificadas, as dos objetivos e as ligadas às capacidades dos fluxos;
3. fixa as skills (`fixo`, com versão e `sha256`). Do Langfuse, o rótulo vira a versão para a qual aponta no momento da construção, e o conteúdo é embutido;
4. só aceita fluxos com aceite local do conteúdo atual;
5. recusa segredos no conteúdo, caminhos absolutos, symlinks e adaptadores próprios;
6. grava de forma atômica em `releases/<hex>/`. Construir de novo o mesmo conteúdo é idempotente.

Nada do conteúdo depende de onde o projeto está nem do banco: não há ids, datas nem caminhos locais. **O mesmo conteúdo, construído em diretórios diferentes, gera o mesmo digest.**

## 3. Integridade

`digest` = sha256 do `release.json` canônico sem o próprio campo `digest` (`calcular_digest_release`). `artefatos[]` lista cada arquivo com `caminho`, `sha256` e `tamanho`; o digest, portanto, cobre o conteúdo inteiro.

`verificar_release(pasta)` recusa (`ReleaseAdulterado`): digest que não confere, arquivo com `sha256` ou tamanho diferente (um byte basta), arquivo a mais ou a menos e symlink.

## 4. Carga (`langchain_seif.runtime.carregar`)

```python
from langchain_seif.runtime import carregar

# O digest vem da configuração do cliente (fora do release): é o que "release construir" imprime.
release = carregar("releases/<hex>", digest_esperado="sha256:<64 hex>")
agente = release.grafo(model_factory=minha_fabrica, funcoes={"minha_tool": minha_funcao})
config = release.config_de_execucao(thread_id="conversa-1")
agente.invoke({"messages": [...], "inputs": {"input": "..."}}, config)
```

O bloco `runtime.seif_cli` registra o commit observado no binário; `runtime.seif_engine` registra a versão declarada pelo pin somente quando o commit do binário coincide exatamente com ele e não há árvore modificada. Caso contrário, é `desconhecido`. Ambos são informativos e não são exigidos na carga.

**Âncora de confiança.** O digest e os `sha256` moram dentro do release: sozinhos, detectam corrupção e edição ingênua, mas não um release forjado de forma consistente (quem altera o conteúdo recalcula tudo). Sem assinatura, a âncora é o **digest esperado guardado pelo cliente fora do release**. `carregar` recusa (`ReleaseSemAncora`) quando não recebe `digest_esperado`, a menos que o cliente aceite o risco com `confiar_no_digest_proprio=True`, e recusa (`ReleaseAdulterado`) quando o digest calculado difere do esperado. `release construir` imprime o digest para o operador guardar; `release verificar <pasta> --digest sha256:…` confere o release contra ele (sem `--digest`, só a integridade interna, com aviso).

Além da integridade, `carregar` aplica as regras de produção **sem depender de `LANGCHAIN_SEIF_AMBIENTE`** (`ReleaseRecusadoNaCarga`):
- tool que não esteja liberada e classificada, ou fora de `tools[]`;
- skill que não seja `fixo`, ou skill embutida cujo digest difira do pin;
- invariante violada pelas tools de algum objetivo;
- adaptador de contexto indisponível.

E confere o bloco `runtime` (`RuntimeIncompativel`): `langchain-seif`, `langchain` e `langgraph` precisam ter a mesma versão maior (em `0.x`, também a menor); diferença menor vira aviso em `release.avisos`. `conferir_versoes=False` desliga a conferência (só para inspeção).

O agente usa o mesmo contrato de execução do estúdio, porque a equipe é montada num banco **efêmero em memória**: aprovação humana antes de qualquer despacho de `write`, `max_chamadas` por tool, retry só em `read`, `call_id` com registro de intenção e `durability="sync"` com `write` registrado. O checkpointer padrão é em memória; o cliente pode passar o dele (`checkpointer=`).

As tools Python são do cliente (`funcoes=`): o release diz quais existem e o contrato de cada uma, não o código. As tools CLI e MCP usam os provedores do pacote e a configuração (não secreta) das fontes no `equipe.json`; credenciais vêm do ambiente do cliente.

## 5. Estabilidade para quem integra

| Campo | Em `versao_formato = 1` | Observação |
|---|---|---|
| `versao_formato`, `projeto`, `equipe` | Estável | |
| `fontes[]`, `toolkits[]`, `grafos[]`, `fluxos[]` (`id`, `pin`) | Estável | O pin é `sha256` do conteúdo canônico |
| `skills[]` (`id`, `pin`, `fonte`, `selecao`) | Estável | `selecao.modo` é sempre `fixo` |
| `policy_digest` | Estável | sha256 das policies efetivas por agente e objetivo |
| `tools[]` (`nome`, `max_chamadas`, `timeout_ms`, `aprovacao`) | Estável | |
| `artefatos[]` (`caminho`, `sha256`, `tamanho`) | Estável | Caminhos relativos a `artefatos/` |
| `artefatos/equipe.json` (`versao: 1`) | Estável na estrutura | Campos novos podem ser acrescentados |
| `runtime` | **Varia** | Versões do ambiente de construção |
| `digest` | **Varia** com `runtime` | Não use o digest sozinho como chave |
| `adaptadores`, `observabilidade` | **Varia** | Configuração da equipe |
| `extensoes` | **Varia** | Do adaptador que as escreve (`x-<nome>`) |

**Chave de divisão treino/validação/teste:** `projeto` mais os pins (`skills`, `fluxos`, `tools`, `policy_digest`), nunca o `digest` sozinho, porque ele muda quando muda o ambiente de construção.

## 6. Referência de conformidade

`tests/fixtures/release-exemplo/` é um release sintético com `runtime` fixo, regenerado por `uv run python -m scripts.gerar_release_exemplo`. O teste `test_release_sintetico_de_referencia_confere_e_e_reproduzivel` falha se o formato mudar sem a regeneração. `tests/cliente_exemplo/cliente.py` é um cliente que só importa `carregar` e recebe o digest esperado como argumento, o pin da configuração dele.

### Digest do release e identidade do protocolo SEIF

Cada resultado SHA-256 usa o prefixo `sha256:` e 64 dígitos hexadecimais minúsculos. O perfil JCS do release (RFC 8785) ordena chaves por unidades UTF-16 e emite UTF-8, com inteiros entre −(2⁵³−1) e 2⁵³−1. Chaves duplicadas, substitutos Unicode isolados e números de ponto flutuante são inválidos.

| Campo | Entrada do SHA-256 |
|---|---|
| `digest` | JCS de todos os campos presentes em `release.json`, excluindo apenas o próprio `digest` |
| `policy_digest` | JCS do mapa agente → objetivo → digest da policy efetiva (SHA-256 de JCS da policy normalizada) |
| `fontes[].pin`, `toolkits[].pin` no release construído | JCS do registro exportado da fonte ou da definição do toolkit |
| `grafos[].pin`, `fluxos[].pin` | JCS da estrutura lida do YAML |
| `skills[].pin`, `skills[].selecao.sha256`, digest de pasta | JCS da lista de objetos `{caminho, sha256, tamanho}`, em ordem dos bytes UTF-8 do caminho relativo com barras. O hash de cada arquivo usa os bytes originais e o tamanho é em bytes. Symlinks são recusados |
| `artefatos[].sha256` | Bytes originais do arquivo, incluindo espaços e quebras de linha |
| `contrato_digest` | JCS de `{nome, descricao, inputSchema}` |
| `liberacoes.yaml.digest` | JCS da lista de registros de liberação |
| `x-seif.identidade` | Identidade do protocolo calculada à parte pelo adaptador SEIF (perfil `agent-skills-dir/1`) |

Após atualizar um projeto existente, execute `langchain-seif projeto reconstruir` e `langchain-seif projeto aceitar --motivo "migração JCS revisada"` para renovar as liberações e os aceites. Atualize as âncoras externas dos releases reconstruídos.

Confira os dois vetores com `node scripts/conferir_digest_release.mjs tests/fixtures/{lcs-digest,release-exemplo}/release.json`.

## 7. Extensões e a porta `integracao`

Um adaptador de integração implementa `langchain_seif.integracao.Integracao` (`nome`, `namespace = "x-<nome>"`, `schema_extensao`, `validar(release)`, `exportar(release, destino)`), mora **fora** deste repositório e só é carregado se estiver em `INTEGRACOES_PERMITIDAS` (`"modulo:Classe"`), a lista permitida do operador.

O que é do adaptador fica em `extensoes`, sempre sob o namespace dele:

```yaml
# extensoes.yaml, na raiz do projeto (opcional)
release:
  x-exemplo: {rotulo: referencia, peso: 2}
tool:
  registrar_nota:
    x-exemplo: {rotulo: escrita}
```

- Toda chave de namespace precisa casar com `x-<nome>`; o manifesto recusa o resto.
- As extensões entram no **digest do release** e ficam fora do `contrato_digest` das tools.
- O preflight avisa (`EXTENSAO_SEM_ADAPTADOR`) quando um namespace não tem adaptador registrado e bloqueia (`EXTENSAO_INVALIDA`) quando o adaptador registrado recusa o valor pelo `schema_extensao`. O construtor de release recusa nos mesmos casos de bloqueio.
- No cliente, `release.extensoes("x-<nome>")` devolve o que o release guarda para o namespace, e `release.validar_integracoes()` roda o schema e o `validar` de cada adaptador registrado.

O release de referência (`tests/fixtures/release-exemplo/`) traz uma extensão `x-exemplo`, e `tests/integracao_falsa.py` é um adaptador de teste (fora do pacote).
