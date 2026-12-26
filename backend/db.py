import hashlib, hmac, json, secrets, sqlite3, time
from pathlib import Path

DB = Path(__file__).with_name("cloudops.db")
SESSION_DAYS = 7
ITERATIONS = 600_000


def connect():
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS metrics (server TEXT, saved_at REAL, data TEXT)")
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
    with con:
        con.execute("INSERT INTO metrics VALUES (?, ?, ?)",
                    (data["server"], saved_at, json.dumps(data)))
    con.close()
    return saved_at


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