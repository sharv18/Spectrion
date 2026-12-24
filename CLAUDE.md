# Spectrion (formerly SignalSleuth): project rules

Evidence-first, agentic DSP platform. Full brief lives with the user; this file holds the working rules.

## Layout
- `apps/web`: Next.js 16, TS, Tailwind v4, shadcn/ui (base-ui). Pages: Overview, Data, Workbench, Analysis, Reports, How it works. (Run progress and human review show on Analysis.)
- `apps/api`: FastAPI, Pydantic, SQLAlchemy + Alembic (SQLite dev, Postgres deploy), uv with Python 3.12.
- `app/dsp` (pure NumPy/SciPy), `app/graph` (LangGraph: nodes, build, runner), `app/llm` (the ONLY Groq entry point). `app/rag` (curated notes + deterministic retrieval; the only citable sources), `app/reports` (pure exporters).

## Commands
- API: `cd apps/api && uv run uvicorn app.main:app --reload` (migrates on start); tests `uv run pytest`; lint `uv run ruff check`.
- Web: `cd apps/web && npm run dev`; types `npm run gen:api` (API must be running); check `npx tsc --noEmit && npm run lint && npm run build`.
- New migration: `uv run alembic revision --autogenerate -m "..."`.

## Rules
- Python does all measurements; an LLM never produces numbers, chart data or findings that skip verification.
- Every Groq call goes through `app/llm` (limiter, queue, retry, cache, usage). No other module imports groq.
- Never fabricate UI data. Unextracted values render as "—"; unbuilt capabilities are reported false in `/api/health` features and the UI disables or explains them.
- Contracts live in `app/schemas/api.py`; regenerate `apps/web/types/api.ts` after changing them.
- Next 16 differs from older versions: read `apps/web/node_modules/next/dist/docs/` before using unfamiliar APIs. Base UI `Button` with `render={<Link/>}` needs `nativeButton={false}`.
- Design tokens are in `apps/web/app/globals.css`; shared components in `components/kit.tsx`. Reuse them; no per-page styling systems.
- Keep `PROGRESS.md` current at milestones.

## UI rules
- No backend or API status, model usage or version info on screen.
- Show data only for the user's own uploads and analyses. The two demos (`app/demo/`) appear only on How it works and are never stored.

## Workflow rules
- LLM output is never trusted: validate against allowed ids/evidence and fall back to the template. Only `llm_dsp_router`, `llm_report` and `app/graph/qa.py` (question bar) call the model.
- Node ids in `app/graph/topology.py` must match `app/graph/build.py`; a test checks topology integrity.
- Tests must not read `.env` or call Groq (see `tests/conftest.py`); fake `get_llm_manager` in `app.graph.nodes` instead.
- The API holds a checkpoint DB open; restart it after changing graph code.

- Only cite notes that exist in `app/rag/kb/`; a citation must have a real, dated source. Retrieved text explains, never proves a measurement.

## Gotchas
- When editing files with Python scripts on Windows, pass `encoding="utf-8"` to `open()`; the default cp1252 corrupts non-ASCII characters and breaks the Next build.
- DSP code in `app/dsp` must stay pure (arrays in, typed results out) so graph nodes can wrap it.
