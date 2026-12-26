# CloudOps

A self-hosted server monitoring dashboard. A small agent sends each machine's stats to a central hub, which you view in the browser.

## Features

- CPU, RAM, disk and network usage
- Online / offline status and last seen time
- CPU, RAM, disk and network graphs for the last 10 minutes, 24 hours or 30 days
- Readings saved in SQLite (raw 24 h, then 1-minute averages for 30 days)
- Agent token required to send metrics
- Login with username and password for the dashboard
- Invalid metric payloads are rejected

## Structure

```
agent/           collects stats and sends them to the hub
backend/         API, SQLite storage and user creation script
frontend/        dashboard (HTML, CSS, JavaScript)
```

## Run on Windows

Install Python, then run these from the project folder:

```powershell
python -m pip install -r backend/requirements.txt -r agent/requirements.txt
```

Create an agent token (run once, keep it somewhere safe):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Create a dashboard login (run once per user):

```powershell
python backend/create_user.py admin
```

Start the hub in one terminal (replace with your token):

```powershell
$env:CLOUDOPS_TOKEN = "your-agent-token"
python -m uvicorn hub:app --app-dir backend
```

Start the agent in a second terminal (use the same token):

```powershell
$env:CLOUDOPS_TOKEN = "your-agent-token"
python agent/agent.py
```

Open http://127.0.0.1:8000 and log in.

To send to a hub on another machine, set `CLOUDOPS_HUB_URL` in the agent terminal (default is `http://127.0.0.1:8000/metrics`).

## Current limits

- The hub listens on localhost only; add HTTPS and a private network such as Tailscale before remote access
- One shared agent token for all agents (per-server tokens later)

## Planned

- Server detail pages and a richer dashboard UI
- Alerts (email / Telegram)
- Read-only audits: OS updates, firewall, services, Docker, logs
- Controlled actions with allowlists and an audit log
- AI assistant with approve-before-run
- Desktop app (Tauri)
