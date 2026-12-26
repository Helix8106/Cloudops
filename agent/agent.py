import os
import socket
import threading
import time

import psutil
import requests

import audit

HUB_URL = os.environ.get("CLOUDOPS_HUB_URL", "http://127.0.0.1:8000/metrics")
TOKEN = os.environ.get("CLOUDOPS_TOKEN", "")


def _interval():
    raw = os.environ.get("CLOUDOPS_INTERVAL", "2")
    try:
        return min(60.0, max(1.0, float(raw)))
    except (TypeError, ValueError):
        return 2.0


INTERVAL = _interval()


def _audit_url(hub_url):
    base = hub_url.rstrip("/")
    if base.endswith("/metrics"):
        return base[:-len("/metrics")] + "/audit"
    return base + "/audit"


def _audit_interval():
    raw = os.environ.get("CLOUDOPS_AUDIT_INTERVAL", "120")
    try:
        return max(30, int(float(raw)))
    except (TypeError, ValueError):
        return 120


AUDIT_URL = os.environ.get("CLOUDOPS_AUDIT_URL") or _audit_url(HUB_URL)
AUDIT_INTERVAL = _audit_interval()

if not TOKEN:
    raise SystemExit("CLOUDOPS_TOKEN is not set before starting the agent")


def net_bytes():
    cards = psutil.net_io_counters(pernic=True)
    real = [c for name, c in cards.items()
            if name != "lo" and not name.startswith("Loopback")]
    return sum(c.bytes_recv for c in real), sum(c.bytes_sent for c in real)


headers = {"Authorization": f"Bearer {TOKEN}"}


def audit_loop():
    while True:
        try:
            payload = audit.collect()
            requests.post(AUDIT_URL, json=payload, headers=headers, timeout=15).raise_for_status()
            print("Sent audit:", payload.get("server"))
        except Exception as exc:
            print("Audit failed:", exc)
        time.sleep(AUDIT_INTERVAL)


threading.Thread(target=audit_loop, name="cloudops-audit", daemon=True).start()

psutil.cpu_percent(interval=None)  # prime the CPU counter
last_in, last_out = net_bytes()
last_time = time.monotonic()

while True:
    time.sleep(INTERVAL)
    now = time.monotonic()
    elapsed = max(now - last_time, 0.001)
    cpu = psutil.cpu_percent(interval=None)
    cur_in, cur_out = net_bytes()

    data = {
        "server": socket.gethostname(),
        "cpu": cpu,
        "ram": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage("/").percent,
        "net_in": round(max(0, cur_in - last_in) / 1024 / elapsed, 1),
        "net_out": round(max(0, cur_out - last_out) / 1024 / elapsed, 1),
    }
    last_in, last_out, last_time = cur_in, cur_out, now

    try:
        requests.post(HUB_URL, json=data, headers=headers, timeout=5).raise_for_status()
        print("Sent:", data)
    except requests.RequestException as e:
        print("Hub not reachable or rejected:", e)
