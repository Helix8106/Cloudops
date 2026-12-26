import os
import time
from pathlib import Path

import db
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
TOKEN = os.environ.get("CLOUDOPS_TOKEN", "")
COOKIE = "cloudops_session"

if not TOKEN:
    raise RuntimeError("CLOUDOPS_TOKEN is not set before starting the hub")

app = FastAPI()
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
servers = db.load_latest()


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


@app.post("/metrics")
def receive(data: dict, authorization: str = Header(default="")):
    if authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid agent token")
    data["last_seen"] = time.monotonic()
    servers[data["server"]] = data
    db.save(data)
    return {"ok": True}


@app.get("/servers")
def list_servers(user: str = Depends(require_user)):
    now = time.monotonic()
    result = {}
    for name, data in servers.items():
        age = now - data["last_seen"]
        result[name] = {**data, "online": age < 15, "seconds_ago": int(age)}
    return result


@app.get("/history/{server}")
def server_history(server: str, user: str = Depends(require_user)):
    return db.history(server)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def dashboard():
    return FileResponse(FRONTEND / "index.html")