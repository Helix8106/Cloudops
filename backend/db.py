import json, sqlite3, time
from pathlib import Path

DB = Path(__file__).with_name("cloudops.db")


def connect():
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS metrics (server TEXT, saved_at REAL, data TEXT)")
    return con


def save(data):
    con = connect()
    with con:
        con.execute("INSERT INTO metrics VALUES (?, ?, ?)",
                    (data["server"], time.time(), json.dumps(data)))
    con.close()


def load_latest():
    con = connect()
    rows = con.execute("SELECT server, MAX(saved_at), data FROM metrics GROUP BY server").fetchall()
    con.close()
    result = {}
    for server, saved_at, text in rows:
        data = json.loads(text)
        data["last_seen"] = time.monotonic() - (time.time() - saved_at)
        result[server] = data
    return result


def history(server, minutes=10):
    con = connect()
    rows = con.execute(
        "SELECT data FROM metrics WHERE server = ? AND saved_at > ? ORDER BY saved_at",
        (server, time.time() - minutes * 60)).fetchall()
    con.close()
    return [json.loads(row[0]) for row in rows]
