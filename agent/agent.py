import os, socket, time
import psutil, requests

HUB_URL = os.environ.get("CLOUDOPS_HUB_URL", "http://127.0.0.1:8000/metrics")
TOKEN = os.environ.get("CLOUDOPS_TOKEN", "")

if not TOKEN:
    raise SystemExit("CLOUDOPS_TOKEN is not set before starting the agent")


def net_bytes():
    cards = psutil.net_io_counters(pernic=True)
    real = [c for name, c in cards.items()
            if name != "lo" and not name.startswith("Loopback")]
    return sum(c.bytes_recv for c in real), sum(c.bytes_sent for c in real)


headers = {"Authorization": f"Bearer {TOKEN}"}

while True:
    in1, out1 = net_bytes()
    cpu = psutil.cpu_percent(interval=1)
    in2, out2 = net_bytes()

    data = {
        "server": socket.gethostname(),
        "cpu": cpu,
        "ram": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage("/").percent,
        "net_in": round((in2 - in1) / 1024, 1),
        "net_out": round((out2 - out1) / 1024, 1),
    }
    try:
        requests.post(HUB_URL, json=data, headers=headers, timeout=5).raise_for_status()
        print("Sent:", data)
    except requests.RequestException as e:
        print("Hub not reachable or rejected:", e)
    time.sleep(4)