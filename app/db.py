"""SQLite state: email history, inactivity tracking, health state."""
import os
import sqlite3
import threading
import time

DB_PATH = os.path.join(os.environ.get("CONFIG_DIR", "/config"), "state.db")
_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS email_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,          -- digest | request | inactivity | admin | test
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL,        -- sent | error
    detail TEXT
);
CREATE TABLE IF NOT EXISTS inactivity_state (
    username TEXT PRIMARY KEY,
    last_warned_ts REAL,
    warn_count INTEGER DEFAULT 0,
    flagged_for_removal INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS health_state (
    service TEXT PRIMARY KEY,
    is_up INTEGER NOT NULL,
    since_ts REAL NOT NULL,
    last_alert_ts REAL
);
CREATE TABLE IF NOT EXISTS app_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS known_users (
    username TEXT PRIMARY KEY,
    first_seen REAL NOT NULL,
    welcomed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS health_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    service TEXT NOT NULL,
    is_up INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS follows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    show_title TEXT NOT NULL,
    added_ts REAL NOT NULL,
    UNIQUE(username, show_title)
);
CREATE TABLE IF NOT EXISTS notified (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    ts REAL NOT NULL,
    PRIMARY KEY (kind, key)
);
CREATE TABLE IF NOT EXISTS poster_cache (
    key TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS newsletters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    digest_id TEXT NOT NULL,
    name TEXT NOT NULL,
    subject TEXT NOT NULL,
    filename TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rating_key TEXT NOT NULL,
    username TEXT NOT NULL,
    email TEXT,
    title TEXT,
    media_type TEXT,
    requested_ts REAL,
    added_ts REAL,
    sent_ts REAL,
    watched_ts REAL,
    skipped INTEGER DEFAULT 0,
    UNIQUE(rating_key, username)
);
CREATE TABLE IF NOT EXISTS reminder_optout (
    email TEXT PRIMARY KEY,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bounces (
    email TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    html TEXT NOT NULL,
    bcc TEXT
);
CREATE TABLE IF NOT EXISTS outage_state (
    service TEXT PRIMARY KEY,
    down_since REAL,
    fail_count INTEGER DEFAULT 0,
    users_notified INTEGER DEFAULT 0,
    last_notice_ts REAL
);
"""


def conn() -> sqlite3.Connection:
    # One connection per thread. Reopen if DB_PATH changed since this thread
    # connected (tests point DB_PATH at a fresh file, and worker threads of
    # the test client outlive a single test).
    c = getattr(_local, "conn", None)
    if c is None or getattr(_local, "path", None) != DB_PATH:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        c = sqlite3.connect(DB_PATH)
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        _local.conn = c
        _local.path = DB_PATH
    return c


def log_email(kind: str, recipient: str, subject: str, status: str, detail: str = ""):
    c = conn()
    c.execute(
        "INSERT INTO email_log (ts, kind, recipient, subject, status, detail) VALUES (?,?,?,?,?,?)",
        (time.time(), kind, recipient, subject, status, detail[:2000]),
    )
    c.commit()


def recent_emails(limit: int = 200):
    return conn().execute(
        "SELECT * FROM email_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


def metrics() -> dict:
    """Aggregate counters for the /metrics (Prometheus) endpoint."""
    c = conn()
    scalar = lambda q: c.execute(q).fetchone()[0]
    emails = c.execute(
        "SELECT kind, status, COUNT(*) AS n FROM email_log GROUP BY kind, status"
    ).fetchall()
    services = c.execute("SELECT service, is_up FROM health_state").fetchall()
    return {
        "emails": [(r["kind"], r["status"], r["n"]) for r in emails],
        "outbox_pending": scalar("SELECT COUNT(*) FROM outbox"),
        "bounced_addresses": scalar("SELECT COUNT(*) FROM bounces"),
        "known_users": scalar("SELECT COUNT(*) FROM known_users"),
        "follows": scalar("SELECT COUNT(*) FROM follows"),
        "reminders_pending": scalar(
            "SELECT COUNT(*) FROM reminders WHERE sent_ts IS NULL AND skipped=0"
        ),
        "services": [(r["service"], int(r["is_up"])) for r in services],
    }


def applog(level: str, message: str):
    c = conn()
    c.execute("INSERT INTO app_log (ts, level, message) VALUES (?,?,?)",
              (time.time(), level, message[:4000]))
    c.execute("DELETE FROM app_log WHERE id NOT IN (SELECT id FROM app_log ORDER BY id DESC LIMIT 1000)")
    c.commit()


def recent_logs(limit: int = 300):
    return conn().execute(
        "SELECT * FROM app_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


def get_inactivity(username: str):
    return conn().execute(
        "SELECT * FROM inactivity_state WHERE username=?", (username,)
    ).fetchone()


def set_warned(username: str):
    c = conn()
    c.execute(
        """INSERT INTO inactivity_state (username, last_warned_ts, warn_count)
           VALUES (?, ?, 1)
           ON CONFLICT(username) DO UPDATE SET
             last_warned_ts=excluded.last_warned_ts,
             warn_count=warn_count+1""",
        (username, time.time()),
    )
    c.commit()


def set_flagged(username: str, flagged: bool):
    c = conn()
    c.execute(
        """INSERT INTO inactivity_state (username, flagged_for_removal)
           VALUES (?, ?)
           ON CONFLICT(username) DO UPDATE SET flagged_for_removal=excluded.flagged_for_removal""",
        (username, 1 if flagged else 0),
    )
    c.commit()


def clear_inactivity(username: str):
    c = conn()
    c.execute("DELETE FROM inactivity_state WHERE username=?", (username,))
    c.commit()


def all_inactivity():
    return conn().execute("SELECT * FROM inactivity_state").fetchall()


def known_usernames() -> set[str]:
    return {r["username"] for r in conn().execute("SELECT username FROM known_users")}


def add_known_user(username: str, welcomed: bool):
    c = conn()
    c.execute("INSERT OR IGNORE INTO known_users (username, first_seen, welcomed) VALUES (?,?,?)",
              (username, time.time(), 1 if welcomed else 0))
    c.commit()


def record_health(service: str, is_up: bool):
    c = conn()
    c.execute("INSERT INTO health_history (ts, service, is_up) VALUES (?,?,?)",
              (time.time(), service, 1 if is_up else 0))
    c.execute("DELETE FROM health_history WHERE ts < ?", (time.time() - 35 * 86400,))
    c.commit()


def health_history(service: str, since: float):
    return conn().execute(
        "SELECT ts, is_up FROM health_history WHERE service=? AND ts>=? ORDER BY ts",
        (service, since)).fetchall()


def health_services(since: float) -> list[str]:
    return [r[0] for r in conn().execute(
        "SELECT DISTINCT service FROM health_history WHERE ts>=?", (since,))]


def follows_all():
    return conn().execute("SELECT * FROM follows ORDER BY username, show_title").fetchall()


def follow_add(username: str, show_title: str):
    c = conn()
    c.execute("INSERT OR IGNORE INTO follows (username, show_title, added_ts) VALUES (?,?,?)",
              (username, show_title, time.time()))
    c.commit()


def follow_remove(fid: int):
    c = conn()
    c.execute("DELETE FROM follows WHERE id=?", (fid,))
    c.commit()


def was_notified(kind: str, key: str) -> bool:
    return conn().execute("SELECT 1 FROM notified WHERE kind=? AND key=?",
                          (kind, key)).fetchone() is not None


def mark_notified(kind: str, key: str):
    c = conn()
    c.execute("INSERT OR IGNORE INTO notified (kind, key, ts) VALUES (?,?,?)",
              (kind, key, time.time()))
    c.execute("DELETE FROM notified WHERE ts < ?", (time.time() - 90 * 86400,))
    c.commit()


def kv_touch(key: str):
    c = conn()
    c.execute("INSERT OR REPLACE INTO poster_cache (key, url, ts) VALUES (?, 'ts', ?)",
              (key, time.time()))
    c.commit()


def kv_ts(key: str) -> float | None:
    row = conn().execute("SELECT ts FROM poster_cache WHERE key=?", (key,)).fetchone()
    return row["ts"] if row else None


def poster_get(key: str) -> str | None:
    row = conn().execute("SELECT url FROM poster_cache WHERE key=?", (key,)).fetchone()
    return row["url"] if row else None


def poster_set(key: str, url: str):
    c = conn()
    c.execute("INSERT OR REPLACE INTO poster_cache (key, url, ts) VALUES (?,?,?)",
              (key, url, time.time()))
    c.commit()


def newsletter_add(digest_id: str, name: str, subject: str, filename: str) -> int:
    c = conn()
    cur = c.execute(
        "INSERT INTO newsletters (ts, digest_id, name, subject, filename) VALUES (?,?,?,?,?)",
        (time.time(), digest_id, name, subject, filename))
    c.commit()
    return cur.lastrowid


def newsletters_list(limit: int = 200):
    return conn().execute(
        "SELECT * FROM newsletters ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def newsletter_get(nid: int):
    return conn().execute("SELECT * FROM newsletters WHERE id=?", (nid,)).fetchone()


def get_outage(service: str):
    return conn().execute("SELECT * FROM outage_state WHERE service=?", (service,)).fetchone()


def set_outage(service: str, **fields):
    c = conn()
    row = get_outage(service)
    if row is None:
        c.execute("INSERT INTO outage_state (service) VALUES (?)", (service,))
    sets = ", ".join(f"{k}=?" for k in fields)
    c.execute(f"UPDATE outage_state SET {sets} WHERE service=?",
              (*fields.values(), service))
    c.commit()


def get_health(service: str):
    return conn().execute(
        "SELECT * FROM health_state WHERE service=?", (service,)
    ).fetchone()


def set_health(service: str, is_up: bool, alerted: bool = False):
    c = conn()
    row = get_health(service)
    now = time.time()
    if row is None:
        c.execute(
            "INSERT INTO health_state (service, is_up, since_ts, last_alert_ts) VALUES (?,?,?,?)",
            (service, 1 if is_up else 0, now, now if alerted else None),
        )
    else:
        changed = bool(row["is_up"]) != is_up
        c.execute(
            "UPDATE health_state SET is_up=?, since_ts=?, last_alert_ts=? WHERE service=?",
            (1 if is_up else 0,
             now if changed else row["since_ts"],
             now if alerted else row["last_alert_ts"],
             service),
        )
    c.commit()


# ---------- forgotten-request reminders ----------

def reminder_get(rating_key: str, username: str):
    return conn().execute("SELECT * FROM reminders WHERE rating_key=? AND username=?",
                          (rating_key, username)).fetchone()


def reminder_upsert(rating_key: str, username: str, **fields):
    """Insert the row if new, then apply any provided fields."""
    c = conn()
    c.execute("INSERT OR IGNORE INTO reminders (rating_key, username) VALUES (?,?)",
              (rating_key, username))
    if fields:
        cols = ", ".join(f"{k}=?" for k in fields)
        c.execute(f"UPDATE reminders SET {cols} WHERE rating_key=? AND username=?",
                  (*fields.values(), rating_key, username))
    c.commit()


def reminder_mark_sent(rating_key: str, username: str):
    reminder_upsert(rating_key, username, sent_ts=time.time())


def reminder_mark_watched(rating_key: str, username: str, when: float):
    reminder_upsert(rating_key, username, watched_ts=when)


def reminder_skip(rid: int, skipped: bool = True):
    c = conn()
    c.execute("UPDATE reminders SET skipped=? WHERE id=?", (1 if skipped else 0, rid))
    c.commit()


def reminders_all(limit: int = 1000):
    return conn().execute(
        "SELECT * FROM reminders ORDER BY COALESCE(sent_ts, added_ts, 0) DESC LIMIT ?",
        (limit,)).fetchall()


def reminders_sent(limit: int = 500):
    return conn().execute(
        "SELECT * FROM reminders WHERE sent_ts IS NOT NULL ORDER BY sent_ts DESC LIMIT ?",
        (limit,)).fetchall()


def reminders_pending(limit: int = 500):
    """Candidates that have never been reminded and are not skipped."""
    return conn().execute(
        "SELECT * FROM reminders WHERE sent_ts IS NULL AND skipped=0 "
        "AND watched_ts IS NULL ORDER BY added_ts ASC LIMIT ?", (limit,)).fetchall()


def reminder_last_sent_for_user(username: str) -> float:
    row = conn().execute(
        "SELECT MAX(sent_ts) AS m FROM reminders WHERE username=?", (username,)).fetchone()
    return (row["m"] or 0.0) if row else 0.0


def reminder_stats() -> dict:
    c = conn()
    sent = c.execute("SELECT COUNT(*) n FROM reminders WHERE sent_ts IS NOT NULL").fetchone()["n"]
    after = c.execute("SELECT COUNT(*) n FROM reminders "
                      "WHERE sent_ts IS NOT NULL AND watched_ts IS NOT NULL "
                      "AND watched_ts >= sent_ts").fetchone()["n"]
    return {"sent": sent, "watched_after": after,
            "success_pct": round(100.0 * after / sent) if sent else 0}


def reminder_optout_add(email: str):
    c = conn()
    c.execute("INSERT OR REPLACE INTO reminder_optout (email, ts) VALUES (?,?)",
              (email.strip().lower(), time.time()))
    c.commit()


def reminder_optout_remove(email: str):
    c = conn()
    c.execute("DELETE FROM reminder_optout WHERE email=?", (email.strip().lower(),))
    c.commit()


def reminder_optout_all() -> list[str]:
    return [r["email"] for r in conn().execute(
        "SELECT email FROM reminder_optout ORDER BY email").fetchall()]


def reminder_opted_out(email: str) -> bool:
    if not email:
        return False
    return conn().execute("SELECT 1 FROM reminder_optout WHERE email=?",
                          (email.strip().lower(),)).fetchone() is not None


# ---------- bounces ----------

def bounce_add(email: str, reason: str = ""):
    c = conn()
    c.execute("INSERT OR REPLACE INTO bounces (email, ts, reason) VALUES (?,?,?)",
              (email.strip().lower(), time.time(), (reason or "")[:500]))
    c.commit()


def bounce_get(email: str):
    return conn().execute("SELECT * FROM bounces WHERE email=?",
                          ((email or "").strip().lower(),)).fetchone()


def bounce_clear(email: str):
    c = conn()
    c.execute("DELETE FROM bounces WHERE email=?", ((email or "").strip().lower(),))
    c.commit()


def bounces_all():
    return conn().execute("SELECT * FROM bounces ORDER BY ts DESC").fetchall()


# ---------- outbox (quiet hours / batching) ----------

def outbox_add(kind: str, recipient: str, subject: str, html: str, bcc: str = ""):
    c = conn()
    c.execute("INSERT INTO outbox (ts, kind, recipient, subject, html, bcc) VALUES (?,?,?,?,?,?)",
              (time.time(), kind, recipient, subject, html, bcc))
    c.commit()


def outbox_all():
    return conn().execute("SELECT * FROM outbox ORDER BY id").fetchall()


def outbox_delete(ids):
    ids = list(ids)
    if not ids:
        return
    c = conn()
    c.executemany("DELETE FROM outbox WHERE id=?", [(i,) for i in ids])
    c.commit()
