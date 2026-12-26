# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Root-Spector is a LangGraph agent that conducts root cause investigations of bioprocess non-conformities (NCs) together with a human operator: 6 Ishikawa questions → identify main category → 5 Whys anchored on it → root cause + RAG-backed corrective/preventive recommendation → report. It reads batches from a SQLite DB using the schema of the companion project BiotecPredict. Code identifiers, docs, comments and commit messages are in **Portuguese**; keep that convention.

## Commands

```bash
# Backend setup (Python 3.11+; CI uses 3.11)
pip install -e ".[dev]"
cp .env.example .env

# Run API / frontend
uvicorn backend.main:app --reload
cd frontend && npm install && npm run dev        # http://localhost:5173

# Lint (CI gate)
ruff check .

# Python tests
pytest -v
pytest tests/test_graph.py
pytest tests/test_graph.py::<test_name>

# Frontend tests (Vitest) / build
cd frontend && npm run test
cd frontend && npx vitest run src/components/ListaLotes.test.tsx
cd frontend && npm run build

# E2E (Playwright) — webServer in playwright.config.ts starts backend+frontend itself
cd tests/e2e && npm ci && npx playwright install chromium && npx playwright test
```

Running the agent without the web layer: `root_cause_agent/main.py` is a harness that drives the graph with scripted answers.

## Architecture

**Two Python packages, one-way dependency.** `root_cause_agent/` is a self-contained agent library with no FastAPI dependency; `backend/main.py` imports it and exposes the compiled graph over HTTP for the single-screen React app in `frontend/` (state machine in `App.tsx`: list → question → review). Keep FastAPI out of `root_cause_agent/`.

**Graph (`root_cause_agent/graph.py`, nodes in `nodes.py`, state in `state.py`).**
- `preparar_contexto` is deterministic: loads the batch, computes `sensor_metrics`, and finds out-of-range parameters by comparing each batch's min and max against `config/regras_bioprocesso.yaml`.
- `formular_pergunta_ishikawa` / `formular_porque` are LLM nodes that may call tools (via `ToolNode` named `usar_ferramenta`, at most once per question); `rotear_apos_ferramenta` sends control back to whichever phase called it.
- `perguntar_operador` pauses with `interrupt()`; `avaliar_informatividade` validates the answer (retry limits, length limits) and `rotear_apos_avaliar` picks the next node. Always exactly 6 Ishikawa + 5 Whys rounds — no early stopping, by design.
- After `orquestrar_analise` there is a real fan-out: `formular_porque` and `pre_busca_rag` run in the same superstep (proven by `tests/test_paralelizacao.py` with a barrier). There is intentionally **no** edge `pre_busca_rag → recomendar_tratativa`: a join would fire before the interrupt-driven 5 Whys loop finishes. `recomendar_tratativa` runs after `gerar_causa_raiz`.
- Every node is wrapped by `_com_log_estruturado` (structured JSON log per node, also persisted to the `eventos_log` table).

**Human-in-the-loop over HTTP.** `thread_id == str(batch_id)`. `POST /api/investigacoes/{batch_id}/iniciar` invokes until the first interrupt, returns the pending question if one exists, or returns `pronto_para_revisao` if the cycle is finished (only `/ajustar` opens a new cycle); `/responder` resumes with `Command(resume=...)`; `/ajustar` archives the current cycle into `ciclos_anteriores` and restarts. State lives in the checkpointer, never in `input()`. Only one request at a time may advance a given batch; a concurrent one gets 409. After a 503, resubmitting replaces an answer that was not judged yet. The cycle is in `investigacao.py`; routes stay thin, and `erros.py` exceptions become HTTP status codes in `backend/main.py`.

**Persistence switches on `DATABASE_URL`.** Unset → SQLite files in `data/` (checkpoints, `observabilidade.db` with `eventos_log` and `relatorios`) and `InMemoryVectorStore` for RAG. Set → Postgres for checkpointer, logs, reports and RAG embeddings (production deploy, see `specs/deploy-producao/plano.md`). Reports persist as JSON rows in `relatorios`; the PDF (Jinja2 + xhtml2pdf in `reports.py`) is generated on demand and never written to disk.

**LLM (`llm.py::get_llm`).** `LLM_PROVIDER`/`LLM_MODEL` via `init_chat_model`, with automatic fallback Groq → Gemini → Anthropic → OpenAI (only providers with a key set join the chain). If all fail, nodes raise `FalhaLLMError` and the API returns 503; the checkpointer allows resuming. `LLM_PROVIDER=fake` switches to the deterministic `fake_llm.FakeChatModel` and fake embeddings, and also disables API rate limiting — used by E2E/CI and demo mode.

**Tools (`tools.py`).** `consultar_leituras_biosensor` (read-only SELECT on `sensor_readings`, `batch_id` injected from state; injection validates the whole `AgentState`, so `preparar_contexto` must set every field) and `consultar_recorrencia` (compares current NC against previous reports). The LLM decides when to call them.

**Sector adaptability is a requirement.** Sector-specific knowledge lives in `config/regras_bioprocesso.yaml` (thresholds, sensor ranges, Ishikawa categories) and `data/base_conhecimento/*.md` (RAG corpus). Don't hardcode bioprocess specifics in code.

## Testing rules

- `tests/conftest.py` has an autouse fixture that points `DB_PATH` at `tests/fixtures/biotecpredict_teste.db`, isolates the observability/reports DB to `tmp_path`, and unsets `DATABASE_URL` and `INTERNAL_API_KEY`. Database paths are always read as `config.X`, so patching `config` is enough.
- Use the `fake_llm` fixture (patches `nodes.get_llm`) for anything touching agentic nodes; tests never call a real provider or `data/biotecpredict.db`.
- `tests/test_backend.py` validates the live `/openapi.json`; `docs/openapi.yaml` is the documented contract generated from it — keep both in step when changing routes.

## Immutable business rules

These define the product. Don't change them as a side effect of other work; a change here is a product decision that also needs `specs/` updated.

**Input and eligibility**
- Input is the BiotecPredict SQLite schema (`batches`, `sensor_readings`), read-only. The `predictions` table is not used. `classification` is not a column: it is recalculated from `compliance_score` with BiotecPredict's real thresholds, set in `classification_thresholds` in the YAML: ≥80 ACCEPTABLE, ≥45 WARNING, otherwise CRITICAL.
- Only batches with `status='COMPLETED'` and a non-null `compliance_score` are listed. A null score is excluded, not treated as an error.
- A batch is eligible when `classification != ACCEPTABLE` **or** `risk_prediction != LOW_RISK`. `compliance_score` and the ML `risk_prediction` are independent signals and may disagree (`avaliacao.py::resumir_lotes`). A null risk (failed prediction) counts as different from LOW_RISK. `/iniciar` returns 422 for a batch that is not eligible.
- Out-of-range parameters are detected **deterministically** in Python, never by the LLM. A parameter is out of range if the batch's **min or max** reading falls outside `aceitavel_min`/`aceitavel_max` in the YAML, not the average (`avaliacao.py::calcular_sensor_metrics`). The agent investigates *why*; it never decides *which* parameter.
- Demo data is synthetic (`data/simulacao_causa_raiz/`, 15 batches: 5 ideal + 10 single-cause deviations). Its scores and risk come from running BiotecPredict's real, unmodified `ComplianceService`/`MLModel`, never invented. `data/biotecpredict.db` is committed on purpose (synthetic data, shipped with the deploy); the other `data/*.db` files never are. Tests use only `tests/fixtures/biotecpredict_teste.db`.

**Investigation method**
- Ishikawa always comes before 5 Whys. There are exactly **6 Ishikawa questions**, one per 6M category in the fixed YAML order: Método, Máquina, Material, Mão de obra, Meio ambiente, Medição. They are context questions, not direct questions about the out-of-range parameter. Then come exactly **5 Whys**, anchored on `categoria_principal`, each starting from the previous answer. There is no early stopping.
- After the 6 answers, `orquestrar_analise` picks `categoria_principal` (with a justification) and lists `categorias_descartadas` (each with a reason).
- Each question gets at most **one tool call**. `batch_id` is injected via `InjectedState`, never chosen by the LLM. The biosensor tool is a fixed `SELECT` with validated ISO dates (`data_inicio <= data_fim`).
- Operator answers go through two validation layers:
  - **Layer 1 (deterministic):** rejects empty answers, known evasive phrases (`RESPOSTAS_EVASIVAS_CONHECIDAS`) and answers over 2000 chars. A rejection doesn't count as an attempt; after 5 rejections on one question the investigation ends (`LimiteTentativasExcedidoError`).
  - **Layer 2 (LLM):** judges whether the answer is informative, with at most **2 attempts** per question. After 2 non-informative attempts the investigation moves on and records both attempts plus `informativa=False`.
- Graph routing is deterministic Python (`rotear_apos_*`). The LLM decides only question content, judgments and syntheses, never the next node. Secrets never enter prompts.
- `recomendar_tratativa` recommends a corrective and preventive action (CAPA/PDCA) only from the root cause, the RAG chunks and the recurrence cases. It must not invent practices beyond those sources, and it states whether the case is new or recurring.
- **Pedir ajuste** archives the full cycle in `ciclos_anteriores` and starts a new full cycle. Previous cycles are never overwritten (audit trail).
- The agent conducts the investigation *with* the operator; it never investigates on its own. "Orchestrator" and "report" are nodes of the same graph, not separate agents (deliberate simplicity).

**Output and resilience**
- `Diagnostico` is validated by Pydantic before it is persisted. The JSON goes to `relatorios`; the PDF is generated on demand only.
- If every configured LLM provider fails, the API returns HTTP 503 with "Serviço de IA indisponível, recarregue a página." There's no automatic retry loop, and progress stays checkpointed.
- API guardrails: a rate limit of 20 requests per 60 s per IP (off when `LLM_PROVIDER=fake`), CORS from `CORS_ALLOWED_ORIGINS`, and an `X-API-Key` header required when `INTERNAL_API_KEY` is set. Only `relatorio.pdf` stays open, so email links work. See `docs/GOVERNANCA.md`.
- No sector-specific threshold, name or parameter is hardcoded in nodes or the graph. Everything comes from `config/` and `data/base_conhecimento/`.

`docs/demo/gabarito-testes.md` has scripted operator answers for manual testing of the eligible batches.

## Frontend design system (`frontend/DESIGN.md`)

The user is a production-floor operator answering questions mid-shift, often unfamiliar with software. Rules:
- **Tokens only.** Colors, typography, heights, radii and shadows live in `src/styles/tokens.css`, the only place with hardcoded values. Every other style uses `var(--token)`. A new color means a new token.
- **Light, neutral surface**, `color-scheme: light`, not following the OS theme. `.on-dark` and `--accent-art` are for brand material only, never inside the product.
- **Solid purple (`--accent`) appears only on the primary button**: one primary action per screen (Responder, Investigar), never as a large fill. `.mensagem` (the agent's question) never has a solid purple background. Secondary buttons use `.secondary` (white background, 2px border); exit actions use `.link`.
- **Traffic-light colors are pastel**: background, border and text from the same color family (`--ok-*`, `--warn-*`, `--critical-*`, `--neutral-*`), never saturated red, yellow or green. Status never relies on color alone: `.badge::before` adds a dot and `.estado::before` a square.
- **`statusBadge.ts` is the only mapping** from API classification or risk values to visuals (`badgeClass()` for technical data, `estadoLote()` for the operator-facing word plus action). New backend values are mapped there, never per component. The original technical code stays visible in `.estado-codigo`.
- **Typography:** Inter (`--font-sans`) for body and headings (`h1`/`h2` weight 500). JetBrains Mono (`--font-mono`) for short uppercase metadata labels: eyebrow, `h3`, table headers, badges, IDs, parameters, units. Never set `font-family` inline.
- **Layout:** one column, `.page` max 720px, no sidebar, router or state library. Every block is a `.card` (+ `.section`). Use the existing classes (`.masthead`, `.actions`, `.qa-list`, `.callout`, `.alert--*`, `.progresso`, `.report-links`) before creating new ones.
- **Accessibility:** no interactive control under 48px tall (`--control-height`); answer fields are 52px (`--field-height`).
- UI text is in Portuguese; sensor keys are shown through `parametroLabel.ts`.

## Git workflow (`specs/gitflow.md`)

- Gitflow: work branches (`feature/*`, `bugfix/*`, `docs/*`, `chore/*`, `test/*`) branch from and PR into `develop`; `release/*`/`hotfix/*` go to `main`. Never commit directly to `main`. Merges are `--no-ff`.
- Conventional Commits in Portuguese: `<tipo>(<escopo>): <descrição>`, e.g. `fix(frontend): adiciona titulo ...`.
- CI (`.github/workflows/ci.yml`): ruff, pytest, Vitest, then Playwright E2E with `LLM_PROVIDER=fake`; runs on PRs/pushes to `develop` and manual dispatch.

## Key docs

Specs: `specs/design.md` (architecture, data strategy, sector adaptation), `specs/fase02/design.md` (RAG, parallelism, governance, observability). Topic docs: `docs/RAG.md`, `docs/GOVERNANCA.md`, `docs/OBSERVABILIDADE.md`, `frontend/DESIGN.md` (design tokens).

Course evidence (SCTEC) must stay versioned: `docs/prompts.md`, `docs/gitflow.md`, `docs/apresentacao.*`, `docs/checklist-fluxo.html`, `docs/demo/`, `docs/fase02/`, `specs/fase02/`, `scripts/`. Do not delete, move or rewrite it.
