# Proposta de banco de dados — SEIF Grafo (v2)

Status: proposta revisada. Substitui a v1, na qual `Categoria` pertencia a `Perfil` e `prompt`/`contexto` eram tabelas com texto.

Diagramas: [02-diagrama.md](02-diagrama.md). Integração com SEIF ctx, relay e store: [03-integracao-seif-ctx.md](03-integracao-seif-ctx.md).

## 1. O que mudou desde a v1

| Decisão | v1 | v2 | Motivo |
|---|---|---|---|
| Nome da composição | `Perfil` | **`Equipe`** | `Perfil` colide com o *Context Profile* do SEIF ctx. |
| Texto de prompt e contexto | tabelas `prompt` e `contexto` | **arquivos num projeto SEIF ctx**; o banco guarda referência e digest | O SEIF ctx já compila, versiona e testa esse texto. |
| Orçamento de prompt | dentro de `policy` | **Context Profile** (`context.yaml`), referenciado por nome | O orçamento pertence ao consumer e ao profile. |
| Ligação agente → tools | `agente_comando` | **`objetivo_comando`** | No SEIF, as regras de tool (`toolRules`) pertencem ao profile de um consumer + objective. |
| Dono do grupo personalizado | em aberto | **`Equipe`** | Ver 3.3. |
| Override de instruções por consumer | em aberto | **no Markdown do objetivo**, não no banco | É o mecanismo nativo do SEIF (ver 3.4). |
| Migrations | em aberto | **`create_all`** até o modelo estabilizar | Decisão do projeto. |
| Execução das tools | só MCP | **provedor `cli` (padrão), `mcp` ou `python`** por comando | O dono quer poder não depender de MCP e misturar CLI e MCP numa cadeia. |
| Garantia de que o chat funciona | não previsto | **capacidades** e **preflight** na criação do chat | Ver [04](04-capacidades-preflight-e-room.md). |
| Local do projeto SEIF ctx | em aberto | **`context/`** na raiz do repositório | Decisão do dono. |
| MCP de terceiros | não previsto | **`servidor_mcp`** e `comando.liberacao`: tools importadas entram em **quarentena**, com efeito presumido `write`, até serem classificadas e liberadas | Código de terceiros não é confiável; negar por padrão. |
| Invariantes de governança | não previsto | **`invariante`** com regras tipadas, checadas no preflight sobre as tools do agente | Torna a governança executável. |
| Observabilidade | não previsto | **`agente_classe.observabilidade`** (Langfuse, por agente; sem serviços pagos da LangSmith) | Traces marcados com equipe, consumer, objetivo e digest da policy. |
| Dependência do SEIF | obrigatória | **adaptadores substituíveis** (`equipe.adaptadores`), com o SEIF como padrão | O dono quer que contexto, auditoria e transporte sejam rotinas padrão que se desligam ou se trocam. |
| Vocabulário por vertical | não previsto | **`equipe.vocabulario`** (mapa de rótulos) | Um único modelo interno, com tradução de domínio na interface. |

## 2. Princípios

1. **Catálogo global, composição por equipe.** Um comando é definido uma vez. A equipe escolhe quais usa.
2. **Arquivos são a fonte da verdade do texto.** O banco indexa e referencia. Deve ser possível reconstruir as referências a partir dos arquivos.
3. **O banco não duplica o que o SEIF ctx faz.** Seleção de contexto, orçamento, validade e trace ficam no SEIF.
4. **A classe de agente é definição.** A instância (thread, mensagens, estado) fica no checkpointer do LangGraph.
5. **JSON em coluna quando não há consulta por campo:** `subfuncionalidades`, `policy`.
6. **Regras entre tabelas na camada de serviço**, não em `CHECK` multi-tabela.
7. **Nomes em português, singular**, como no código atual.

## 3. Camadas

| Camada | Tabelas | Fase |
|---|---|---|
| Catálogo | `categoria`, `sub_grupo`, `fonte` (`servidor_mcp` na S1.1, generalizada na S5.1), `comando`, `relacao` | 1a / S5.1 |
| Equipe | `equipe`, `equipe_comando`, `grupo_personalizado`, `grupo_comando` | 1a |
| Agente | `agente_classe`, `objetivo`, `objetivo_comando` | 1b |
| Referências | `artefato_ref`, `build_ref` | 1b |
| Governança | `invariante`, `equipe_invariante` | 1b |
| Capacidades | `capacidade`, `agente_capacidade` | 1b (ver [04](04-capacidades-preflight-e-room.md)) |

### 3.1 Por que `objetivo` entra no modelo

No SEIF ctx, um **consumer** (nosso agente) tem vários **objectives** (tarefas), e cada par consumer + objective seleciona um **Context Profile**. As regras de tool (`toolRules`) ficam nesse profile. Portanto, "este agente usa estas tools" não é uma propriedade do agente. É uma propriedade do par agente + objetivo. Isso permite que um mesmo agente tenha uma rotina que usa `seif sign` e outra que só lê.

### 3.2 Como o texto é referenciado

Um projeto SEIF ctx é uma pasta com `seif.yaml`, `agents/<id>/AGENT.md`, `agents/<id>/context.yaml`, `agents/<id>/objectives/*.md`, `knowledge/**/*.md` e `tools/*.tool.yaml`. O banco guarda, para cada arquivo relevante, o caminho e o `sha256` (tabela `artefato_ref`). Se o digest do arquivo muda, a referência está desatualizada, e o serviço pode detectar isso.

### 3.3 Dono do grupo personalizado

O SEIF não tem o conceito de "grupo de tools". As regras são por profile, tool a tool. O grupo é, portanto, uma conveniência de autoria nossa, que **se expande em regras de tool** na hora de compilar.

| Opção | Consequência |
|---|---|
| Consumer (agente) | O grupo não pode ser reaproveitado por outro agente da mesma equipe. |
| Catálogo global | Um grupo criado para uma equipe aparece para todas. |
| **Equipe** (escolhido) | Compartilhado entre os agentes da equipe, isolado de outras equipes. |

O objetivo referencia um grupo como atalho para várias regras (ver `objetivo_comando`, regra de serviço 6 em 5).

### 3.4 Instruções diferentes por consumer

O contrato de tool do SEIF tem uma descrição única por tool. O que o SEIF permite variar por consumer e objetivo é: (a) a regra de inclusão da tool no profile e (b) o texto de instruções do **objetivo**, que a Build carrega e os testes cobrem. Por isso, "usar a tool como rotina X neste agente" vai no Markdown do objetivo, e não numa coluna do banco. A alternativa, sobrescrever `description` ao montar a tool no LangChain, funciona para tools locais, mas não entra na Build nem no trace, e a mudança não é reproduzível.

## 4. Schemas

Convenções: `PK` chave primária, `FK` chave estrangeira, `NN` não nulo, `UQ` único.

### 4.1 Catálogo

**`categoria`**

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `nome` | str(300) | NN | Label do HTML. |
| `super_grupo` | str(10) | NN | `cli` ou `mcp`. |
| `cor` | str(7) | | Hex. |

UQ composto: `(super_grupo, nome)`. `CHECK (super_grupo IN ('cli','mcp'))`.

**`sub_grupo`**: `id` (PK), `nome` str(300) NN, `categoria_id` FK NN. UQ `(categoria_id, nome)`.

**`fonte`** (S1.1 como `servidor_mcp`; renomeada e generalizada na S5.1)

Uma fonte de ferramentas (`mcp-stdio`, `mcp-http`, `cli` ou `python`). As fontes próprias do `seif` (`seif`, `seif-context`, `seif-cli`) têm `confianca='proprio'`; todas as demais são `terceiro` e nascem em `quarentena`.

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `nome` | str(100) | NN, UQ | Por exemplo `seif`, `seif-context`, `seif-cli`. |
| `tipo` | str(15) | NN | `mcp-stdio`, `mcp-http`, `cli` ou `python`. `CHECK`. |
| `transporte` | str(10) | NN | `stdio` ou `http`. `CHECK`. |
| `binario` | str(300) | nulo | Executável para `mcp-stdio`/`cli` (sem shell), validado contra `FONTES_COMANDOS_PERMITIDOS`. |
| `comando` | str(300) | nulo | Espelho legado de `binario` para compatibilidade. |
| `args` | JSON | NN, default `[]` | Argumentos fixos do executável. |
| `url` | str(300) | nulo | Para `mcp-http`. |
| `config` | JSON | NN, default `{}` | Configurações extras por fonte (ex.: `flags_proibidas`). |
| `env_refs` | JSON | NN, default `[]` | **Nomes** das variáveis de ambiente repassadas à fonte (sem segredos do sistema/`Settings` para terceiros; alterado só via `PATCH`). Nunca valores. |
| `confianca` | str(10) | NN | `proprio` ou `terceiro`. `CHECK`. |
| `estado` | str(15) | NN, default `quarentena` | `quarentena`, `liberado` ou `bloqueado`. `CHECK`. Fontes `proprio` do seed entram `liberado`. |

**`comando`**

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `nome` | str(300) | NN | `label` do HTML, por exemplo `seif init [path]`. |
| `nome_tool` | str(64) | UQ, nulo | Nome para o modelo (snake_case). Nas tools MCP, é o nome exposto pelo servidor (por exemplo `relay_claim`). |
| `executor` | str(10) | NN, default `cli` | Como a tool executa: `cli`, `mcp` ou `python`. CLI é o padrão (ver [04](04-capacidades-preflight-e-room.md), seção 4). |
| `cli_verbo` | str(100) | nulo | Verbo da CLI, por exemplo `relay claim`. Nulo com `executor = mcp` significa **só MCP** (`mcp_only`): deve gerar issue no `seif-cli`. |
| `fonte_id` | int | FK `fonte.id`, nulo | Fonte de origem da tool (`mcp-stdio`/`mcp-http`/`cli`). Substitui `servidor_mcp_id` na S5.1. |
| `descricao` | str(300) | NN, default `""` | |
| `flags` | str | NN, default `""` | |
| `subfuncionalidades` | JSON | NN, default `[]` | Lista de `{"name": str, "desc": str}`. |
| `efeito` | str(5) | NN, default `read` | `read` ou `write`. Alinhado ao contrato de tool do SEIF. |
| `max_chamadas` | int | NN, default 3 | 1 a 20. |
| `timeout_ms` | int | NN, default 5000 | 100 a 30000. |
| `liberacao` | str(12) | NN, default `quarentena` | `quarentena`, `liberado` ou `bloqueado`. Só `liberado` chega a um agente. O padrão do banco nega: o seed das tools do próprio `seif` define `liberado` de forma explícita; tools de terceiros ficam em `quarentena`. |
| `efeito_classificado` | bool | NN, default false | Falso quando o efeito é só uma presunção. O seed das tools do `seif` define `true` depois da revisão manual de `seed/efeitos.yaml`. Uma tool só pode ser liberada com o efeito classificado. |
| `aprovacao` | str(8) | NN, default `humana` | `humana` ou `nenhuma`. Só vale para `efeito='write'`. `humana` = a escrita só produz **rascunho** ou exige aprovação de uma pessoa antes de ter efeito. `nenhuma` = a escrita tem efeito imediato, e só pode ser definida de forma explícita, com motivo, por uma pessoa. Reflete o par `effect`/`approval` do contrato de tool do SEIF. |
| `saida_nao_confiavel` | bool | NN, default false | Verdadeiro quando a saída traz conteúdo de terceiros (web, matérias, posts). O motor entrega essa saída ao modelo **como dado delimitado**, nunca como instrução (S4, básico). |
| `contrato_digest` | str(80) | nulo | `sha256` de nome + descrição + `inputSchema` no momento da classificação (S4). Mudou, volta a `quarentena`. |
| `pago` | bool | NN | `paid` no HTML. |
| `esqueleto` | bool | NN | `skeleton` no HTML. |
| `engine` | bool | NN | |
| `local` | bool | NN | |
| `categoria_id` | int | FK, NN | |
| `sub_grupo_id` | int | FK, nulo | Deve pertencer à mesma categoria (regra de serviço). |

UQ composto: `(categoria_id, nome)`. `efeito = write` implica aprovação humana (regra de serviço).

`CHECK`s: `efeito IN ('read','write')`, `executor IN ('cli','mcp','python')`, `liberacao IN ('quarentena','liberado','bloqueado')`, `max_chamadas BETWEEN 1 AND 20`, `timeout_ms BETWEEN 100 AND 30000`. O limite de 300 caracteres de `descricao` **não** é imposto pelo SQLite: a validação fica no Pydantic (S3).

**Efeito de escrita e aprovação.** `efeito` (`read`/`write`) diz **se** altera estado; `aprovacao` diz **se há uma pessoa antes do efeito**. A distinção importa: uma tool que só cria um rascunho para revisão humana é `write` com `aprovacao='humana'`, e passa por uma invariante "escrita exige aprovação", mas não por "somente leitura". Uma tool que publica na hora é `write` com `aprovacao='nenhuma'`, e precisa de aceite explícito.

**Anotações do servidor são só proposta.** Servidores MCP podem declarar `readOnlyHint` e outras anotações. Elas são auto-declaradas e não são confiáveis: o importador as guarda no instantâneo e as usa como **sugestão** de efeito (por exemplo `readOnlyHint=true` sugere `read`), sempre sujeita à classificação humana. As 54 tools do `seif mcp serve` não trazem anotações (verificado).

**Efeito presumido.** Enquanto `efeito_classificado=false`, o efeito gravado é só uma presunção e deve ser o mais restritivo (`write`), tanto para tools importadas quanto para comandos CLI ainda não revisados.

**Regra de importação (negar por padrão).** Uma tool importada de um servidor de terceiros nasce com `liberacao='quarentena'`, `efeito='write'` (a presunção mais restritiva) e `efeito_classificado=false`. Só passa a `liberado` depois que uma pessoa classifica o efeito.

**`relacao`**

| Coluna | Tipo | Restrições |
|---|---|---|
| `id` | int | PK |
| `origem_id` | int | FK `comando.id`, NN |
| `destino_id` | int | FK `comando.id`, NN |
| `tipo` | str(20) | NN, `CHECK` em: `fluxo`, `contem`, `depende`, `complementa`, `substitui` |
| `label` | str(100) | |

UQ `(origem_id, destino_id, tipo)`. `CHECK (origem_id <> destino_id)`. No SQLAlchemy, os dois `relationship` para `comando` exigem `foreign_keys=[...]`.

| Tipo | Significado (de `origem` para `destino`) | Vira aresta no LangGraph? |
|---|---|---|
| `fluxo` | `origem` é seguido por `destino`. | Sim. |
| `depende` | `origem` exige que `destino` tenha rodado antes. | Sim (pré-condição). |
| `contem` | `origem` é pai de `destino`. | Não. Derivado da hierarquia. |
| `complementa` | `origem` é usado junto com `destino`, sem ordem fixa. | Não. Dica de composição. |
| `substitui` | `origem` substitui `destino`, que passa a ser legado. | Não. A composição não oferece os dois no mesmo objetivo. |

`fluxo` e `depende` não podem formar ciclo, a não ser que o laço seja declarado.

### 4.2 Equipe

**`equipe`**: `id` (PK), `nome` str(300) NN UQ, `descricao` str, `ctx_caminho` str (caminho do projeto SEIF ctx, relativo ao repositório; padrão `context`; nulo se a equipe não usa SEIF ctx), `adaptadores` JSON (S5; ver 5; escolhe o adaptador de contexto, auditoria e transporte; padrão `{}` = padrões SEIF), `vocabulario` JSON (S1.1; mapa de rótulos por equipe, por exemplo `{"workspace": "Caso", "session": "Atendimento"}`; só altera como a interface chama as coisas, nunca o modelo interno; padrão `{}`).

**Referências de engine por equipe (S3).** A credencial e o workspace do engine (`api.seifprotocol.com`) são **por projeto**, resolvidos em tempo de execução, e nunca guardados no banco como valor: `engine_url` (str, padrão `https://api.seifprotocol.com`), `workspace_id` (str, nulo) e `token_ref` (str, nulo). `token_ref` é uma **referência**: `env:NOME_DA_VARIAVEL` ou `file:/caminho/do/arquivo`. Ordem de resolução: `token_ref` da equipe; depois `SEIF_ENGINE_TOKEN` do ambiente; depois `~/.seif/session_token` (criado por `seif login`, que o próprio `seif` encontra). Trocar de projeto ou de workspace é mudar essas referências, sem alterar código.

**`equipe_comando`** (N:N): `equipe_id` e `comando_id`, ambos PK e FK, `ON DELETE CASCADE`.

**`grupo_personalizado`**: `id` (PK), `nome` str(300) NN, `cor` str(7), `equipe_id` FK NN. UQ `(equipe_id, nome)`.

**`grupo_comando`** (N:N): `grupo_id` e `comando_id`, ambos PK e FK, `ON DELETE CASCADE`.

### 4.3 Agente (Fase 1b)

**`agente_classe`** (corresponde a um *consumer* do SEIF ctx)

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `equipe_id` | int | FK, NN | |
| `nome` | str(100) | NN | |
| `papel` | str | | |
| `modelo` | str(100) | NN | Identificador do modelo. |
| `consumer_id` | str(100) | nulo | Id do consumer no `AGENT.md`. |
| `policy` | JSON | NN, default `{}` | Limites de execução (ver 5). |
| `observabilidade` | JSON | NN, default `{}` | Configuração de rastreamento por agente (ver 5). Chaves só por referência a variáveis de ambiente. |
| `build_ref_id` | int | FK, nulo | Build ativa. |

UQ `(equipe_id, nome)`.

**`objetivo`** (corresponde a um *objective* do SEIF ctx)

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `agente_id` | int | FK, NN | |
| `nome` | str(100) | NN | Id do objetivo no `AGENT.md`. |
| `perfil_contexto` | str(100) | nulo | Nome do Context Profile em `context.yaml`. |
| `policy` | JSON | nulo | Sobrepõe a do agente, **só estreitando**. |
| `modo` | str(10) | NN, default `agentico` | `agentico` (o modelo escolhe as tools) ou `rotina` (cadeia determinística montada pelas relações `fluxo`). |
| `instrucoes_ref_id` | int | FK `artefato_ref.id`, nulo | Arquivo `objectives/<nome>.md`. |

UQ `(agente_id, nome)`.

**`objetivo_comando`** (regra de tool; corresponde a `toolRules`)

| Coluna | Tipo | Restrições |
|---|---|---|
| `objetivo_id` | int | PK, FK, `ON DELETE CASCADE` |
| `comando_id` | int | PK, FK, `ON DELETE CASCADE` |
| `participacao` | str(7) | NN, `include` ou `exclude` |
| `obrigatorio` | bool | NN, default false |

Uma tool excluída não pode ser obrigatória (`CHECK (NOT (participacao = 'exclude' AND obrigatorio))`).

### 4.4 Referências

**`artefato_ref`**

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `tipo` | str(20) | NN | `objetivo`, `conhecimento`, `tool_contract`, `agente`, `contexto_yaml`. |
| `caminho` | str | NN, UQ | Relativo ao repositório. |
| `digest` | str(80) | NN | `sha256:...` do conteúdo. |
| `atualizado_em` | datetime | NN | |

**`build_ref`**

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `digest` | str(80) | NN, UQ | Digest da Build (`sha256:...`). |
| `nome` | str(100) | | Por exemplo `aurora-context@1`. |
| `ambiente` | str(20) | NN | `development`, `staging`, `production`. |
| `runtime_url` | str | nulo | Endpoint que serve a Build. |
| `criado_em` | datetime | NN | |

### 4.5 Capacidades (Fase 1b)

`capacidade` e `agente_capacidade` estão especificadas em [04](04-capacidades-preflight-e-room.md), seção 3.

### 4.6 Chat (Sprint S8)

Um chat é uma execução de uma equipe, criada depois do preflight.

**`chat`**: `id` PK, `equipe_id` FK NN, `thread_id` str NN UQ (checkpointer do LangGraph), `snapshot_digest` str NN (digest do banco, dos arquivos de `context/` e da policy no momento da criação), `estado` str NN (`ativo`, `encerrado`, `bloqueado`), `criado_em` datetime NN.
**`chat_agente`** (N:N): `chat_id` e `agente_id`, ambos PK e FK.

O histórico de mensagens vive no `seif room` (arquivo) e no checkpointer; o banco guarda só o índice.

### 4.7 Governança (Fase 1b)

**`invariante`**: regra de governança aplicável a equipes.

| Coluna | Tipo | Restrições | Observação |
|---|---|---|---|
| `id` | int | PK | |
| `codigo` | str(100) | NN, UQ | Por exemplo `INV-SOMENTE-LEITURA`. |
| `enunciado` | str | NN | Texto da regra. |
| `tier` | str(30) | | Por exemplo `SECURITY`, `ARCHITECTURE`. |
| `status` | str(30) | NN | Por exemplo `RATIFIED`, `STARTER-UNRATIFIED`. Só invariantes ativas e não revogadas são checadas. |
| `forbids_patterns` | JSON | NN, default `[]` | Expressões regulares do registro de origem. Informativo; o preflight não as usa na primeira versão. |
| `regras` | JSON | NN, default `[]` | **Campo de aplicação:** regras tipadas sobre as tools do agente (ver 5). Vazio significa "documentada, mas não executável". |
| `origem` | str | | Caminho do registro de onde foi importada. |

**`equipe_invariante`** (N:N): `equipe_id` e `invariante_id`, ambos PK e FK, `ON DELETE CASCADE`.

## 5. Policy (Pydantic)

A `policy` cobre só o que o SEIF não cobre: limites do laço de execução e a política local de tools. Orçamento e seleção de contexto ficam no Context Profile.

```python
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class _Estrito(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

class PolicyFerramentas(_Estrito):
    permitir_pago: bool = False
    permitir_esqueleto: bool = False
    max_chamadas_por_tool: int = Field(default=3, ge=1, le=20)

class PolicyExecucao(_Estrito):
    max_passos: int = Field(default=10, ge=1, le=100)
    ao_bloquear: Literal["encerrar", "escalar"] = "encerrar"

class Policy(_Estrito):
    schema_version: Literal[1] = 1
    ferramentas: PolicyFerramentas = PolicyFerramentas()
    execucao: PolicyExecucao = PolicyExecucao()
```

Sutilezas: `extra="forbid"` (campo desconhecido falha); padrões que fecham; a policy do objetivo só estreita a do agente; `schema_version` para migrar linhas antigas; validar na escrita e na leitura; digest do JSON canônico no registro de cada execução. O mapeamento para middleware do LangChain está em [03](03-integracao-seif-ctx.md).

### Adaptadores (Pydantic, básico)

Tudo que depende do SEIF é um **adaptador** atrás de uma interface (porta). O SEIF é o padrão, vem ligado no front, e o usuário pode desligar ou trocar.

```python
class Adaptadores(_Estrito):
    contexto: Literal["seif-ctx", "pasta", "desligado"] | AdaptadorCustom = "pasta"  # padrão desde a decisão 78; seif-ctx exige o adaptador da S6b
    auditoria: Literal["seif-journal", "arquivo", "desligado"] | AdaptadorCustom = "arquivo"  # padrão desde a decisão 84; seif-journal exige a S8b
    transporte: Literal["seif-room", "memoria"] | AdaptadorCustom = "memoria"

class AdaptadorCustom(_Estrito):
    # "modulo:Classe". Só é aceito se estiver na lista permitida pelo OPERADOR
    # (configuração do servidor), nunca vindo de um payload de API.
    ref: str
```

Segurança: carregar um adaptador próprio executa código. A lista permitida é configuração do operador (variável de ambiente ou arquivo local), não um dado que a API aceite. Requer aprimoramento: contrato exato das portas.

### Observabilidade e regras de invariante (Pydantic, básico)

```python
class Observabilidade(_Estrito):
    provedor: Literal["nenhum", "langfuse"] = "nenhum"
    projeto: str | None = None
    # Nomes de variáveis de ambiente com as chaves; nunca os valores.
    chaves_env: tuple[str, ...] = ()
    registrar_conteudo: bool = False

class EfeitoMaximo(_Estrito):
    tipo: Literal["efeito_maximo"] = "efeito_maximo"
    efeito: Literal["read", "write"]

class FerramentasProibidas(_Estrito):
    tipo: Literal["ferramentas_proibidas"] = "ferramentas_proibidas"
    nomes_tool: tuple[str, ...]

class ExigirAprovacao(_Estrito):
    tipo: Literal["exigir_aprovacao"] = "exigir_aprovacao"
    nomes_tool: tuple[str, ...]

class EscritaExigeAprovacao(_Estrito):
    # Toda tool `write` do agente precisa ter aprovacao='humana'.
    tipo: Literal["escrita_exige_aprovacao"] = "escrita_exige_aprovacao"

class SomenteLiberadas(_Estrito):
    tipo: Literal["somente_liberadas"] = "somente_liberadas"

RegraInvariante = Annotated[
    EfeitoMaximo | FerramentasProibidas | ExigirAprovacao | EscritaExigeAprovacao | SomenteLiberadas,
    Field(discriminator="tipo"),
]
```

Traces: cada execução recebe `tags` e `metadata` com equipe, consumer, objetivo, digest da policy e digest do snapshot. `registrar_conteudo=false` é o padrão; como o Langfuse só mascara conteúdo se configurado (a verificar), o requisito mínimo é nunca enviar segredos. Requer aprimoramento: o catálogo de regras de invariante é um começo, e o mapeamento das invariantes do registro de origem é manual.

## 6. Regras de serviço (o banco não impõe)

1. Todo `comando` de `objetivo_comando` com `include` deve existir em `equipe_comando` da equipe do agente.
2. Se `comando.sub_grupo_id` existe, o sub-grupo deve pertencer à `categoria_id` do comando.
3. A policy efetiva só estreita: `efetiva = agente ∩ objetivo`.
4. Uma tool com `efeito = write` sempre exige aprovação, e nenhuma policy remove isso.
5. `fluxo` e `depende` não formam ciclo, salvo laço declarado.
6. Grupo personalizado expande-se em regras de tool na compilação; um comando em dois grupos aparece uma vez.
7. Dois comandos ligados por `substitui` não podem estar ambos com `include` no mesmo objetivo.
8. Se o `digest` de um `artefato_ref` difere do arquivo no disco, a referência está desatualizada.
9. Um `comando` só vai para `liberado` com `efeito_classificado=true`.
10. Só tools `liberado` (de servidor `liberado`) entram na lista de tools de um agente.
11. Preflight: para cada invariante ativa da equipe com `regras`, as tools efetivas do agente satisfazem todas as regras; uma violação bloqueia (`BLOCKED`).

## 7. Seed

O `seif-cli-grafo.html` contém os dados. O seed precisa de um mapa `id textual → id numérico`, porque o HTML usa ids como `cat:cli:2`.

| HTML | Tabela |
|---|---|
| `CATEGORIAS[*]` | `categoria` (`super` vira `super_grupo`) |
| `SUBGRUPOS[*]` | `sub_grupo` |
| `NOS[*]` com `tipo == "cmd"` | `comando` (`paid`→`pago`, `skeleton`→`esqueleto`, `sub`→`subfuncionalidades`) |
| `GRUPOS_PERSONALIZADOS` | `grupo_personalizado` (vazio no HTML; sem dados) |
| arestas "contém" | derivadas da hierarquia; sem linha em `relacao` |

As fontes próprias `seif` (`seif mcp serve`), `seif-context` (`seif ctx mcp --project context`) e `seif-cli` (`seif`) entram em `fonte` com `confianca='proprio'` e `estado='liberado'`. As tools MCP são carregadas com `nome_tool` e `fonte_id`. Preencher `efeito` exige revisão manual tool a tool.

### Fontes de ferramentas e manifesto

O que hoje está em `seed/` (instantâneo gerado e julgamento curado) é o caso particular da fonte `seif` de um formato geral, o **manifesto de fonte** (`fontes/<id>/`), descrito em [07](07-fontes-entrega-e-generalidade.md). O banco é o índice de execução; o manifesto é o que se revisa e versiona.

## 8. Decisões

Resolvidas:

- `Perfil` virou `Equipe`.
- Contexto e tools seguem o SEIF ctx e seus contratos.
- O grupo personalizado pertence à equipe.
- O override de instruções vai no Markdown do objetivo.
- Texto fica em arquivos, banco guarda referência e digest.
- `create_all` até o modelo estabilizar.
- MCP de terceiros nasce em quarentena; classificar o efeito e liberar explicitamente.
- Invariantes viram regras tipadas checadas no preflight (básico).
- Observabilidade por agente, com tags e metadados dos nossos conceitos.
- Vocabulário por vertical como mapa de rótulos por equipe.

Em aberto, para o dono do projeto (ver também [03](03-integracao-seif-ctx.md), seção 11):

1. `nome_tool` para comandos CLI sem tool MCP: derivar de `nome` (por exemplo `seif_relay_claim`) ou usar `cli_verbo` como identificador? Proposta: `seif_` + `cli_verbo` com `_` no lugar de espaços; decidir na S2.

Resolvida: capacidades obrigatórias por padrão em todo agente são `ctx_projeto` e `binario node >= 24` (decisão do dono).

## 9. Plano de implementação

1. Fase 1a: `categoria`, `sub_grupo`, `comando`, `relacao`, `equipe`, `equipe_comando`, `grupo_personalizado`, `grupo_comando`. Ajuste S1.1: `servidor_mcp`, colunas `liberacao`, `efeito_classificado` e `servidor_mcp_id` em `comando`, `equipe.vocabulario` e os `CHECK`s. Como `create_all` não altera tabelas existentes, apague `seif_grafo.db` (ainda sem seed) e recrie.
2. Teste em `sqlite://` (memória).
3. Seed a partir do HTML e das listas de tools MCP.
4. Fase 1b (depois da Fase 3): `agente_classe`, `objetivo`, `objetivo_comando`, `artefato_ref`, `build_ref`, `capacidade`, `agente_capacidade`, `invariante`, `equipe_invariante`.
