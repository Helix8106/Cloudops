import json
import logging
import os
import threading
import time
import urllib.request

import db

log = logging.getLogger("cloudops.alerts")


def _number_env(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


CPU_LIMIT = _number_env("CLOUDOPS_CPU_ALERT", 90)
RAM_LIMIT = _number_env("CLOUDOPS_RAM_ALERT", 90)
DISK_LIMIT = _number_env("CLOUDOPS_DISK_ALERT", 85)
OFFLINE_SECONDS = _number_env("CLOUDOPS_OFFLINE_ALERT", 30)
CHECK_INTERVAL = 5
SUSTAIN_SAMPLES = 2

TELEGRAM_TOKEN = os.environ.get("CLOUDOPS_TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("CLOUDOPS_TELEGRAM_CHAT_ID", "")

RULES = (
    ("cpu", "CPU", "warning", CPU_LIMIT, "%"),
    ("ram", "RAM", "warning", RAM_LIMIT, "%"),
    ("disk", "Disk", "warning", DISK_LIMIT, "%"),
)
TITLES = {"cpu": "CPU", "ram": "RAM", "disk": "Disk", "offline": "Offline"}

_lock = threading.Lock()
_streaks = {}
_active = None


def _ensure_loaded():
    global _active
    if _active is None:
        _active = {(a["server"], a["rule"]): a["id"] for a in db.active_alerts()}
    return _active


def _configured():
    return bool(TELEGRAM_TOKEN and TELEGRAM_CHAT_ID)


def _notify(text):
    log.warning("%s", text)
    if not _configured():
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    body = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5):
            pass
    except Exception:
        log.exception("Telegram notification failed")


def _open_locked(server, rule, severity, message, value, now, notifications):
    key = (server, rule)
    if key in _active:
        return
    alert_id = db.create_alert(server, rule, severity, message, value, now)
    _active[key] = alert_id
    notifications.append(f"[CloudOps] {message}")


def _close_locked(server, rule, now, notifications):
    alert_id = _active.pop((server, rule), None)
    if alert_id is not None:
        db.resolve_alert(alert_id, now)
        notifications.append(f"[CloudOps] {server}: {TITLES.get(rule, rule)} back to normal")


def evaluate_metric(server, data, now=None):
    now = time.time() if now is None else now
    notifications = []
    with _lock:
        _ensure_loaded()
        for rule, title, severity, limit, unit in RULES:
            value = data.get(rule)
            if value is None:
                continue
            key = (server, rule)
            if float(value) >= limit:
                streak = _streaks.get(key, 0) + 1
                _streaks[key] = streak
                if streak >= SUSTAIN_SAMPLES:
                    message = (f"{server}: {title} at {float(value):.1f}{unit} "
                               f"(limit {limit:g}{unit})")
                    _open_locked(server, rule, severity, message, float(value),
                                 now, notifications)
            else:
                _streaks.pop(key, None)
                _close_locked(server, rule, now, notifications)
        _close_locked(server, "offline", now, notifications)
    for text in notifications:
        _notify(text)
    return notifications


def check_offline(servers, now=None):
    now = time.time() if now is None else now
    notifications = []
    with _lock:
        _ensure_loaded()
        for name, data in list(servers.items()):
            age = now - data["saved_at"]
            if age > OFFLINE_SECONDS:
                message = f"{name}: offline for {int(age)}s"
                _open_locked(name, "offline", "critical", message, round(age, 1),
                             now, notifications)
    for text in notifications:
        _notify(text)
    return notifications


def start_offline_monitor(get_servers, on_change=None):
    def loop():
        while True:
            time.sleep(CHECK_INTERVAL)
            try:
                if check_offline(get_servers()) and on_change is not None:
                    on_change()
            except Exception:
                log.exception("Offline check failed")

    thread = threading.Thread(target=loop, name="cloudops-offline-monitor", daemon=True)
    thread.start()
    return thread
