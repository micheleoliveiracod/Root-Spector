# Estrutura do Projeto: Root-Spector

Organização de diretórios: motor do agente em Python (`root_cause_agent/`),
API web separada em `backend/`, frontend React minimalista, configuração/dados
separados do código, specs e documentação versionadas.

`root_cause_agent/` é a biblioteca do agente, autossuficiente, sem nenhuma
dependência de FastAPI, importável e executável (via `main.py`, o harness)
sem subir servidor nenhum. `backend/` é a camada web: importa
`root_cause_agent` como dependência e expõe o grafo por HTTP pro `frontend/`.
Essa separação é o que permite reusar o motor do agente em outro contexto
(ex.: um outro setor produtivo, ou uma CLI) sem arrastar FastAPI junto, ver
`specs/product.md` § adaptabilidade.

---

## Estrutura de Diretórios

```
/
├── root_cause_agent/
│   ├── __init__.py
│   ├── models.py         # Pydantic: NaoConformidade, RespostaIshikawa, PorQue,
│   │                      # CategoriaAnalise, CategoriaDescartada, CicloAnterior, Diagnostico
│   ├── state.py           # AgentState (TypedDict) + CATEGORIAS_ISHIKAWA_ORDEM
│   ├── erros.py            # exceções do agente, traduzidas para HTTP em backend/main.py
│   ├── config.py           # .env, carga do YAML de regras, caminhos dos .db
│   ├── lotes.py            # leitura do banco do BiotecPredict, somente leitura
│   ├── avaliacao.py        # classificação, métricas de sensor, elegibilidade dos lotes
│   ├── banco.py            # acesso ao banco do agente (SQLite ou Postgres)
│   ├── observabilidade.py  # logging estruturado e callback de chamadas ao LLM
│   ├── llm.py              # get_llm() (fallback Groq→Gemini→Anthropic→OpenAI, Fase 2)
│   ├── investigacao.py     # ciclo da investigação: iniciar, retomar, responder, ajustar
│   ├── tools.py              # consultar_leituras_biosensor (batch_id via InjectedState,
│   │                          # datas validadas); validar_resposta_operador (Camada 1);
│   │                          # consultar_recorrencia (Fase 2)
│   ├── rag.py                  # (Fase 2) chunking + embedding + InMemoryVectorStore
│   ├── resumo_diario.py         # (Fase 2) agrega investigações concluídas de um dia
│   ├── nodes.py                # preparar_contexto, formular_pergunta_ishikawa,
│   │                            # orquestrar_analise, formular_porque, perguntar_operador,
│   │                            # avaliar_informatividade, gerar_causa_raiz, pre_busca_rag,
│   │                            # recomendar_tratativa (Fase 2)
│   ├── graph.py                 # monta e compila o StateGraph com checkpointer (SQLite local
│   │                             # ou Postgres, conforme DATABASE_URL, Fase 2)
│   ├── reports.py                # Diagnostico -> tabela relatorios (SQLite/Postgres, Fase 2) + PDF sob demanda (Jinja2 + xhtml2pdf)
│   └── main.py                     # harness de teste (roda o grafo com respostas em código)
│
├── backend/                          # FastAPI -- camada web, depende de root_cause_agent
│   ├── __init__.py
│   ├── guardrails.py                    # limite de taxa, X-API-Key e CORS (Fase 2)
│   └── main.py                          # app FastAPI: lotes, investigação, ajuste, relatório,
│                                          # resumo diário; tradução de erros para HTTP
│
├── frontend/                       # React + TypeScript + Vite, única tela, sem router
│   ├── DESIGN.md                       # tokens, tipografia, padrões de layout do design system
│   └── src/
│       ├── App.tsx                    # máquina de estado: lista → pergunta → revisão (já com o link do relatório)
│       ├── api.ts                      # fetch() helpers pro backend/
│       ├── statusBadge.ts              # classification/risk_prediction -> classe de badge pastel
│       ├── parametroLabel.ts           # chave do sensor (agitator_speed) -> rótulo em português
│       ├── styles/tokens.css           # CSS custom properties (cor, tipografia, raio) do design system
│       └── components/
│           ├── ListaLotes.tsx (+ .test.tsx)          # lista + parâmetro(s) fora da faixa por lote
│           ├── PerguntaAtual.tsx (+ .test.tsx)        # pergunta + histórico de parâmetros do lote
│           └── RevisaoRespostas.tsx (+ .test.tsx)     # cadeia + link do relatório | pedir ajuste
│
├── deploy/
│   ├── backend.Dockerfile
│   ├── frontend.Dockerfile
│   ├── nginx.conf
│   └── docker-compose.yml
│
├── config/
│   └── regras_bioprocesso.yaml     # thresholds, faixas por sensor, categorias Ishikawa
│                                    # (trocar este arquivo adapta o agente a outro setor)
│
├── data/
│   ├── biotecpredict.db                # versionado (sintético) -- montado a partir de simulacao_causa_raiz/
│   ├── base_conhecimento/              # 11 documentos usados pelo RAG (Fase 2)
│   ├── checkpoints.db                  # NUNCA versionado -- estado do LangGraph em runtime (gerado)
│   ├── observabilidade.db              # NUNCA versionado -- eventos_log e relatorios (gerado)
│   └── simulacao_causa_raiz/           # dataset curado versionado: 15 lotes (5 ideais + 10 com desvio)
│       ├── README.md                      # causa raiz + parâmetro(s) afetado(s) de cada cenário
│       └── csv/                             # 1 arquivo por lote (leituras brutas, sem score/classificação)
│
├── tests/                             # toda a suíte de testes, um único diretório
│   ├── fixtures/
│   │   └── biotecpredict_teste.db      # estático, versionado (pequeno, determinístico)
│   ├── test_tools.py
│   ├── test_graph.py
│   ├── test_config.py                  # fallback de LLM (mockado, ver specs/tech.md)
│   ├── test_backend.py                 # rotas do backend/ + contrato OpenAPI
│   ├── test_investigacao.py            # retomada, limites e falhas do ciclo
│   ├── test_*.py                       # RAG, observabilidade, governança, recorrência etc.
│   └── e2e/                            # Playwright -- pacote Node próprio, E2E local + CI
│       ├── playwright.config.ts             # webServer: sobe backend + frontend automaticamente
│       └── tests/
│           └── investigacao.spec.ts             # fluxo completo + caso de "pedir ajuste"
│
├── reports/                          # não usado em runtime desde a Fase 2 (Diagnostico persiste na
│                                      # tabela relatorios, PDF sempre sob demanda); só .gitkeep versionado
│
├── scripts/                         # administração do GitHub (labels, milestones, issues, board)
│
├── specs/                            # contexto permanente do projeto (este diretório)
│   ├── product.md                       # visão de produto, problema, solução, escopo
│   ├── tech.md                          # stack tecnológica
│   ├── structure.md                     # este arquivo
│   ├── requirements.md                  # RF/RNF, entrada/saída, critérios de aceitação
│   ├── design.md                        # arquitetura, fluxo do grafo, decisões
│   ├── ci-cd.md                         # workflows do GitHub Actions
│   └── gitflow.md                       # convenção de branches/commits/PRs (metodologia)
│
├── docs/
│   ├── PRD.md                        # documento de requisitos de produto
│   ├── cenarios-de-uso.md            # cenários de uso passo a passo (fluxo principal + erro/ajuste)
│   ├── diagrama-fluxo.md             # diagramas Mermaid: grafo LangGraph + sequência HTTP
│   ├── openapi.yaml                  # contrato da API, gerado a partir do schema real do FastAPI
│   ├── mapeamento-processo.html      # mapa BPMN do processo (Fase 1 implementada + Fase 2 roadmap)
│   ├── fluxo-tecnico-agente.html     # fluxo técnico do agente (grafo, interrupt/checkpointer)
│   ├── prompts.md                    # registro cronológico dos prompts/decisões do projeto
│   ├── gitflow.md                    # plano operacional: milestones, branches, issues, status
│   ├── apresentacao.md / .html       # slides da Fase 1
│   ├── checklist-fluxo.html          # checklist visual do rubric
│   ├── fase02/                       # evidências de QA, DevOps e low-code
│   └── demo/                         # screenshots de demonstração + gabarito-testes.md (roteiro de
│                                      # respostas prontas pra testar os lotes elegíveis do dataset atual)
│
├── .github/
│   └── workflows/
│       └── ci.yml                    # ruff + pytest + Vitest + Playwright (push e PR em develop)
│
├── .dockerignore
├── .env.example
├── .venv.example                    # passos para criar o ambiente virtual
├── CLAUDE.md                        # orientações para agentes de código
├── .gitignore
├── pyproject.toml
└── README.md
```

---

## Responsabilidades por Camada

### `root_cause_agent/`

Motor do agente. Cada módulo tem responsabilidade única, é essa separação
(planejamento/estado, execução determinística, uso de ferramenta, geração
da resposta) que satisfaz o critério do rubric sobre organização do agente,
sem precisar de camadas completas de Clean Architecture (RNF5).

| Módulo | Tipo | Responsabilidade |
|---|---|---|
| `models.py` | Schemas | Contratos de entrada/saída (Pydantic) |
| `state.py` | Estado | `AgentState`, memória compartilhada do grafo |
| `erros.py` | Exceções | Falhas do domínio, sem dependência de HTTP |
| `config.py` | Configuração | `.env`, YAML de regras e caminhos dos bancos |
| `lotes.py` | Leitura | Consultas ao banco do BiotecPredict, somente leitura |
| `avaliacao.py` | Regras | Classificação, parâmetros fora da faixa e elegibilidade |
| `banco.py` | Persistência | Conexão e consultas em SQLite ou Postgres |
| `observabilidade.py` | Observabilidade | Logging estruturado e registro das chamadas ao LLM |
| `llm.py` | Provedor | Seleção e fallback de LLM |
| `investigacao.py` | Ciclo | Iniciar, retomar, responder, ajustar e concluir |
| `tools.py` | Ferramenta + validação | Consulta a biosensor; validação determinística da resposta do operador |
| `nodes.py` | Nós do grafo | Lógica determinística + agêntica de cada etapa |
| `graph.py` | Grafo | Monta/compila o `StateGraph` com checkpointer |
| `reports.py` | Saída | `Diagnostico` em JSON na tabela `relatorios` e PDF sob demanda |
| `main.py` | Harness | Execução não-interativa do grafo, usada pelos testes |

### `backend/`

Camada web, único lugar do projeto com dependência de FastAPI. Importa
`root_cause_agent` (grafo, models, config) como biblioteca; nunca o
contrário. Responsabilidade: expor o grafo por HTTP (listar lotes, iniciar/
responder/revisar/ajustar investigação, `responder` já grava o relatório na
tabela `relatorios` ao concluir o ciclo, `GET /api/relatorios/{id}` devolve
esse relatório e `GET /api/relatorios/resumo-diario` agrega os do dia,
Fase 2), tratar `FalhaLLMError` como HTTP 503, e aplicar os guardrails de
governança (rate limit, `X-API-Key`, Fase 2). Ver `specs/design.md` §
Interface para o contrato completo de rotas.

### `config/`

Regras do setor produtivo, o único lugar com limiares/nomes específicos
(RNF3). Para adaptar a outro setor: trocar este arquivo (mesma estrutura de
chaves), sem tocar em `root_cause_agent/`.

### `data/`

`biotecpredict.db` (a entrada da aplicação) é **versionado** por conter só
dados sintéticos e precisar embarcar no deploy. `checkpoints.db` e
`observabilidade.db`, gerados em runtime, nunca são. `simulacao_causa_raiz/`
é o dataset de origem (CSVs + README com a causa raiz de cada cenário), ver `specs/design.md` §
Estratégia de dados.

### `tests/`

Toda a suíte de testes vive num único diretório. `tests/fixtures/biotecpredict_teste.db`
é a única base de dados que os testes automatizados usam, pequena,
determinística, versionada (arquivo estático, sem script gerador no
projeto). Nunca usada pela aplicação em execução. Os testes Python cobrem
o agente (`test_tools.py`, `test_graph.py`), a cadeia de fallback de LLM
(`test_config.py`, mockada) e o `backend/` (`test_backend.py`, via
`TestClient` + contrato OpenAPI), nenhum desses testes chama um provedor
de LLM real.

`tests/e2e/` é um pacote Node próprio (Playwright), separado de
`frontend/`, a suíte não faz parte do build da aplicação, só do processo
de verificação. `webServer` em `playwright.config.ts` sobe `backend/`
(uvicorn) e `frontend/` (vite dev) automaticamente antes dos testes,
sempre contra `tests/fixtures/biotecpredict_teste.db` e `LLM_PROVIDER=fake`.
Mesmo comando (`npx playwright test`, rodado dentro de `tests/e2e/`) roda
local e no CI (`.github/workflows/ci.yml`, job `e2e`).

### `specs/` vs. `docs/`

Distinção deliberada: `specs/` é contexto **estável** (visão de produto,
stack, estrutura, requisitos, arquitetura, convenções), muda pouco depois
de definido. `docs/` reúne
os guias da versão atual e as evidências do desenvolvimento (prompts,
planejamento, slides, QA e DevOps). `specs/gitflow.md` define a convenção;
`docs/gitflow.md` aplica essa convenção ao plano concreto da entrega.

---

## Convenções

- Nomes de arquivos e módulos em `snake_case` (Python).
- Nomes de componentes em `PascalCase` (React/TypeScript).
- Cada módulo do agente tem responsabilidade única, lógica de decisão de
  conteúdo (LLM) fica em `nodes.py`, nunca em `tools.py`/`config.py`.
- Imports absolutos a partir de `root_cause_agent.*`.
- Nenhum limiar de setor hardcoded fora de `config/`.

---

**Versão**: 1.0.0
**Status**: Fases 1 e 2 implementadas; versão atual verificada localmente e em
Docker (pytest, Vitest e Playwright).
