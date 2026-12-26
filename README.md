# CloudOps

A self-hosted server monitoring dashboard. A small agent sends each machine's stats to a central hub, which you view in the browser.

## Features

- CPU, RAM, disk and network usage
- Real-time dashboard updates over server-sent events (no page reload)
- Server sidebar with online status and a detail page for the selected server
- Online / offline status and last seen time
- CPU, RAM, disk and network graphs for the last 10 minutes, 24 hours or 30 days
- Readings saved in SQLite (raw 24 h, then 1-minute averages for 30 days)
- Agent token required to send metrics and audits
- Login with username and password for the dashboard
- Invalid metric payloads are rejected
- Alerts for high CPU/RAM/disk and offline servers (shown in the dashboard, optional Telegram)
- Read-only server audit tab: OS updates, firewall, services, Docker and recent errors

## Structure

```
agent/           collects stats and read-only audits and sends them to the hub
backend/         API, alerts, audit storage, SQLite and user creation script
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

## Real-time updates

The agent sends metrics every 2 seconds by default; change this with `CLOUDOPS_INTERVAL` (seconds, 1–60) in the agent terminal. The hub pushes each reading to open dashboards through `GET /events` (server-sent events), so the selected server's values, meters, live 10-minute charts, alert banners and online/offline status update as data arrives. The **Live** pill shows whether the stream is connected.

If the stream drops, the browser reconnects automatically and resyncs from `/servers` and `/alerts`. The dashboard also rechecks periodically as a fallback.

## Alerts

Default limits: CPU 90%, RAM 90%, disk 85%, offline after 30 s. CPU/RAM/disk alerts open after 2 readings above the limit and close when readings drop back below it. Override with `CLOUDOPS_CPU_ALERT`, `CLOUDOPS_RAM_ALERT`, `CLOUDOPS_DISK_ALERT`, `CLOUDOPS_OFFLINE_ALERT` in the hub terminal.

Optional Telegram notifications (set both in the hub terminal before starting it):

```powershell
$env:CLOUDOPS_TELEGRAM_TOKEN = "bot-token"
$env:CLOUDOPS_TELEGRAM_CHAT_ID = "chat-id"
```

## Read-only audits

Open a server and switch to the **Audit** tab. The agent collects these checks in the background without changing anything on the server and sends them every 2 minutes:

- System details and uptime
- Available OS updates (apt, dnf/yum, zypper, pacman or apk on Linux; winget on Windows)
- Firewall status (ufw, firewalld, nftables on Linux; Windows Firewall profiles)
- Running services and failed services (systemd on Linux; Windows services)
- Docker containers and their state (if Docker is installed)
- Recent system errors (journalctl/syslog on Linux; Windows System event log)

Missing tools or sections that need more permissions show as unavailable or unknown. Change the audit interval with `CLOUDOPS_AUDIT_INTERVAL` (seconds, minimum 30) in the agent terminal. The audit URL is derived from `CLOUDOPS_HUB_URL` automatically; override it with `CLOUDOPS_AUDIT_URL` if needed.

## Current limits

- The hub listens on localhost only; add HTTPS and a private network such as Tailscale before remote access
- One shared agent token for all agents (per-server tokens later)

## Planned

- Email alerts
- Controlled actions with allowlists and an audit log
- AI assistant with approve-before-run
- Desktop app (Tauri)
