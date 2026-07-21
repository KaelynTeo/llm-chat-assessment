# llm-chat-assessment

Take-home assessment: a small FastAPI service that streams LLM responses token-by-token over SSE, persists chat history in SQLite so the model has multi-turn memory, ships with a minimal frontend, a pytest suite, and a Docker image.

**This is assessed code. Optimize for clarity and reviewability, not cleverness.** A reviewer should be able to open any file and understand it without prior context.

## Stack (fixed)

- Python 3.11
- FastAPI + `sse-starlette` for the streaming endpoint
- SQLAlchemy (sync is fine) + SQLite for persistence
- `pytest` + `httpx` (async client) for tests
- Docker for deployment

Do not add other frameworks (no LangChain, no Celery, no Redis, no Alembic — a `Base.metadata.create_all()` on startup is enough for this scope).

## Architecture

```
app/
  main.py       # FastAPI app, routes, SSE endpoint
  llm.py        # Provider abstraction (see below)
  db.py         # SQLAlchemy engine + session + models
  schemas.py    # Pydantic request/response models
frontend/
  index.html    # Single-page chat UI, served as a StaticFile or from /
tests/
  test_*.py
Dockerfile
docker-compose.yml   # optional, only if it makes local dev easier
requirements.txt
```

### LLM provider abstraction (`llm.py`)

Provider is selected by env var `LLM_PROVIDER` (`ollama` | `anthropic`). Each provider exposes the same async interface:

```python
async def stream_chat(messages: list[dict]) -> AsyncIterator[str]:
    """Yield response tokens one at a time."""
```

Anthropic uses the official `anthropic` SDK's streaming API. Ollama uses its `/api/chat` endpoint with `stream=true`. The route in `main.py` must not know which provider is behind the abstraction.

### Persistence

Single session is functionally sufficient, **but the schema must include `session_id`** so multi-session is a trivial future extension. Suggested tables:

- `sessions(id, created_at)`
- `messages(id, session_id, role, content, created_at)` — role in {`user`, `assistant`}

On each request: load prior messages for the session → append the new user turn → stream from the LLM → persist the completed assistant message once the stream finishes (not per-token).

### SSE endpoint

- `POST /chat` with `{session_id, message}` — returns `text/event-stream`
- Emit one event per token with `data: <token>`; terminate with a `done` event
- If the client disconnects mid-stream, still persist whatever assistant text was generated so far (don't leave the DB in a torn state)

## Constraints & non-goals

- **No auth.** Don't add it, even "just a header check."
- **No user accounts, no rate limiting, no observability stack.** Out of scope.
- **Every feature has a test.** If you add a route, add a test for it in the same change.
- **Mock the LLM in tests** — never hit a real provider from the suite. A fake `stream_chat` that yields a fixed token list is the right pattern.
- Keep `main.py` small. If it grows past ~150 lines, split into a `routes/` module.

## Testing

- Use `httpx.AsyncClient` against the FastAPI app (no live server needed)
- Use a file-based SQLite in a tmp dir per test, or `:memory:` with a shared connection — pick one and stick with it
- For SSE, read the response as a stream and assert on the sequence of events
- Cover: happy path streaming, session persistence across two calls (turn 2 sees turn 1), empty message rejection, provider-swap via env var

Run: `pytest -q`

## Docker

Single-stage `python:3.11-slim` image is fine. `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]`. Mount a volume for the SQLite file so data survives container restarts. Document the required env vars (`LLM_PROVIDER`, `ANTHROPIC_API_KEY` or `OLLAMA_HOST`) in the README.

## Style

- Type hints on all function signatures
- Default to no comments — clear names and small functions carry the load. Only comment non-obvious *why*.
- No premature abstraction. Two providers is not a plugin system.
- Don't add error handling for cases that can't happen. Do validate at the HTTP boundary (Pydantic handles most of it).
