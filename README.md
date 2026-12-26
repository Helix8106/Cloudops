# CloudOps

A self-hosted server monitoring dashboard. A small agent sends each machine's stats to a central hub, which you view in the browser.

## Features

- CPU, RAM, disk and network usage
- Server sidebar with online status and a detail page for the selected server
- Online / offline status and last seen time
- CPU, RAM, disk and network graphs for the last 10 minutes, 24 hours or 30 days
- Readings saved in SQLite (raw 24 h, then 1-minute averages for 30 days)
- Agent token required to send metrics
- Login with username and password for the dashboard
- Invalid metric payloads are rejected
- Alerts for high CPU/RAM/disk and offline servers (shown in the dashboard, optional Telegram)

## Structure

```
agent/           collects stats and sends them to the hub
backend/         API, alerts, SQLite storage and user creation script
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

## Alerts

Default limits: CPU 90%, RAM 90%, disk 85%, offline after 30 s. CPU/RAM/disk alerts open after 2 readings above the limit and close when readings drop back below it. Override with `CLOUDOPS_CPU_ALERT`, `CLOUDOPS_RAM_ALERT`, `CLOUDOPS_DISK_ALERT`, `CLOUDOPS_OFFLINE_ALERT` in the hub terminal.

Optional Telegram notifications (set both in the hub terminal before starting it):

```powershell
$env:CLOUDOPS_TELEGRAM_TOKEN = "bot-token"
$env:CLOUDOPS_TELEGRAM_CHAT_ID = "chat-id"
```

## Current limits

- The hub listens on localhost only; add HTTPS and a private network such as Tailscale before remote access
- One shared agent token for all agents (per-server tokens later)

## Planned

- Email alerts
- Read-only audits: OS updates, firewall, services, Docker, logs
- Controlled actions with allowlists and an audit log
- AI assistant with approve-before-run
- Desktop app (Tauri)
