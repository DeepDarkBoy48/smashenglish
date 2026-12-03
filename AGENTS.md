# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## Project Overview

SmashEnglish is an English learning platform backend. It exposes a FastAPI REST API that powers AI-driven features: grammar analysis, dictionary lookup, writing evaluation, translation, AI chat tutor, and spaced repetition (FSRS) review.

## Commands

All commands run from `my-fastapi-app/`:

```bash
# Activate virtualenv
source .venv/bin/activate

# Run dev server (hot reload)
uvicorn main:app --reload --port 8001

# Run with Docker Compose
docker compose up --build

# Run DB migration
python migrate_db.py

# Test scripts (not a test suite, just ad-hoc scripts)
python scripts/smoke_llm.py   # 真实调用 DeepSeek，会产生少量费用
```

Environment (`my-fastapi-app/.env`): `DEEPSEEK_API_KEY` (OpenAI-compatible backend, `LLM_BASE_URL` optional), `GEMINI_API_KEY` (optional; Gemini models only offered when set), `LLM_DEFAULT_MODEL` / `LLM_LITE_MODEL` to switch the default vendor.

## Architecture

The backend is a single-file FastAPI app with no sub-routers. All code lives in `my-fastapi-app/`:

- **`database.py`** - Environment-based MySQL configuration and bounded connection/read/write timeouts.
- **`main.py`** - FastAPI route handlers + MySQL CRUD logic. Synchronous DB-only handlers use `def` (worker threads); AI handlers remain `async` and offload DB segments using `run_in_threadpool`. Routes include `/analyze`, `/lookup`, `/quick-lookup`, `/rapid-lookup`, `/translate`, `/writing`, `/chat`, `/saved-words`, `/daily-notes`, `/video-notebooks`, `/reading-notebooks`, `/review/*`.
- **`ai_service.py`** - All AI feature prompts and per-feature `(model, thinking_level)` config in `FEATURE_CONFIGS`. Default model `deepseek-flash` (env `LLM_DEFAULT_MODEL`), options include `deepseek-v4-pro` and Gemini models when configured; `minimal` = thinking disabled. Service functions are `async` and accept an optional `user_api_key`.
- **`llm_provider.py`** - Vendor adapter with two backends routed by model name: `gemini-*` → Google GenAI SDK (native response_schema, Google Search), everything else → OpenAI-compatible Chat Completions (DeepSeek via `LLM_BASE_URL`, server-side web search). Exposes `generate_json` (Pydantic-validated, retry) and `generate_text` (with citations). Business code must not import vendor SDKs directly.
- **`schemas.py`** - All Pydantic v2 models for request/response validation and LLM structured output schemas.
- **`migrate_db.py`** - One-off DB migration script; run manually when adding columns.

## Key Patterns

**User API key passthrough**: Routes accept an `X-LLM-API-Key` header (and `X-LLM-Feature-Config` for per-feature model overrides, whitelisted by `available_models`); if present, a per-request client is created instead of the global default client.

**Saved words encounter system**: A word is stored once per `word` (case-insensitive). Each time the same word is looked up from a different source (URL, video notebook, reading notebook, daily note), a new "encounter" object is appended to the `data` JSON payload's `encounters` list. The payload schema version is `schemaVersion: 2`. The `build_encounter_key()` function generates a SHA1-based dedup key from `word + source_key + context`.

**FSRS integration**: The `fsrs` library (`Scheduler`, `Card`, `Rating`) handles spaced repetition scheduling. Ratings map as: 1=Again, 2=Hard, 3=Easy. FSRS state fields (`stability`, `difficulty`, `elapsed_days`, `scheduled_days`, `reps`, `state`) are stored as columns on `saved_words`.

**Structured output**: Gemini uses native `response_schema`; DeepSeek only supports `json_object` (none with web search), so the OpenAI-compatible backend injects the Pydantic JSON Schema into the system prompt. Both paths validate with `model_validate_json`.

**Read aloud (TTS)**: `/fastapi/review/read-aloud` returns 503 for now (TTS not wired in the adapter yet).

**Database**: MySQL at remote host, accessed via PyMySQL with `DictCursor`. No ORM. All queries are raw SQL in `main.py`.


## Deployment and performance

Read WORK.md and docs/deployment/README.md before deployment. Keep one monorepo for the React frontend and FastAPI backend. Never hardcode passwords or change source code to switch database hosts: use DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME. Default DB_HOST is mysql-container on appnet. DB_WORKERS defaults to 8. Do not run migration scripts automatically.

The offline regression suite is `python -m unittest discover -s tests -v` from my-fastapi-app. It does not call live AI or alter production data. Keep the shared MySQL, proxy and gateway rules intact; validate candidates before replacing application containers. Retain stopped rollback containers with restart disabled, plus their original docker inspect; restore the saved restart policy when rolling back.
