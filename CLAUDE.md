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
- `preparar_contexto` is deterministic: loads the batch, computes `sensor_metrics`, and finds out-of-range parameters by comparing batch averages against `config/regras_bioprocesso.yaml`.
- `formular_pergunta_ishikawa` / `formular_porque` are LLM nodes that may call tools (via `ToolNode` named `usar_ferramenta`, at most once per question); `rotear_apos_ferramenta` sends control back to whichever phase called it.
- `perguntar_operador` pauses with `interrupt()`; `avaliar_informatividade` validates the answer (retry limits, length limits) and `rotear_apos_avaliar` picks the next node. Always exactly 6 Ishikawa + 5 Whys rounds — no early stopping, by design.
- After `orquestrar_analise` there is a real fan-out: `formular_porque` and `pre_busca_rag` run in the same superstep (proven by `tests/test_paralelizacao.py` with a barrier). There is intentionally **no** edge `pre_busca_rag → recomendar_tratativa`: a join would fire before the interrupt-driven 5 Whys loop finishes. `recomendar_tratativa` runs after `gerar_causa_raiz`.
- Every node is wrapped by `_com_log_estruturado` (structured JSON log per node, also persisted to the `eventos_log` table).

**Human-in-the-loop over HTTP.** `thread_id == str(batch_id)`. `POST /api/investigacoes/{batch_id}/iniciar` invokes until the first interrupt; `/responder` resumes with `Command(resume=...)`; `/ajustar` archives the current cycle into `ciclos_anteriores` and restarts. State lives in the checkpointer, never in `input()`.

**Persistence switches on `DATABASE_URL`.** Unset → SQLite files in `data/` (checkpoints, `observabilidade.db` with `eventos_log` and `relatorios`) and `InMemoryVectorStore` for RAG. Set → Postgres for checkpointer, logs, reports and RAG embeddings (production deploy, see `specs/deploy-producao/plano.md`). Reports persist as JSON rows in `relatorios`; the PDF (Jinja2 + xhtml2pdf in `reports.py`) is generated on demand and never written to disk.

**LLM (`config.py::get_llm`).** `LLM_PROVIDER`/`LLM_MODEL` via `init_chat_model`, with automatic fallback Groq → Gemini → Anthropic → OpenAI (only providers with a key set join the chain). If all fail, nodes raise `FalhaLLMError` and the API returns 503; the checkpointer allows resuming. `LLM_PROVIDER=fake` switches to the deterministic `fake_llm.FakeChatModel` and fake embeddings, and also disables API rate limiting — used by E2E/CI and demo mode.

**Tools (`tools.py`).** `consultar_leituras_biosensor` (read-only SELECT on `sensor_readings`, `batch_id` injected from state) and `consultar_recorrencia` (compares current NC against previous reports). The LLM decides when to call them.

**Sector adaptability is a requirement.** Sector-specific knowledge lives in `config/regras_bioprocesso.yaml` (thresholds, sensor ranges, Ishikawa categories) and `data/base_conhecimento/*.md` (RAG corpus). Don't hardcode bioprocess specifics in code.

## Testing rules

- `tests/conftest.py` has an autouse fixture that points `DB_PATH` at `tests/fixtures/biotecpredict_teste.db`, isolates the observability/reports DB to `tmp_path`, and unsets `DATABASE_URL` and `INTERNAL_API_KEY`. Modules import `DB_PATH` by name, so patches must target each module's bound name (`tools.DB_PATH`, `nodes.DB_PATH`, etc.), not just `config`.
- Use the `fake_llm` fixture (patches `nodes.get_llm`) for anything touching agentic nodes; tests never call a real provider or `data/biotecpredict.db`.
- `tests/test_backend.py` validates the live `/openapi.json`; `docs/openapi.yaml` is the documented contract generated from it — keep both in step when changing routes.

## Data

- `data/biotecpredict.db` is built from the versioned curated dataset in `data/simulacao_causa_raiz/` (15 synthetic batches: 5 ideal + 10 single-cause deviations). Scores/classifications come from BiotecPredict's real services, not invented. Classification thresholds: ≥80 ACCEPTABLE, ≥45 WARNING, else CRITICAL.
- `docs/demo/gabarito-testes.md` has scripted operator answers for manual testing of eligible batches.

## Git workflow (`specs/gitflow.md`)

- Gitflow: work branches (`feature/*`, `bugfix/*`, `docs/*`, `chore/*`, `test/*`) branch from and PR into `develop`; `release/*`/`hotfix/*` go to `main`. Never commit directly to `main`. Merges are `--no-ff`.
- Conventional Commits in Portuguese: `<tipo>(<escopo>): <descrição>`, e.g. `fix(frontend): adiciona titulo ...`.
- CI (`.github/workflows/ci.yml`): ruff, pytest, Vitest, then Playwright E2E with `LLM_PROVIDER=fake`; runs on PRs/pushes to `develop` and manual dispatch.

## Key docs

Specs: `specs/design.md` (architecture, data strategy, sector adaptation), `specs/fase02/design.md` (RAG, parallelism, governance, observability). Topic docs: `docs/RAG.md`, `docs/GOVERNANCA.md`, `docs/OBSERVABILIDADE.md`, `frontend/DESIGN.md` (design tokens).
