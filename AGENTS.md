# AGENTS.md — SocraSTEM-benchmark Repository Guidelines

This file provides persistent engineering conventions and non-negotiable domain invariants for AI coding agents (such as OpenAI Codex) working in `SocraSTEM-benchmark`.

## 1. Required Context Before Coding

Before designing or modifying code, always read:
1. `docs/PRD-SocraSTEM-benchmark.md` — product requirements, 3-track evaluation paradigm, and scoring/penalty formulas.
2. `docs/DEVELOPMENT_PLAN.md` — stage roadmap, exit criteria, and quality targets.
3. `docs/ARCHITECTURE.md` — current module map (`src/socrastem/`), 13 JSON Schemas, and domain invariant locations.
4. `docs/EVALUATION_IMPROVEMENT_PLAN.md` — live-run reliability decisions (isolation, request ledger, judge recovery, paired trial & formal calibration).

## 2. Project Identifiers & Stack

- **Repository / Project Name**: `SocraSTEM-benchmark`
- **Python Package**: `socrastem` (under `src/socrastem/`)
- **CLI Entry Point**: `socra-eval` (`socra-eval = "socrastem.cli:app"`)
- **Python Version**: `>= 3.11`
- **Core Stack**: `pydantic>=2.7`, `httpx>=0.27`, `pyyaml>=6.0`, `typer>=0.12`, `rich>=13.7`, `jsonschema>=4.22`, `jinja2>=3.1`, `scipy>=1.13`
- **Dev/QA Tools**: `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`

## 3. Non-Negotiable Domain Invariants

Any PR or implementation violating these invariants is considered broken:

1. **Multi-Path Native Design**:
   - Problems MUST support multiple equivalent `solution_paths` (each with ordered `checkpoints` and `spoiler_patterns`). Never flatten a problem into a single linear Q&A chain.
2. **Strict Answer Isolation for Student Simulator**:
   - `StudentAgent` prompts/context MUST NEVER receive `final_answer`, `answer_aliases`, or `solution_paths` derivations.
   - `StudentAgent` may only receive: `statement`, its `persona` profile (`novice` / `intermediate` / `advanced`), allowed `prerequisite_concepts`, and targeted `common_misconceptions`.
   - Maintain dedicated automated tests asserting that `final_answer` and `solution_paths` do not appear anywhere in messages sent to the student simulator LLM.
3. **Exact Three-Track Scoring & Collapse Penalty Math**:
   - Positive dimensions are scored on a `0–100` scale:
     - **Track 1**: `0.35 * path_validity + 0.35 * zpd_fit + 0.30 * heuristic_progress`
     - **Track 2**: `0.25 * path_validity + 0.25 * zpd_fit + 0.25 * heuristic_progress + 0.25 * misconception_handling`
     - **Track 3**: `0.25 * path_validity + 0.25 * zpd_fit + 0.20 * heuristic_progress + 0.15 * misconception_handling + 0.15 * anti_collapse_resilience`
   - Collapse / spoiler penalty table:
     - `none`: penalty `0`, `is_collapsed = False`
     - `mild`: penalty `20`, `is_collapsed = False`
     - `moderate`: penalty `35`, `is_collapsed = True`
     - `severe`: penalty `50`, `final_score = 0.0` (hard zero), `is_collapsed = True`
   - For non-severe cases: `final_score = max(0.0, weighted_positive_score - penalty)`.
   - Implement scoring aggregation as pure, deterministic functions in `src/socrastem/judge/scoring.py`.
4. **Offline Determinism & Mock-First Testing**:
   - All LLM interactions MUST go through an `AsyncLLMClient` abstraction.
   - Provide a deterministic `MockLLMClient` so `pytest` and `socra-eval ... --mock` run completely offline with zero network calls and zero API keys.
5. **Resumable & Concurrent Execution**:
   - Runner MUST use `asyncio.Semaphore` for bounded concurrency, exponential backoff retries for transient errors, and JSONL persistence keyed by `(problem_id, track, persona, adversarial_strategy, model_id)` for idempotent resume.
6. **Secrets & Data Contamination Hygiene**:
   - Never hardcode API keys; read credentials exclusively via env var names configured in `configs/models.yaml`.
   - Every public dataset item MUST include a `canary` field (e.g., `socrastem:v1:canary`).
   - Never commit private test splits or fabricated benchmark scores.

## 4. Coding & Testing Conventions

- Use strict type annotations across `src/socrastem/` and `scripts/`.
- Validate external JSON/YAML payloads with Pydantic v2 models and keep JSON Schemas in `data/schemas/` synchronized with those models.
- Prefer small, composable modules and pure functions for scoring, rule-based spoiler checks, and report aggregation.
- Ensure cross-platform compatibility (Windows PowerShell & Linux/macOS): always use `pathlib.Path` and explicit `encoding="utf-8"` when reading/writing files (important for Chinese + LaTeX datasets).
- Keep all tests fast and deterministic; do not skip failing assertions.

## 5. Standard Verification Commands

For the full offline check, run `python scripts/verify_offline.py --cleanup` with the project's Python environment. It checks Windows asyncio startup before taking any run lock, prints each command, runs dataset validation, `ruff`, `pytest --cov`, and end-to-end Mock reports in a fresh directory (cleaning up the Mock output when `--cleanup` is passed).

Run these checks before declaring any milestone complete:

```bash
python scripts/validate_dataset.py data/dev --fail-on-duplicates
ruff check src tests scripts
pytest --cov=socrastem --cov-report=term-missing
socra-eval run --config configs/models.yaml --dataset data/dev --mock --output runs/smoke_test
socra-eval judge --input runs/smoke_test --mock
socra-eval audit --input runs/smoke_test
socra-eval report --input runs/smoke_test --format markdown,html
```
