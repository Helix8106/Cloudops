import os
import socket
import time

import psutil
import requests

HUB_URL = os.environ.get("CLOUDOPS_HUB_URL", "http://127.0.0.1:8000/metrics")
TOKEN = os.environ.get("CLOUDOPS_TOKEN", "")
INTERVAL = 5

if not TOKEN:
    raise SystemExit("CLOUDOPS_TOKEN is not set before starting the agent")


def net_bytes():
    cards = psutil.net_io_counters(pernic=True)
    real = [c for name, c in cards.items()
            if name != "lo" and not name.startswith("Loopback")]
    return sum(c.bytes_recv for c in real), sum(c.bytes_sent for c in real)


headers = {"Authorization": f"Bearer {TOKEN}"}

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
