# Diagramas da proposta (v2)

Os diagramas usam Mermaid.

## 1. Modelo entidade-relacionamento

```mermaid
erDiagram
    SERVIDOR_MCP ||--o{ COMANDO : "origem das tools"
    EQUIPE }o--o{ INVARIANTE : "equipe_invariante"
    CATEGORIA ||--o{ SUB_GRUPO : "tem"
    CATEGORIA ||--o{ COMANDO : "contém"
    SUB_GRUPO |o--o{ COMANDO : "agrupa (opcional)"
    COMANDO ||--o{ RELACAO : "origem"
    COMANDO ||--o{ RELACAO : "destino"

    EQUIPE }o--o{ COMANDO : "equipe_comando"
    EQUIPE ||--o{ GRUPO_PERSONALIZADO : "possui"
    GRUPO_PERSONALIZADO }o--o{ COMANDO : "grupo_comando"

    EQUIPE ||--o{ AGENTE_CLASSE : "decompõe em"
    AGENTE_CLASSE ||--o{ OBJETIVO : "executa"
    OBJETIVO }o--o{ COMANDO : "objetivo_comando"
    OBJETIVO }o--o| ARTEFATO_REF : "instruções (arquivo)"
    AGENTE_CLASSE }o--o| BUILD_REF : "build ativa"
    AGENTE_CLASSE }o--o{ CAPACIDADE : "agente_capacidade"
    EQUIPE ||--o{ CHAT : "executa"
    CHAT }o--o{ AGENTE_CLASSE : "chat_agente"

    CATEGORIA {
        int id PK
        string nome
        string super_grupo "cli | mcp"
        string cor
    }
    SUB_GRUPO {
        int id PK
        string nome
        int categoria_id FK
    }
    COMANDO {
        int id PK
        string nome
        string nome_tool "nome para o modelo"
        string executor "cli | mcp | python"
        string cli_verbo "nulo = mcp_only"
        int servidor_mcp_id FK "nulo"
        string liberacao "quarentena | liberado | bloqueado"
        string aprovacao "humana | nenhuma"
        bool saida_nao_confiavel
        bool efeito_classificado
        string descricao
        string flags
        json subfuncionalidades
        string efeito "read | write"
        int max_chamadas
        int timeout_ms
        bool pago
        bool esqueleto
        bool engine
        bool local
        int categoria_id FK
        int sub_grupo_id FK "nulo"
    }
    RELACAO {
        int id PK
        int origem_id FK
        int destino_id FK
        string tipo "fluxo | contem | depende | complementa | substitui"
        string label
    }
    EQUIPE {
        int id PK
        string nome
        string descricao
        string ctx_caminho "projeto SEIF ctx"
        json vocabulario "rótulos por vertical"
        json adaptadores "contexto, auditoria, transporte"
    }
    GRUPO_PERSONALIZADO {
        int id PK
        string nome
        string cor
        int equipe_id FK
    }
    AGENTE_CLASSE {
        int id PK
        string nome
        string papel
        string modelo
        string consumer_id "id no AGENT.md"
        json policy
        json observabilidade "langfuse"
        int equipe_id FK
        int build_ref_id FK "nulo"
    }
    OBJETIVO {
        int id PK
        string nome "id no AGENT.md"
        string perfil_contexto "Context Profile"
        string modo "agentico | rotina"
        json policy "só estreita"
        int agente_id FK
        int instrucoes_ref_id FK "nulo"
    }
    SERVIDOR_MCP {
        int id PK
        string nome
        string transporte "stdio | http"
        string confianca "proprio | terceiro"
        string estado "quarentena | liberado | bloqueado"
        json env_refs "só nomes"
    }
    INVARIANTE {
        int id PK
        string codigo
        string tier
        string status
        json regras "campo de aplicação"
    }
    CHAT {
        int id PK
        int equipe_id FK
        string thread_id "checkpointer"
        string snapshot_digest
        string estado
    }
    CAPACIDADE {
        int id PK
        string nome
        string tipo "cli_verbo | mcp_tool | daemon_capability | ctx_projeto | binario | env"
        json verificacao
    }
    ARTEFATO_REF {
        int id PK
        string tipo
        string caminho
        string digest "sha256"
    }
    BUILD_REF {
        int id PK
        string digest "sha256"
        string ambiente
        string runtime_url
    }
```

## 2. Onde cada dado vive

```mermaid
flowchart LR
    subgraph DB["Banco SQLite (índice e composição)"]
        CAT[catálogo: comando, relacao]
        EQ[equipe, agente_classe, objetivo]
        REF[artefato_ref, build_ref<br/>só caminho e digest]
    end

    subgraph CTX["Projeto SEIF ctx (arquivos, fonte da verdade)"]
        AG["agents/&lt;id&gt;/AGENT.md<br/>context.yaml<br/>objectives/*.md"]
        KN["knowledge/**/*.md"]
        TL["tools/*.tool.yaml"]
        BL["builds/build-N/<br/>context-build.json"]
    end

    subgraph STORE[".seif/ (store governado, escrito só por verbos)"]
        JR[journal, memory, cycles]
        KU[knowledge units .seif]
        RL["relay (~/.seif/relay)"]
    end

    REF -. aponta para .-> AG
    REF -. aponta para .-> BL
    EQ -- consumer_id, perfil_contexto --> AG
    CAT -- nome_tool --> TL
```

## 3. Execução: do banco ao LangGraph

```mermaid
flowchart TD
    subgraph LG["LangGraph: grafo da equipe"]
        S([início do turno]) --> R[resolver_contexto<br/>tool context_resolve]
        R -->|BLOCKED| B[bloqueio<br/>encerrar ou escalar]
        R -->|RESOLVED ou<br/>RESOLVED_WITH_UNKNOWNS| A["agente (create_agent)<br/>system_prompt = messages do resolve<br/>tools = allowlist do objetivo"]
        A -->|tool de escrita| H[HumanInTheLoopMiddleware<br/>interrupt]
        A -->|tool de leitura| X[execução da tool MCP]
        H --> X
        X --> A
        A -->|handoff externo| RL[relay_brief / relay_claim]
        RL -. evento relay .-> A
        A -->|resposta final| AU[auditoria<br/>journal / log_append]
    end

    DB[(Banco)] -->|monta grafo e policy| LG
    MCP1["seif ctx mcp<br/>(8 tools de contexto)"] --> R
    MCP2["seif mcp serve<br/>(54 tools: relay, memory, provenance...)"] --> X
    ST[("SeifStore (BaseStore)<br/>memória longa")] --- A
    CK[("Checkpointer SQLite<br/>estado da thread")] --- LG
    DM["seif daemon<br/>bus: relay, inbox"] -. subscribe .-> RL
```

## 4. Política → middleware do LangChain

```mermaid
flowchart LR
    P1[policy.execucao.max_passos] --> M1[ModelCallLimitMiddleware]
    P2[policy.ferramentas.max_chamadas_por_tool<br/>comando.max_chamadas] --> M2[ToolCallLimitMiddleware]
    P3["comando.efeito = write"] --> M3[HumanInTheLoopMiddleware]
    P4[objetivo_comando include / exclude] --> M4["lista de tools passada a create_agent<br/>(filtrada antes de montar)"]
    P5[perfil_contexto + objetivo] --> M5["nó resolver_contexto<br/>(context_resolve)"]
    P6[policy.execucao.ao_bloquear] --> M6[aresta condicional BLOCKED]
```

## 5. Estágios: desenvolvimento e produção

```mermaid
flowchart LR
    subgraph DEV["Desenvolvimento"]
        W["working tree<br/>seif ctx mcp --project context/"]
    end
    subgraph BUILD["Release"]
        B1["seif ctx build<br/>builds/build-N (digest)"]
    end
    subgraph PROD["Produção"]
        RT["runtime HTTP da Build<br/>/v1/context/resolve, expand,<br/>consumption, outcome"]
        GW["gateway de tools + executor HTTP<br/>(Build v2)"]
    end
    W --> B1 --> B2 --> RT --> GW
```

## 6. Regras que o banco não impõe

```mermaid
flowchart LR
    A["objetivo_comando (include)"] -->|comando deve estar em| B["equipe_comando<br/>da equipe do agente"]
    C["comando.sub_grupo_id"] -->|mesma| D["categoria_id do comando"]
    E["relacao substitui"] -->|origem e destino não podem estar<br/>ambos include no mesmo objetivo| A
    F["artefato_ref.digest"] -->|deve igualar| G["sha256 do arquivo no disco"]
```

## 7. Criação de chat com preflight

```mermaid
sequenceDiagram
    participant F as Front
    participant A as API
    participant P as Preflight
    participant G as builder_grafo
    participant R as seif room

    F->>A: POST /api/chats (equipe, objetivo)
    A->>P: verificar capacidades dos agentes
    P-->>A: READY | READY_WITH_UNKNOWNS | BLOCKED (motivos)
    alt BLOCKED
        A-->>F: 409 com motivo por capacidade
    else READY
        A->>G: compilar grafo a partir do snapshot (banco + digests de context/)
        G-->>A: grafo compilado
        A->>R: abrir sala (seif start / room join)
        A-->>F: chat criado + digest do snapshot
        Note over A: journal append com o digest do snapshot
    end
```

## 8. Provedores de tool

```mermaid
flowchart LR
    C[comando.executor] -->|cli| CLI["subprocess<br/>seif verbo --json"]
    C -->|mcp| MCP["MCPAdapter<br/>seif mcp serve / seif ctx mcp"]
    C -->|python| PY[função local]
    CLI --> T[BaseTool]
    MCP --> T
    PY --> T
    T --> AG[create_agent / ToolNode]
    MCP -. sem cli_verbo .-> MO["mcp_only: marca no catálogo<br/>e issue no seif-cli"]
```

## 9. Importação de MCP de terceiros (negar por padrão)

```mermaid
flowchart TD
    A[Cadastrar servidor MCP<br/>confianca = terceiro, estado = quarentena] --> B[Importar tools<br/>tools/list]
    B --> C["Cada tool nasce:<br/>liberacao = quarentena<br/>efeito = write (presumido)<br/>efeito_classificado = false"]
    C --> D{Pessoa classifica o efeito<br/>read ou write}
    D --> E[efeito_classificado = true]
    E --> F{Liberar?}
    F -->|sim| G[liberacao = liberado]
    F -->|não| H[liberacao = bloqueado]
    G --> I[Disponível para equipes e objetivos<br/>sujeito à policy e às invariantes]
```

## 10. Camadas e local-first

```mermaid
flowchart TB
    subgraph NUCLEO["Núcleo (sem servidor): domínio, tools, policy, preflight, grafo"]
        N1[models, services, tools, policy, preflight, graph]
    end
    subgraph ENTRADAS["Entradas (todas opcionais)"]
        E1["CLI langchain-seif<br/>chat, preflight, export"]
        E2["MCP por stdio (padrão)<br/>ou HTTP"]
        E3["API HTTP (FastAPI)<br/>front e outras aplicações"]
    end
    subgraph SAIDAS["Saídas consumíveis"]
        S1["pacote de equipe<br/>.seif-equipe.json"]
        S2["projeto SEIF ctx<br/>context/"]
        S3["API de consumo<br/>mensagens e eventos"]
    end
    E1 --> N1
    E2 --> N1
    E3 --> N1
    N1 --> S1
    N1 --> S2
    N1 --> S3
    N1 -. traces .-> OBS["Langfuse<br/>(por agente, opcional)"]
    N1 -. transporte local .-> RM["seif room (por baixo dos panos)"]
```

## 11. Consumers em interação

```mermaid
sequenceDiagram
    participant U as Usuário
    participant C1 as Consumer A (função 1)
    participant C2 as Consumer B (função 2)
    participant R as Resolver de contexto
    U->>C1: pergunta
    C1->>R: resolve(consumer A, objetivo)
    R-->>C1: contexto próprio de A
    C1->>C2: delegação com referências (não com o texto resolvido)
    C2->>R: resolve(consumer B, objetivo)
    R-->>C2: contexto próprio de B
    C2-->>C1: resultado
    C1-->>U: resposta (com o histórico por consumer visível)
    U->>C2: pergunta direta a B (endereçamento @B)
```
