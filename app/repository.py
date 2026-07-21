"""Data access for chat sessions and messages."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import ChatSession, Message


def get_history(db: Session, session_id: str) -> list[Message]:
    """Return all messages for a session in chronological order."""
    stmt = (
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.timestamp, Message.id)
    )
    return list(db.scalars(stmt))


def save_message(db: Session, session_id: str, role: str, content: str) -> Message:
    """Persist a message, creating the session row on first use."""
    if db.get(ChatSession, session_id) is None:
        db.add(ChatSession(id=session_id))
        db.flush()

    msg = Message(session_id=session_id, role=role, content=content)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg
