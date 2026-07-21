# llm-chat-assessment

A minimal streaming chat service. FastAPI backend that talks to an LLM (Ollama or Anthropic) via a swappable provider, streams tokens to the browser over SSE, and persists multi-turn history in SQLite. Single-page vanilla-JS frontend. Pytest test suite. Runs locally or in Docker.

## Quick start (Docker)

```bash
docker compose up --build
```

Open http://localhost:8000. By default the container tries to reach Ollama at `http://host.docker.internal:11434` (Docker Desktop). To use Anthropic instead:

```bash
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=sk-... docker compose up --build
```

The SQLite file lives on the `chat-data` named volume and survives container restarts.

## Local setup

Requires Python 3.11.

```bash
pip install -r requirements-dev.txt
export LLM_PROVIDER=ollama         # or "anthropic" with ANTHROPIC_API_KEY set
uvicorn app.main:app --reload
```

Open http://localhost:8000.

### Running tests

```bash
pytest -v
```

33 tests, ~0.4s. No network, no external services — the LLM is mocked and SQLite is file-backed per test.

## Configuration

| Env var             | Default                          | Notes                                         |
| ------------------- | -------------------------------- | --------------------------------------------- |
| `LLM_PROVIDER`      | `ollama`                         | `ollama` or `anthropic` (case-insensitive)    |
| `DATABASE_URL`      | `sqlite:///./chat.db`            | Any SQLAlchemy URL                            |
| `OLLAMA_HOST`       | `http://localhost:11434`         | Local Ollama server                           |
| `OLLAMA_MODEL`      | `llama3`                         | Any model available in your Ollama install    |
| `ANTHROPIC_API_KEY` | *(required for anthropic)*       |                                               |
| `ANTHROPIC_MODEL`   | `claude-sonnet-4-6`              |                                               |

## Architecture

```mermaid
flowchart LR
    Browser["Browser<br>vanilla JS<br>fetch + ReadableStream"]
    API["FastAPI<br>app/main.py"]
    Repo["Repository<br>app/repository.py"]
    DB[("SQLite<br>chat.db")]
    LLM["LLM Provider<br>app/llm.py"]
    Ollama[("Ollama")]
    Anthropic[("Anthropic")]

    Browser -->|GET /| API
    Browser -->|GET /history| API
    Browser -.->|POST /chat<br>SSE stream| API
    API --> Repo
    Repo --> DB
    API --> LLM
    LLM -.->|LLM_PROVIDER=ollama| Ollama
    LLM -.->|LLM_PROVIDER=anthropic| Anthropic
```

Request lifecycle for `POST /chat`:

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI /chat
    participant DB as SQLite
    participant L as LLM Provider

    B->>A: POST /chat {message}
    A->>DB: save_message(user)
    A->>DB: get_history(session)
    A->>L: stream_completion(messages)
    loop each token
        L-->>A: token
        A-->>B: SSE: data: <token>
    end
    A-->>B: SSE: event: done
    A->>DB: save_message(assistant, full reply)
```

## Design decisions

### SSE over WebSockets

Chat responses are strictly server→client after the initial request lands. That's SSE's model — one HTTP request, a long-lived response, one direction. WebSockets buy full-duplex, which we don't use, at the cost of a protocol upgrade, framing, and reconnection machinery. SSE also flows through anything that speaks HTTP: proxies, load balancers, `curl -N`, browser DevTools. On the client, `fetch` + `ReadableStream` is ~30 lines and the wire format is human-readable in the Network tab. Client disconnect surfaces to the server as a normal task cancellation, which our stream generator's `finally` block handles by persisting whatever tokens had already arrived.

### Replay full history on every turn

Both the Anthropic Messages API and Ollama's `/api/chat` are stateless — every request carries the full conversation. So does ours. On each turn: `save_message(user)` → `get_history(session_id)` → hand the full list to `stream_completion(messages)`. No server-side "conversation object" to keep in sync with the DB, no cache invalidation problem. The DB is the single source of truth — kill the process mid-stream, restart, `/history` still tells you what was said.

The tradeoff is context growth: at some scale we'd need windowing (drop oldest, or summarize into a system prompt). For this scope that's premature — flagging as the natural next step.

### Provider abstraction (`app/llm.py`)

Two concrete providers (`AnthropicProvider`, `OllamaProvider`) plus a `FakeLLM` test double, all conforming to a small Protocol:

```python
async def stream_completion(messages: list[Message]) -> AsyncIterator[str]: ...
```

The route in `app/main.py` never branches on provider name; `get_provider()` reads `LLM_PROVIDER` and returns the concrete class. In tests, FastAPI's `app.dependency_overrides[get_provider]` swaps in `FakeLLM` — no env vars, no monkeypatching. `FakeLLM` is deliberately **not** selectable via `LLM_PROVIDER`, so there's no way to accidentally ship the fake to prod.

Why not just pick one SDK and inline it? The LLM space moves fast: models get deprecated, new providers emerge, self-hosted vs. hosted is a real tradeoff. Isolating that one seam is worth the ~30 lines.

### Testing methodology

Three layers, each catching something the others can't. Every test mocks the LLM — no network in the suite, ~0.4s to run all 33.

**Unit** (`test_repository.py`, `test_llm.py`) — pure functions and small classes tested in isolation. Repository runs against a real SQLite file per test (SQLite's real semantics are cheaper than mocking the ORM). Provider dispatch, `FakeLLM` yield order, `_split_system` helper. No HTTP.

**Endpoint** (`test_chat.py`, non-streaming cases) — httpx `AsyncClient` with `ASGITransport` calls the FastAPI app in-process. No sockets, no live server; the transport is a Python function call. Covers request validation (empty / whitespace / missing message → 422), session isolation, static file serving, and JSON response shapes.

**Streaming** — same fixture, but reads the response body incrementally with `aiter_text` and parses SSE frames. The two headline assertions:

- `test_stream_arrives_as_multiple_frames_not_one_blob` — parses the body into SSE events and asserts each token became its own frame. If the server buffered, we'd see one frame with concatenated data; this test fails that.
- `test_second_turn_includes_first_turn_history` — sends two `/chat` calls, then asserts `fake_llm.calls[1]` is *exactly* `[user "first", assistant "Hello, world!", user "second"]`. This is the direct proof that memory works: the LLM demonstrably saw prior turns on the second call.

**FakeLLM records inputs.** Beyond yielding a fixed token tuple, `FakeLLM` appends every call's `messages` argument to a `.calls` list. That's what makes the "second turn sees first turn" assertion possible without inspecting the DB — we look at what the LLM was handed.

**Failure paths get tested too.** `test_partial_reply_is_persisted_when_llm_raises` uses a `FlakyLLM` that yields two tokens then throws; the test asserts (a) an SSE `event: error` reaches the client, and (b) the two tokens are persisted as the assistant message. This is the same code path a real Ollama/Anthropic timeout would hit.

## Project structure

```
app/
  main.py         # FastAPI routes: GET /, GET /history, POST /chat
  llm.py          # Provider Protocol + Anthropic, Ollama, FakeLLM
  db.py           # SQLAlchemy engine, ChatSession + Message models
  repository.py   # get_history, save_message
  schemas.py      # ChatRequest, MessageOut (Pydantic)
frontend/
  index.html      # Single-file UI (HTML + CSS + JS, no build step)
tests/
  test_repository.py
  test_llm.py
  test_chat.py
  conftest.py     # DB engine, session_factory, fake_llm, ASGI client fixtures
Dockerfile        # Multi-stage, python:3.11-slim, runs as non-root
docker-compose.yml
```

## Out of scope (intentionally)

No auth, no rate limiting, no user accounts, no observability stack, no context-window management, no Alembic (schema is small and `Base.metadata.create_all()` at startup is sufficient). If the app grew past assessment scope, the natural next moves would be context windowing in `/chat`, migrations for the schema, and structured logging.
