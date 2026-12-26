import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import threading
import time
from pathlib import Path

DB = Path(__file__).with_name("cloudops.db")
SESSION_DAYS = 7
ITERATIONS = 600_000
RAW_RETENTION = 24 * 3600
ROLLUP_RETENTION = 30 * 86400
MAINTENANCE_INTERVAL = 300
RANGES = {
    "10m": (600, 0),
    "24h": (86400, 300),
    "30d": (30 * 86400, 3600),
}

log = logging.getLogger("cloudops")
_maintenance_lock = threading.Lock()
_last_maintenance = 0.0


def connect():
    con = sqlite3.connect(DB)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("CREATE TABLE IF NOT EXISTS metrics (server TEXT, saved_at REAL, data TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_metrics_server_saved ON metrics (server, saved_at)")
    con.execute("""CREATE TABLE IF NOT EXISTS metrics_minute (
        server TEXT NOT NULL,
        minute_at INTEGER NOT NULL,
        samples INTEGER NOT NULL,
        cpu REAL NOT NULL,
        ram REAL NOT NULL,
        disk REAL NOT NULL,
        net_in REAL NOT NULL,
        net_out REAL NOT NULL,
        PRIMARY KEY (server, minute_at))""")
    con.execute("""CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        server TEXT NOT NULL,
        rule TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        value REAL,
        started_at REAL NOT NULL,
        resolved_at REAL)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_alerts_resolved ON alerts (resolved_at, server, rule)")
    con.execute("""CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        password_hash TEXT NOT NULL,
        created_at REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        expires_at REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS audits (
        server TEXT PRIMARY KEY,
        collected_at REAL NOT NULL,
        data TEXT NOT NULL)""")
    return con


def save(data):
    saved_at = time.time()
    con = connect()
    try:
        with con:
            con.execute("INSERT INTO metrics VALUES (?, ?, ?)",
                        (data["server"], saved_at, json.dumps(data)))
    finally:
        con.close()
    _maybe_maintain(saved_at)
    return saved_at


def _maybe_maintain(now):
    global _last_maintenance
    with _maintenance_lock:
        if now - _last_maintenance < MAINTENANCE_INTERVAL:
            return
        _last_maintenance = now
    try:
        maintain(now)
    except Exception:
        log.exception("Database maintenance failed")
        with _maintenance_lock:
            _last_maintenance = 0.0


def _aggregate_raw(con, cutoff):
    rows = con.execute(
        "SELECT server, saved_at, data FROM metrics WHERE saved_at < ?",
        (cutoff,)).fetchall()
    buckets = {}
    for server, saved_at, text in rows:
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            continue
        key = (server, int(saved_at // 60) * 60)
        agg = buckets.setdefault(key, [0, 0.0, 0.0, 0.0, 0.0, 0.0])
        agg[0] += 1
        agg[1] += float(data.get("cpu") or 0)
        agg[2] += float(data.get("ram") or 0)
        agg[3] += float(data.get("disk") or 0)
        agg[4] += float(data.get("net_in") or 0)
        agg[5] += float(data.get("net_out") or 0)
    return buckets


def _upsert_rollups(con, buckets):
    for (server, minute_at), agg in buckets.items():
        count = agg[0]
        con.execute(
            """INSERT INTO metrics_minute
               (server, minute_at, samples, cpu, ram, disk, net_in, net_out)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(server, minute_at) DO UPDATE SET
                 cpu = (cpu * samples + excluded.cpu * excluded.samples) / (samples + excluded.samples),
                 ram = (ram * samples + excluded.ram * excluded.samples) / (samples + excluded.samples),
                 disk = (disk * samples + excluded.disk * excluded.samples) / (samples + excluded.samples),
                 net_in = (net_in * samples + excluded.net_in * excluded.samples) / (samples + excluded.samples),
                 net_out = (net_out * samples + excluded.net_out * excluded.samples) / (samples + excluded.samples),
                 samples = samples + excluded.samples""",
            (server, minute_at, count, agg[1] / count, agg[2] / count,
             agg[3] / count, agg[4] / count, agg[5] / count))


def maintain(now=None):
    now = time.time() if now is None else now
    raw_cutoff = now - RAW_RETENTION
    rollup_cutoff = int((now - ROLLUP_RETENTION) // 60) * 60
    con = connect()
    try:
        with con:
            buckets = _aggregate_raw(con, raw_cutoff)
            if buckets:
                _upsert_rollups(con, buckets)
            con.execute("DELETE FROM metrics WHERE saved_at < ?", (raw_cutoff,))
            con.execute("DELETE FROM metrics_minute WHERE minute_at < ?", (rollup_cutoff,))
            con.execute("DELETE FROM alerts WHERE resolved_at IS NOT NULL AND resolved_at < ?",
                        (now - ROLLUP_RETENTION,))
    finally:
        con.close()
    return len(buckets)


def load_latest():
    con = connect()
    rows = con.execute("SELECT server, MAX(saved_at), data FROM metrics GROUP BY server").fetchall()
    con.close()
    result = {}
    for server, saved_at, text in rows:
        data = json.loads(text)
        data.pop("last_seen", None)
        data["saved_at"] = saved_at
        result[server] = data
    return result


def history(server, range_key="10m"):
    try:
        window, bucket = RANGES[range_key]
    except KeyError:
        raise ValueError(f"unknown range: {range_key!r}")
    cutoff = time.time() - window
    con = connect()
    raw_rows = con.execute(
        "SELECT saved_at, data FROM metrics WHERE server = ? AND saved_at > ? ORDER BY saved_at",
        (server, cutoff)).fetchall()
    rollup_rows = con.execute(
        "SELECT minute_at, samples, cpu, ram, disk, net_in, net_out FROM metrics_minute "
        "WHERE server = ? AND minute_at > ? ORDER BY minute_at",
        (server, cutoff)).fetchall()
    con.close()

    if bucket == 0:
        points = []
        for saved_at, text in raw_rows:
            try:
                data = json.loads(text)
            except (TypeError, ValueError):
                continue
            data.pop("last_seen", None)
            data["saved_at"] = saved_at
            points.append(data)
        return points

    buckets = {}

    def add_bucket(ts, samples, cpu, ram, disk, net_in, net_out):
        if samples <= 0:
            return
        key = int(ts // bucket) * bucket
        agg = buckets.get(key)
        if agg is None:
            agg = [0, 0.0, 0.0, 0.0, 0.0, 0.0]
            buckets[key] = agg
        agg[0] += samples
        agg[1] += cpu * samples
        agg[2] += ram * samples
        agg[3] += disk * samples
        agg[4] += net_in * samples
        agg[5] += net_out * samples

    for saved_at, text in raw_rows:
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            continue
        add_bucket(saved_at, 1,
                   float(data.get("cpu") or 0),
                   float(data.get("ram") or 0),
                   float(data.get("disk") or 0),
                   float(data.get("net_in") or 0),
                   float(data.get("net_out") or 0))
    for minute_at, samples, cpu, ram, disk, net_in, net_out in rollup_rows:
        add_bucket(minute_at, samples,
                   float(cpu or 0), float(ram or 0), float(disk or 0),
                   float(net_in or 0), float(net_out or 0))

    points = []
    for ts, agg in sorted(buckets.items()):
        n = agg[0]
        points.append({
            "server": server,
            "saved_at": ts,
            "cpu": round(agg[1] / n, 2),
            "ram": round(agg[2] / n, 2),
            "disk": round(agg[3] / n, 2),
            "net_in": round(agg[4] / n, 1),
            "net_out": round(agg[5] / n, 1),
        })
    return points


# ---- alerts ----

ALERT_COLUMNS = ("id", "server", "rule", "severity", "message", "value",
                 "started_at", "resolved_at")


def _alert_row(row):
    return dict(zip(ALERT_COLUMNS, row))


def create_alert(server, rule, severity, message, value, started_at):
    con = connect()
    try:
        with con:
            cur = con.execute(
                """INSERT INTO alerts (server, rule, severity, message, value, started_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (server, rule, severity, message, value, started_at))
            alert_id = cur.lastrowid
    finally:
        con.close()
    return alert_id


def resolve_alert(alert_id, resolved_at=None):
    resolved_at = time.time() if resolved_at is None else resolved_at
    con = connect()
    try:
        with con:
            con.execute("UPDATE alerts SET resolved_at = ? WHERE id = ? AND resolved_at IS NULL",
                        (resolved_at, alert_id))
    finally:
        con.close()


def active_alerts():
    con = connect()
    rows = con.execute(
        f"""SELECT {', '.join(ALERT_COLUMNS)} FROM alerts
            WHERE resolved_at IS NULL ORDER BY started_at DESC""").fetchall()
    con.close()
    return [_alert_row(row) for row in rows]


def recent_alerts(limit=50):
    con = connect()
    rows = con.execute(
        f"""SELECT {', '.join(ALERT_COLUMNS)} FROM alerts
            ORDER BY started_at DESC LIMIT ?""", (limit,)).fetchall()
    con.close()
    return [_alert_row(row) for row in rows]


# ---- read-only audits ----

MAX_AUDIT_CHARS = 200_000


def save_audit(server, collected_at, data):
    text = json.dumps(data)
    if len(text) > MAX_AUDIT_CHARS:
        raise ValueError("audit payload too large")
    con = connect()
    try:
        with con:
            con.execute(
                """INSERT INTO audits (server, collected_at, data) VALUES (?, ?, ?)
                   ON CONFLICT(server) DO UPDATE SET
                     collected_at = excluded.collected_at,
                     data = excluded.data""",
                (server, collected_at, text))
    finally:
        con.close()


def get_audit(server):
    con = connect()
    row = con.execute("SELECT collected_at, data FROM audits WHERE server = ?",
                      (server,)).fetchone()
    con.close()
    if not row:
        return None
    try:
        data = json.loads(row[1])
        if not isinstance(data, dict):
            data = {}
    except (TypeError, ValueError):
        data = {}
    return {**data, "server": server, "collected_at": row[0]}


# ---- users ----

def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest}"


def verify_password(password, stored):
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations)).hex()
        return hmac.compare_digest(calc, digest)
    except Exception:
        return False


def create_user(username, password):
    con = connect()
    try:
        with con:
            con.execute("INSERT INTO users VALUES (?, ?, ?)",
                        (username, hash_password(password), time.time()))
    except sqlite3.IntegrityError:
        raise ValueError(f"user {username!r} already exists")
    finally:
        con.close()


def verify_user(username, password):
    con = connect()
    row = con.execute("SELECT password_hash FROM users WHERE username = ?", (username,)).fetchone()
    con.close()
    return bool(row) and verify_password(password, row[0])


# ---- sessions ----

def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(username):
    token = secrets.token_urlsafe(32)
    con = connect()
    with con:
        con.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        con.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                    (_token_hash(token), username, time.time() + SESSION_DAYS * 86400))
    con.close()
    return token


def get_session(token):
    con = connect()
    row = con.execute("SELECT username, expires_at FROM sessions WHERE token_hash = ?",
                      (_token_hash(token),)).fetchone()
    if row and row[1] > time.time():
        con.close()
        return row[0]
    if row:
        with con:
            con.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    con.close()
    return None


def delete_session(token):
    con = connect()
    with con:
        con.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    con.close()