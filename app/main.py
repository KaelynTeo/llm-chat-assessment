"""FastAPI app: POST /chat streams an LLM reply over SSE and persists the turn."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from sse_starlette import EventSourceResponse

from app.db import SessionLocal, init_db
from app.llm import LLMProvider, get_provider
from app.repository import get_history, save_message
from app.schemas import ChatRequest, MessageOut

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(lifespan=lifespan)
app.mount("/vendor", StaticFiles(directory=FRONTEND_DIR / "vendor"), name="vendor")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/history", response_model=list[MessageOut])
def history(session_id: str = "default", db: Session = Depends(get_db)):
    return get_history(db, session_id)


@app.post("/chat")
async def chat(
    body: ChatRequest,
    db: Session = Depends(get_db),
    provider: LLMProvider = Depends(get_provider),
) -> EventSourceResponse:
    save_message(db, body.session_id, "user", body.message)
    history = get_history(db, body.session_id)
    messages = [{"role": m.role, "content": m.content} for m in history]

    async def event_stream():
        accumulated: list[str] = []
        try:
            async for token in provider.stream_completion(messages):
                accumulated.append(token)
                yield {"data": token}
            yield {"event": "done", "data": ""}
        except asyncio.CancelledError:
            # Client disconnected — let the finally persist what we have, then re-raise.
            raise
        except Exception:
            logger.exception("LLM streaming error")
            yield {"event": "error", "data": "internal error"}
        finally:
            if accumulated:
                save_message(db, body.session_id, "assistant", "".join(accumulated))

    return EventSourceResponse(event_stream())
