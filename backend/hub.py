import asyncio
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import alerts
import db
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
TOKEN = os.environ.get("CLOUDOPS_TOKEN", "")
COOKIE = "cloudops_session"

if not TOKEN:
    raise RuntimeError("CLOUDOPS_TOKEN is not set before starting the hub")

log = logging.getLogger("cloudops")
servers = db.load_latest()

_loop = None
_subscribers = set()


def broadcast(event):
    """Send an event to every connected /events stream from any thread."""
    loop = _loop
    if loop is None or loop.is_closed():
        return
    payload = json.dumps(event, separators=(",", ":"))

    def push():
        for queue in list(_subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    try:
        loop.call_soon_threadsafe(push)
    except RuntimeError:
        pass


def servers_view():
    now = time.time()
    result = {}
    for name, data in servers.items():
        age = max(0.0, now - data["saved_at"])
        result[name] = {
            **{k: v for k, v in data.items() if k != "saved_at"},
            "online": age < 15,
            "seconds_ago": int(age),
        }
    return result


def alerts_view():
    return {"active": db.active_alerts(), "recent": db.recent_alerts(50)}


def broadcast_alerts():
    broadcast({"type": "alerts", "data": alerts_view()})


@asynccontextmanager
async def lifespan(app):
    global _loop
    _loop = asyncio.get_running_loop()
    alerts.start_offline_monitor(lambda: servers, broadcast_alerts)
    try:
        yield
    finally:
        _loop = None


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


def require_user(session: str = Cookie(default="", alias=COOKIE)) -> str:
    username = db.get_session(session) if session else None
    if not username:
        raise HTTPException(status_code=401, detail="Not logged in")
    return username


@app.post("/api/v1/auth/login")
def login(data: dict, response: Response):
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not db.verify_user(username, password):
        raise HTTPException(status_code=401, detail="Wrong username or password")
    token = db.create_session(username)
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        max_age=db.SESSION_DAYS * 86400, path="/")
    return {"ok": True, "username": username}


@app.post("/api/v1/auth/logout")
def logout(response: Response, session: str = Cookie(default="", alias=COOKIE)):
    if session:
        db.delete_session(session)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.get("/api/v1/auth/me")
def me(user: str = Depends(require_user)):
    return {"username": user}


class Metric(BaseModel):
    server: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    cpu: float = Field(ge=0, le=100)
    ram: float = Field(ge=0, le=100)
    disk: float = Field(ge=0, le=100)
    net_in: float = Field(ge=0)
    net_out: float = Field(ge=0)


def require_agent(authorization: str = Header(default="")) -> None:
    if not secrets.compare_digest(authorization, f"Bearer {TOKEN}"):
        raise HTTPException(status_code=401, detail="Invalid agent token")


@app.post("/metrics")
def receive(data: Metric, _: None = Depends(require_agent)):
    payload = data.model_dump()
    saved_at = db.save(payload)
    servers[payload["server"]] = {**payload, "saved_at": saved_at}
    broadcast({
        "type": "metrics",
        "server": payload["server"],
        "saved_at": saved_at,
        "data": {**payload, "online": True, "seconds_ago": 0},
    })
    try:
        if alerts.evaluate_metric(payload["server"], payload, saved_at):
            broadcast_alerts()
    except Exception:
        log.exception("Alert evaluation failed")
    return {"ok": True}


class Audit(BaseModel):
    server: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    collected_at: float | None = Field(default=None, ge=0)
    os: dict[str, Any] = Field(default_factory=dict)
    updates: dict[str, Any] = Field(default_factory=dict)
    firewall: dict[str, Any] = Field(default_factory=dict)
    services: dict[str, Any] = Field(default_factory=dict)
    docker: dict[str, Any] = Field(default_factory=dict)
    logs: dict[str, Any] = Field(default_factory=dict)


@app.post("/audit")
def receive_audit(data: Audit, _: None = Depends(require_agent)):
    payload = data.model_dump()
    server = payload.pop("server")
    collected_at = payload.pop("collected_at") or time.time()
    try:
        db.save_audit(server, collected_at, payload)
    except ValueError:
        raise HTTPException(status_code=413, detail="Audit payload too large")
    return {"ok": True}


@app.get("/audit/{server}")
def server_audit(server: str, user: str = Depends(require_user)):
    saved = db.get_audit(server)
    if saved is None:
        raise HTTPException(status_code=404, detail="No audit yet")
    return saved


@app.get("/servers")
def list_servers(user: str = Depends(require_user)):
    return servers_view()


@app.get("/events")
async def events(user: str = Depends(require_user)):
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)

    async def stream():
        started = time.monotonic()
        _subscribers.add(queue)
        try:
            yield "retry: 3000\n\n"
            snapshot = {"type": "snapshot", "servers": servers_view(), "alerts": alerts_view()}
            yield f"data: {json.dumps(snapshot, separators=(',', ':'))}\n\n"
            while True:
                if time.monotonic() - started > 1800:
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                except (asyncio.TimeoutError, TimeoutError):
                    yield ": ping\n\n"
                    continue
                yield f"data: {payload}\n\n"
        finally:
            _subscribers.discard(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/history/{server}")
def server_history(server: str, range_: str = Query(default="10m", alias="range"),
                   user: str = Depends(require_user)):
    if range_ not in db.RANGES:
        raise HTTPException(status_code=422, detail="Unknown range; use 10m, 24h or 30d")
    return db.history(server, range_)


@app.get("/alerts")
def list_alerts(user: str = Depends(require_user)):
    return alerts_view()


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def dashboard():
    return FileResponse(FRONTEND / "index.html")