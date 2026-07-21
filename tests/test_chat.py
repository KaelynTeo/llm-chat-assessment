from httpx import ASGITransport, AsyncClient

from app.llm import get_provider
from app.main import app, get_db
from app.repository import get_history


def _parse_sse(body: str) -> list[dict[str, str]]:
    """Minimal SSE parser: returns a list of {event, data} dicts."""
    events: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in body.splitlines():
        if line == "":
            if current:
                events.append(current)
                current = {}
            continue
        key, _, value = line.partition(":")
        events_value = value[1:] if value.startswith(" ") else value
        current[key] = current.get(key, "") + events_value
    if current:
        events.append(current)
    return events


async def test_response_is_sse_content_type(client):
    async with client.stream("POST", "/chat", json={"message": "hi"}) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        async for _ in response.aiter_bytes():
            pass


async def test_stream_arrives_as_multiple_frames_not_one_blob(client):
    async with client.stream("POST", "/chat", json={"message": "hi"}) as response:
        body = ""
        async for chunk in response.aiter_text():
            body += chunk

    events = _parse_sse(body)
    token_events = [e for e in events if e.get("event") != "done" and e.get("data")]

    # FakeLLM emits 4 tokens; each token → its own SSE frame.
    assert len(token_events) == 4
    assert [e["data"] for e in token_events] == ["Hello", ", ", "world", "!"]

    # Terminal "done" event was emitted.
    assert any(e.get("event") == "done" for e in events)


async def test_second_turn_includes_first_turn_history(client, fake_llm):
    """Proves persistence: the LLM sees prior turns on the second request."""
    async with client.stream("POST", "/chat", json={"message": "first"}) as r1:
        async for _ in r1.aiter_bytes():
            pass

    async with client.stream("POST", "/chat", json={"message": "second"}) as r2:
        async for _ in r2.aiter_bytes():
            pass

    assert len(fake_llm.calls) == 2

    # First call: just the user's opening turn.
    assert fake_llm.calls[0] == [{"role": "user", "content": "first"}]

    # Second call: opener + persisted assistant reply + new user turn.
    assert fake_llm.calls[1] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "Hello, world!"},
        {"role": "user", "content": "second"},
    ]


async def test_history_is_persisted_across_requests(client, session_factory):
    async with client.stream("POST", "/chat", json={"message": "hi"}) as r:
        async for _ in r.aiter_bytes():
            pass

    session = session_factory()
    try:
        history = get_history(session, "default")
    finally:
        session.close()

    assert [(m.role, m.content) for m in history] == [
        ("user", "hi"),
        ("assistant", "Hello, world!"),
    ]


async def test_rejects_empty_message(client):
    response = await client.post("/chat", json={"message": ""})
    assert response.status_code == 422


async def test_rejects_whitespace_only_message(client):
    response = await client.post("/chat", json={"message": "   "})
    assert response.status_code == 422


async def test_rejects_missing_message(client):
    response = await client.post("/chat", json={})
    assert response.status_code == 422


async def test_custom_session_id_is_isolated(client, session_factory):
    async with client.stream("POST", "/chat", json={"session_id": "s1", "message": "for s1"}) as r:
        async for _ in r.aiter_bytes():
            pass
    async with client.stream("POST", "/chat", json={"session_id": "s2", "message": "for s2"}) as r:
        async for _ in r.aiter_bytes():
            pass

    session = session_factory()
    try:
        s1 = get_history(session, "s1")
        s2 = get_history(session, "s2")
        default = get_history(session, "default")
    finally:
        session.close()

    assert [m.content for m in s1] == ["for s1", "Hello, world!"]
    assert [m.content for m in s2] == ["for s2", "Hello, world!"]
    assert default == []


async def test_index_serves_html(client):
    response = await client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text.lower()
    assert "<!doctype html>" in body
    assert 'id="messages"' in body
    assert 'id="input"' in body


async def test_history_is_empty_for_new_session(client):
    response = await client.get("/history")
    assert response.status_code == 200
    assert response.json() == []


async def test_history_returns_persisted_turns(client):
    async with client.stream("POST", "/chat", json={"message": "hi"}) as r:
        async for _ in r.aiter_bytes():
            pass

    response = await client.get("/history")
    assert response.status_code == 200
    messages = response.json()

    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == "hi"
    assert messages[1]["role"] == "assistant"
    assert messages[1]["content"] == "Hello, world!"
    assert "timestamp" in messages[0]


async def test_history_respects_session_id_query_param(client):
    async with client.stream("POST", "/chat", json={"session_id": "s1", "message": "for s1"}) as r:
        async for _ in r.aiter_bytes():
            pass

    default_res = await client.get("/history")
    s1_res = await client.get("/history", params={"session_id": "s1"})

    assert default_res.json() == []
    s1_messages = s1_res.json()
    assert [m["content"] for m in s1_messages] == ["for s1", "Hello, world!"]


async def test_partial_reply_is_persisted_when_llm_raises(session_factory):
    """If the LLM raises mid-stream, whatever tokens were emitted so far land in the DB."""

    class FlakyLLM:
        async def stream_completion(self, messages):
            yield "partial "
            yield "reply"
            raise RuntimeError("boom")

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_provider] = lambda: FlakyLLM()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            async with ac.stream("POST", "/chat", json={"message": "hi"}) as response:
                body = ""
                async for chunk in response.aiter_text():
                    body += chunk
    finally:
        app.dependency_overrides.clear()

    events = _parse_sse(body)
    assert any(e.get("event") == "error" for e in events)

    session = session_factory()
    try:
        history = get_history(session, "default")
    finally:
        session.close()

    assert [(m.role, m.content) for m in history] == [
        ("user", "hi"),
        ("assistant", "partial reply"),
    ]
