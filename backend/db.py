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
    con.execute("""CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        password_hash TEXT NOT NULL,
        created_at REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        expires_at REAL NOT NULL)""")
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


def history(server, minutes=10):
    con = connect()
    rows = con.execute(
        "SELECT data FROM metrics WHERE server = ? AND saved_at > ? ORDER BY saved_at",
        (server, time.time() - minutes * 60)).fetchall()
    con.close()
    points = []
    for (text,) in rows:
        data = json.loads(text)
        data.pop("last_seen", None)
        points.append(data)
    return points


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