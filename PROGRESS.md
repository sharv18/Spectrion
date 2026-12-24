# Progress

**Current phase:** 2 complete (DSP engine + data management). Next: Phase 3 (LangChain + LangGraph + Groq), waiting on the Groq key, model ID and account limits.

## Done (Phase 1)
- Monorepo: `apps/api` (FastAPI, uv, Python 3.12) and `apps/web` (Next.js 16, Tailwind v4, shadcn/ui).
- API: `/api/health` (reports real feature flags), datasets upload/list/get/delete with type/size/empty validation, analyses list/get (create returns 501 until the engine exists), events, reports, feedback, `/api/workflow/topology`.
- DB: SQLAlchemy models + initial Alembic migration; auto-migrate on startup. Storage abstraction (local, traversal-safe, size-limited streaming).
- Frontend: design system (drafting-film light theme, IBM Plex Sans, ink rail), shared kit, six pages wired to the API with empty/loading/error states, workflow graph drawn from the topology endpoint with node state derived from events.
- Generated TS types from OpenAPI (`npm run gen:api`).

## Done (Phase 2)
- `app/dsp/signal.py`: loaders (CSV/TXT with time-column detection, WAV, NPY), profiler, data-quality checks, per-signal operation compatibility, min/max preview decimation.
- `app/dsp/analysis.py`: time-domain (RMS, crest, envelope, autocorrelation, periodicity), frequency-domain (calibrated FFT, Welch PSD, interpolated peaks, centroid, flatness, spectrogram), statistical (histogram, robust outliers, stationarity). Typed outputs with provenance in `app/schemas/dsp.py`.
- API: uploads are profiled on arrival; `PATCH /datasets/{id}` sets a missing sampling rate and re-profiles; `GET /datasets/{id}/preview`; datasets carry `profile` and `operations` (availability + reason). `dsp_engine` feature is now true.
- UI: Plotly (`components/charts/plot-frame.tsx`, lazy), raw waveform preview, signal properties, quality list, sampling-rate entry, Workbench operations list built from real compatibility (unavailable ones are explained, not offered).

## Done (Phase 3)
- `app/llm/manager.py`: the only Groq entry point. Sliding-window RPM/TPM limits, concurrency queue, bounded retries (Retry-After honoured), auth and 3-failure circuit breakers, LRU+TTL cache, daily cap, per-call usage in `llm_usage`, `llm_call` workflow events.
- `app/graph`: LangGraph with all 19 nodes (state, traced wrapper, `Send()` fan-out to time/frequency/statistical specialists, reducer merge, SqliteSaver checkpoints in `data/checkpoints.db`, `interrupt()` human review).
- LLM is used in exactly two places (router, report narrative), both validated: router ids are filtered to the allowed list; report numbers must appear in the evidence or the template is used. Every run works with no LLM.
- Claim checker re-reads the stored result files and blocks claims that do not match. Report separates measured / algorithmic / llm / assumption sections and lists limitations and unavailable AI.
- API: `POST /analyses` runs in a background pool; `POST /analyses/{id}/review`; `GET /llm/usage`; health has `llm_state`. Interrupted runs resume after restart.
- UI: Workbench Run works, Agent Activity shows live node state, LLM usage panel and accept/reject review panel; Overview shows real findings; Reports show unavailable-AI notices and limitations.
- Live check against Groq (`openai/gpt-oss-120b`): 2 calls per analysis (about 450 and 780 tokens, 1.1 s and 1.3 s).

## Done (Phase 4)
- Knowledge base: 14 short notes in `app/rag/kb/`, each with a dated citation to a standard text (Harris 1978, Welch 1967, Oppenheim and Schafer, Randall, Bendat and Piersol, Iglewicz and Hoaglin, Gray and Markel, Stoica and Moses). Project-written summaries, not quotations; reports say so.
- Retrieval (`app/rag/store.py`) is deterministic: notes are chosen by what was actually measured (trigger match), every measured quantity gets its best note, BM25 on the objective breaks ties. No embeddings, no network. Reports cite notes as [R#] and list full references.
- `GET /analyses/{id}/results` serves stored DSP results; the Analysis page draws envelope, autocorrelation, spectrum with peak markers, PSD, spectrogram, histogram and windowed RMS, only for operations that ran, plus measured-values table, findings and confidence.
- `GET /analyses/{id}/events/stream` (SSE, resumable with Last-Event-ID); the Agents page uses it and falls back to polling.
- `GET /reports/{id}/export` (Markdown), `GET /analyses/{id}/feedback`, `GET /knowledge`; Reports page has exports, references and a feedback form.
- Number guard is strict: any number in model text must appear in the evidence. Report prompt forbids unsupported harmonic or physical-cause claims.

## UI changes after Phase 4
- Data Explorer is upload only; raw waveform moved to Analysis. No delete button in the UI.
- UI shows the two newest analyses and reports (older kept on disk); findings are de-duplicated.
- Question bar on Analysis (`POST /analyses/{id}/ask`): answers from measured facts only, unmeasured numbers withheld.
- Test signals in `samples/`.

## Rename and cleanup
- Product name is Spectrion. Internal names (database file, logger names, folder) are unchanged.
- Backend status, capabilities and model usage removed from the UI. Overview is empty until something is analyzed.
- How it works page: two built-in demo signals via `GET /demos`, measured on request, never stored.
- CSS-only motion (page entrance, brand trace, settling content); disabled under reduced-motion.
- Earlier test data moved to `apps/api/data/_backup_testdata/`.

## Deeper analysis and chat bar
- Agent Activity page removed; progress and Accept/Reject review moved to Analysis (`components/run-status.tsx`).
- `app/dsp/insights.py`: quick answers (spike times, level change, frequency change, harmonics, noise, offset, clipping, gaps, energy) and five graphs, via `GET /analyses/{id}/insights`; also given to the question bar.
- Chat-style question bar pinned to the bottom of Analysis, and on Overview with file attach (`components/home-chat.tsx`): the first question runs the analysis, then answers.
- Review buttons in their new place not yet exercised in the browser.

## Decisions
- SQLite for dev, Postgres for deploy (same SQLAlchemy/Alembic code). Python pinned to 3.12 (system has 3.14).
- Events are polled for now (`after_id` supported); SSE arrives with Phase 4 live activity.
- LangChain/LangGraph/Groq deps are not installed yet (Phase 3).
- NaNs: up to 1% are linearly interpolated and reported; more is a blocking error. Frequency analysis needs a known uniform rate; non-uniform time columns disable it.
- Spectral peaks: amplitude at the peak bin (up to 1.4 dB scalloping), frequency parabolically interpolated.
- Metadata a file does not provide stays null and the UI shows "—".

## Known issues
- Whole signals load into memory (fine to ~200 MB); profiling runs inside the upload request. Move to a background job if large files feel slow.
- The Workbench readiness checklist now waits for hydration before showing live backend state (fixed the earlier hydration warning; clean console on a fresh load).
- Groq account is limited to 100 requests/day and 8000 tokens/min; the app caps itself at 90/day, 7 RPM and 7000 TPM.
- The knowledge base is small and curated (14 notes). It explains measurements; it never proves them. Adding notes means adding a file in `app/rag/kb/` with real citations.
- `next build` was not re-run after Phase 4 UI changes (dev server running); `tsc` and eslint are clean.
- Claim checker verifies consistency with stored results, not an independent re-measurement.
- Docker, Postgres and Redis are not installed on this machine; Phase 5 needs them.
- Next dev server rewrites `AGENTS.md` in `apps/web`; commit it as is.

## Tests
- `uv run pytest`: 61 tests (adds retrieval, citations, SSE replay, results, export and feedback; 53 before) (30 below, 12 LLM manager with a fake provider, 11 graph end-to-end: parallel branches and join, no-sample-rate skip, controlled mode, acquisition-only path, escalation then resume, failed branch recovery, fake-LLM router and report, hallucinated-number rejection, claim blocking). Tests use a temp DB and never read `.env`.
- Earlier: 30 tests. 22 DSP tests against analytic expectations (sine amplitude/RMS, Parseval for PSD, noise flatness/kurtosis, two-tone peaks, off-bin interpolation, autocorrelation period, AM envelope, chirp ridge, stationarity, outliers, loaders, quality, decimation keeps spikes) plus 8 API tests.
- Manual: uploaded a 2 kHz synthetic file (120 Hz + 350 Hz + noise + 1 spike): peaks found at 120.0 and 350.0 Hz, 1 outlier, preview chart and Workbench operations render.
- `tsc --noEmit`, `eslint`, `next build` clean. Pages checked visually in the browser pane (Overview, Data, Workbench, Agents).

## Next
- Phase 5: load and performance tests, Docker, Postgres, deployment docs, production build check, background-job queue for multi-worker deploys.
- Rotate the Groq key that was pasted in chat.
