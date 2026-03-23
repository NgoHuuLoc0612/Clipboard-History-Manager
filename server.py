"""
Clipboard History Manager — FastAPI Server
Run:  uvicorn server:app --reload --port 8765
"""

import asyncio
import json
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import database as db
from clipboard_monitor import monitor

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("server")

# ── WebSocket Hub ─────────────────────────────────────────────────────────────

class ConnectionHub:
    def __init__(self):
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._clients.add(ws)
        logger.info(f"WS connected. Total={len(self._clients)}")

    def disconnect(self, ws: WebSocket):
        self._clients.discard(ws)
        logger.info(f"WS disconnected. Total={len(self._clients)}")

    async def broadcast(self, event: str, data: dict):
        if not self._clients:
            return
        message = json.dumps({"event": event, "data": data, "ts": time.time()})
        dead = set()
        for ws in list(self._clients):
            try:
                await ws.send_text(message)
            except Exception:
                dead.add(ws)
        for ws in dead:
            self.disconnect(ws)

    @property
    def count(self) -> int:
        return len(self._clients)


hub = ConnectionHub()


# ── Clipboard callback ────────────────────────────────────────────────────────

async def on_new_clip(content: str, source_app: Optional[str]):
    clip = db.add_clip(content, source_app)
    if clip:
        await hub.broadcast("clip_added", clip)
        stats = db.get_stats()
        await hub.broadcast("stats_update", stats)


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    monitor.add_callback(on_new_clip)
    task = asyncio.create_task(monitor.start())
    logger.info("Application started")
    yield
    await monitor.stop()
    task.cancel()
    logger.info("Application shutdown")


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Clipboard History Manager",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve frontend
FRONTEND = Path(__file__).parent / "index.html"


@app.get("/", include_in_schema=False)
async def root():
    return FileResponse(FRONTEND)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    from fastapi.responses import Response
    return Response(status_code=204)


# ── REST API ──────────────────────────────────────────────────────────────────

class ClipUpdate(BaseModel):
    pinned: Optional[bool] = None
    favorite: Optional[bool] = None
    tags: Optional[list[str]] = None
    content: Optional[str] = None


class SettingsUpdate(BaseModel):
    max_history: Optional[str] = None
    dedup_enabled: Optional[str] = None
    auto_categorize: Optional[str] = None
    retention_days: Optional[str] = None


class ManualClipIn(BaseModel):
    content: str = Field(..., min_length=1)
    source_app: Optional[str] = "manual"


@app.get("/api/clips")
async def list_clips(
    search: str = Query(""),
    type: str = Query(""),
    pinned_only: bool = Query(False),
    favorites_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    clips = db.get_clips(search, type, pinned_only, favorites_only, limit, offset)
    total = len(db.get_clips(search, type, pinned_only, favorites_only, 99999, 0))
    return {"items": clips, "total": total, "limit": limit, "offset": offset}


@app.get("/api/clips/{clip_id}")
async def get_clip(clip_id: int):
    clip = db.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Clip not found")
    await hub.broadcast("clip_accessed", {"id": clip_id})
    return clip


@app.post("/api/clips", status_code=201)
async def create_clip(body: ManualClipIn):
    clip = db.add_clip(body.content, body.source_app)
    if not clip:
        raise HTTPException(400, "Empty or duplicate content")
    await hub.broadcast("clip_added", clip)
    await hub.broadcast("stats_update", db.get_stats())
    return clip


@app.patch("/api/clips/{clip_id}")
async def patch_clip(clip_id: int, body: ClipUpdate):
    fields = {}
    if body.pinned is not None: fields["pinned"] = int(body.pinned)
    if body.favorite is not None: fields["favorite"] = int(body.favorite)
    if body.tags is not None: fields["tags"] = json.dumps(body.tags)
    if body.content is not None: fields["content"] = body.content

    clip = db.update_clip(clip_id, **fields)
    if not clip:
        raise HTTPException(404, "Clip not found")
    await hub.broadcast("clip_updated", clip)
    return clip


@app.delete("/api/clips/{clip_id}", status_code=204)
async def delete_clip(clip_id: int):
    if not db.delete_clip(clip_id):
        raise HTTPException(404, "Clip not found")
    await hub.broadcast("clip_deleted", {"id": clip_id})
    await hub.broadcast("stats_update", db.get_stats())


@app.delete("/api/clips", status_code=200)
async def bulk_delete(ids: list[int] = Query(None), clear_all: bool = Query(False),
                      keep_pinned: bool = Query(True)):
    if clear_all:
        count = db.clear_history(keep_pinned)
    elif ids:
        count = db.delete_clips(ids)
    else:
        return {"deleted": 0}
    await hub.broadcast("bulk_deleted", {"count": count})
    await hub.broadcast("stats_update", db.get_stats())
    return {"deleted": count}


@app.get("/api/stats")
async def get_stats():
    return db.get_stats()


@app.get("/api/settings")
async def get_settings():
    return db.get_all_settings()


@app.patch("/api/settings")
async def update_settings(body: SettingsUpdate):
    updates = body.model_dump(exclude_none=True)
    for k, v in updates.items():
        db.set_setting(k, str(v))
    await hub.broadcast("settings_changed", updates)
    return db.get_all_settings()


@app.get("/api/monitor/status")
async def monitor_status():
    return {
        "running": monitor.is_running,
        "stats": monitor.stats,
        "ws_clients": hub.count,
    }


@app.post("/api/monitor/toggle")
async def toggle_monitor():
    if monitor.is_running:
        await monitor.stop()
    else:
        asyncio.create_task(monitor.start())
    return {"running": monitor.is_running}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await hub.connect(ws)
    # Send initial state
    try:
        await ws.send_text(json.dumps({
            "event": "init",
            "data": {
                "clips": db.get_clips(limit=50),
                "stats": db.get_stats(),
                "settings": db.get_all_settings(),
                "monitor_running": monitor.is_running,
            },
            "ts": time.time(),
        }))
    except Exception:
        pass

    try:
        while True:
            # Keep alive / handle client messages
            try:
                msg = await asyncio.wait_for(ws.receive_text(), timeout=30)
                data = json.loads(msg)
                event = data.get("event")
                if event == "ping":
                    await ws.send_text(json.dumps({"event": "pong", "ts": time.time()}))
                elif event == "request_stats":
                    await ws.send_text(json.dumps({
                        "event": "stats_update",
                        "data": db.get_stats(),
                        "ts": time.time()
                    }))
            except asyncio.TimeoutError:
                # Send heartbeat
                try:
                    await ws.send_text(json.dumps({"event": "heartbeat", "ts": time.time()}))
                except Exception:
                    break
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(ws)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8765, reload=True, log_level="info")
