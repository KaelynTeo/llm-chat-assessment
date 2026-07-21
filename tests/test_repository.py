from datetime import datetime

from app.db import ChatSession, Message
from app.repository import get_history, save_message


def test_get_history_unknown_session_returns_empty(db_session):
    assert get_history(db_session, "does-not-exist") == []


def test_save_message_persists_row(db_session):
    msg = save_message(db_session, "s1", "user", "hello")

    assert msg.id is not None
    assert msg.session_id == "s1"
    assert msg.role == "user"
    assert msg.content == "hello"
    assert isinstance(msg.timestamp, datetime)


def test_save_message_auto_creates_session(db_session):
    save_message(db_session, "s1", "user", "hi")

    assert db_session.get(ChatSession, "s1") is not None


def test_get_history_returns_messages_in_chronological_order(db_session):
    save_message(db_session, "s1", "user", "one")
    save_message(db_session, "s1", "assistant", "two")
    save_message(db_session, "s1", "user", "three")

    history = get_history(db_session, "s1")

    assert [(m.role, m.content) for m in history] == [
        ("user", "one"),
        ("assistant", "two"),
        ("user", "three"),
    ]


def test_get_history_is_isolated_per_session(db_session):
    save_message(db_session, "s1", "user", "for s1")
    save_message(db_session, "s2", "user", "for s2")

    assert [m.content for m in get_history(db_session, "s1")] == ["for s1"]
    assert [m.content for m in get_history(db_session, "s2")] == ["for s2"]


def test_message_query_survives_reload(db_session):
    """History reflects committed state, not just the in-memory session."""
    save_message(db_session, "s1", "user", "persisted")
    db_session.expire_all()

    history = get_history(db_session, "s1")
    assert len(history) == 1
    assert history[0].content == "persisted"
