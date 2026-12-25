# CloudOps

A self-hosted server monitoring dashboard. A small agent sends each machine's stats to a central hub, which you view in the browser.

## Features

- CPU, RAM, disk and network usage
- Online / offline status and last seen time
- CPU and RAM graphs for the last 10 minutes
- Readings saved in SQLite

## Structure

```
agent/      collects stats and sends them to the hub
backend/    API and SQLite storage
frontend/   dashboard (HTML, CSS, JavaScript)
```

## Run on Windows

Install Python, then run these from the project folder:

```powershell
python -m pip install -r backend/requirements.txt -r agent/requirements.txt
python -m uvicorn hub:app --app-dir backend
```

In a second terminal:

```powershell
python agent/agent.py
```

Open http://127.0.0.1:8000

## Current limits

- No login or agent tokens yet, so keep the hub local
- Old readings are not deleted automatically

## Planned

- Phone access and alerts
- Docker monitoring and logs
- Firewall control and software updates
- Desktop and Android apps
