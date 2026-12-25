import time
from pathlib import Path
import db
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI()
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
servers = db.load_latest()


@app.post("/metrics")
def receive(data: dict):
    data["last_seen"] = time.monotonic()
    servers[data["server"]] = data
    db.save(data)
    return {"ok": True}


@app.get("/servers")
def list_servers():
    now = time.monotonic()
    result = {}
    for name, data in servers.items():
        age = now - data["last_seen"]
        result[name] = {**data, "online": age < 15, "seconds_ago": int(age)}
    return result


@app.get("/history/{server}")
def server_history(server: str):
    return db.history(server)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def dashboard():
    return FileResponse(FRONTEND / "index.html")
