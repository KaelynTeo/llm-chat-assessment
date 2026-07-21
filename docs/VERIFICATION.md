# Verification Log

Raw stdout from verification runs. If the ask is *"how do you know it works"*, this is the direct evidence — not re-narration.

Redaction: `[REDACTED]` replaces content that echoes the Anthropic API key. Everything else is verbatim.

Ran against tag `v1.0-submission` (commit `0f47e62`).

---

## 1. Test suite — 33 passing (unit + endpoint + streaming, no network)

`pytest -v` against the local checkout. LLM is mocked (FakeLLM); SQLite is a fresh file per test.

```
============================= test session starts ==============================
platform darwin -- Python 3.11.15, pytest-9.1.1, pluggy-1.6.0
rootdir: /Users/kaelynteo/llm-chat-assessment
configfile: pytest.ini
testpaths: tests
plugins: asyncio-1.4.0, anyio-4.14.2
asyncio: mode=Mode.AUTO
collecting ... collected 33 items

tests/test_chat.py::test_response_is_sse_content_type PASSED             [  3%]
tests/test_chat.py::test_stream_arrives_as_multiple_frames_not_one_blob PASSED [  6%]
tests/test_chat.py::test_second_turn_includes_first_turn_history PASSED  [  9%]
tests/test_chat.py::test_history_is_persisted_across_requests PASSED     [ 12%]
tests/test_chat.py::test_rejects_empty_message PASSED                    [ 15%]
tests/test_chat.py::test_rejects_whitespace_only_message PASSED          [ 18%]
tests/test_chat.py::test_rejects_missing_message PASSED                  [ 21%]
tests/test_chat.py::test_custom_session_id_is_isolated PASSED            [ 24%]
tests/test_chat.py::test_index_serves_html PASSED                        [ 27%]
tests/test_chat.py::test_history_is_empty_for_new_session PASSED         [ 30%]
tests/test_chat.py::test_history_returns_persisted_turns PASSED          [ 33%]
tests/test_chat.py::test_history_respects_session_id_query_param PASSED  [ 36%]
tests/test_chat.py::test_partial_reply_is_persisted_when_llm_raises PASSED [ 39%]
tests/test_llm.py::TestFakeLLM::test_yields_default_tokens_in_order PASSED [ 42%]
tests/test_llm.py::TestFakeLLM::test_yields_custom_tokens_in_order PASSED [ 45%]
tests/test_llm.py::TestFakeLLM::test_yields_nothing_when_configured_empty PASSED [ 48%]
tests/test_llm.py::TestFakeLLM::test_ignores_messages_argument PASSED    [ 51%]
tests/test_llm.py::TestGetProvider::test_defaults_to_ollama PASSED       [ 54%]
tests/test_llm.py::TestGetProvider::test_selects_ollama PASSED           [ 57%]
tests/test_llm.py::TestGetProvider::test_selects_anthropic PASSED        [ 60%]
tests/test_llm.py::TestGetProvider::test_is_case_insensitive PASSED      [ 63%]
tests/test_llm.py::TestGetProvider::test_unknown_provider_raises PASSED  [ 66%]
tests/test_llm.py::TestSplitSystem::test_returns_none_when_no_system PASSED [ 69%]
tests/test_llm.py::TestSplitSystem::test_extracts_single_system_prompt PASSED [ 72%]
tests/test_llm.py::TestSplitSystem::test_concatenates_multiple_system_prompts PASSED [ 75%]
tests/test_llm.py::TestOllamaProviderConfig::test_reads_defaults_from_env PASSED [ 78%]
tests/test_llm.py::TestOllamaProviderConfig::test_env_overrides_defaults PASSED [ 81%]
tests/test_repository.py::test_get_history_unknown_session_returns_empty PASSED [ 84%]
tests/test_repository.py::test_save_message_persists_row PASSED          [ 87%]
tests/test_repository.py::test_save_message_auto_creates_session PASSED  [ 90%]
tests/test_repository.py::test_get_history_returns_messages_in_chronological_order PASSED [ 93%]
tests/test_repository.py::test_get_history_is_isolated_per_session PASSED [ 96%]
tests/test_repository.py::test_message_query_survives_reload PASSED      [100%]

============================== 33 passed in 0.35s ==============================
```

---

## 2. Streaming through Docker is not buffered

Container was run with a `FakeLLM` that awaits `asyncio.sleep(0.15)` between tokens. Each SSE frame received by `curl -N` on the host was prefixed with the host-side wall-clock timestamp. If Docker's port publish were buffering, all frames would arrive at the same instant at the end. They don't — successive `data:` lines are ~150 ms apart, matching the sleep.

```
=== POST /chat with curl -N (timestamped, showing incremental arrival) ===
1784610601.483  data: streaming
1784610601.490
1784610601.636  data:
1784610601.644
1784610601.794  data: through
1784610601.805
1784610601.957  data:
1784610601.972
1784610602.114  data: docker
1784610602.129
1784610602.259  data:
1784610602.269
1784610602.422  data: works
1784610602.436
1784610602.584  data: .
1784610602.599
1784610602.610  event: done
1784610602.620  data:
1784610602.628
```

---

## 3. Anthropic end-to-end — memory within one process

Fresh volume (`docker compose down -v` before `up`). Real Anthropic API. Two curls back to back on the same session, no intervening restart.

### Container config + network path

```
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY: set, length 108, prefix [REDACTED]
DNS: api.anthropic.com -> 160.79.104.10
TLS handshake: OK, negotiated TLSv1.3
```

### Turn 1 — introduce name + favorite number

```
$ curl -N -s -X POST http://localhost:8000/chat \
    -H "Content-Type: application/json" \
    -d '{"message": "My name is Kaelyn and my favorite number is 42."}'

data: Hi

data:  Kaelyn! Nice to meet you! That's a great favorite number - 42 is pretty famous

data: , especially as **"the answer to life, the universe, and everything"** from

data:  *The Hitchhiker's Guide to the Galaxy* by Douglas Adams. Is that part of why

data:  you like it, or do you have another reason?

data: 😊

event: done
data:
```

### Turn 2 — ask them back (proves history was replayed to the LLM)

```
$ curl -N -s -X POST http://localhost:8000/chat \
    -H "Content-Type: application/json" \
    -d '{"message": "What is my name and favorite number?"}'

data: Your

data:  name is **Kaelyn** and your favorite number is **42**! 😊

event: done
data:
```

The assistant naming "Kaelyn" and "42" is only possible if turn 1's user+assistant messages were persisted to SQLite by turn 1's route, and re-loaded and re-sent to the LLM by turn 2's route.

---

## 4. Anthropic end-to-end — persistence across container restart

`docker compose restart chat` kills the uvicorn process (fresh Python interpreter, empty in-memory state) but keeps the named volume. Then a third turn.

### Restart

```
$ docker compose restart chat
 Container llm-chat-assessment-chat-1 Restarting
 Container llm-chat-assessment-chat-1 Started
ready after restart
```

### Turn 3 — post-restart, still remembers

```
$ curl -N -s -X POST http://localhost:8000/chat \
    -H "Content-Type: application/json" \
    -d '{"message": "One more time — remind me what my favorite number is?"}'

data: Your

data:  favorite number is **42**! 🎉

event: done
data:
```

The only place the "42" fact could have come from is `/data/chat.db` on the mounted volume — the process that wrote it is dead, replaced by a new process that read it back.

### Final `/history` — all six rows survived, timestamps confirm the restart gap

```
$ curl -s http://localhost:8000/history | python3 -m json.tool
[
    {
        "role": "user",
        "content": "My name is Kaelyn and my favorite number is 42.",
        "timestamp": "2026-07-21T09:22:11.823558"
    },
    {
        "role": "assistant",
        "content": "Hi Kaelyn! Nice to meet you! That's a great favorite number - 42 is pretty famous, especially as **\"the answer to life, the universe, and everything\"** from *The Hitchhiker's Guide to the Galaxy* by Douglas Adams. Is that part of why you like it, or do you have another reason? 😊",
        "timestamp": "2026-07-21T09:22:15.563269"
    },
    {
        "role": "user",
        "content": "What is my name and favorite number?",
        "timestamp": "2026-07-21T09:22:15.591980"
    },
    {
        "role": "assistant",
        "content": "Your name is **Kaelyn** and your favorite number is **42**! 😊",
        "timestamp": "2026-07-21T09:22:18.368871"
    },
    {
        "role": "user",
        "content": "One more time — remind me what my favorite number is?",
        "timestamp": "2026-07-21T09:24:22.321128"
    },
    {
        "role": "assistant",
        "content": "Your favorite number is **42**! 🎉",
        "timestamp": "2026-07-21T09:24:23.806077"
    }
]
```

Row 4 (assistant, `09:22:18`) and row 5 (user, `09:24:22`) bracket the restart — ~2 minutes apart, different container process, same volume, continuous conversation.
