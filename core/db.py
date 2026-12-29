"""The database (SQLite). Times are stored as UTC seconds."""
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password TEXT NOT NULL, timezone TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  name TEXT NOT NULL, brand TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '', price TEXT NOT NULL DEFAULT '',
  link TEXT NOT NULL DEFAULT '', details TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS images(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects ON DELETE CASCADE,
  angle TEXT NOT NULL, key TEXT NOT NULL, size INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS channels(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  youtube_id TEXT NOT NULL, title TEXT NOT NULL, refresh TEXT NOT NULL, access TEXT NOT NULL, expires INTEGER NOT NULL,
  ok INTEGER NOT NULL DEFAULT 1, UNIQUE(user_id, youtube_id));
CREATE TABLE IF NOT EXISTS videos(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects ON DELETE CASCADE,
  filename TEXT NOT NULL, key TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, thumb TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, description TEXT NOT NULL, tags TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'public',
  kids INTEGER NOT NULL DEFAULT 0, ai INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE,
  channel_id INTEGER REFERENCES channels ON DELETE SET NULL, channel_title TEXT NOT NULL,
  title TEXT NOT NULL, description TEXT NOT NULL, tags TEXT NOT NULL, visibility TEXT NOT NULL,
  publish_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'scheduled' CHECK(status IN ('scheduled','pending','successful','failed')),
  attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0, progress INTEGER NOT NULL DEFAULT 0,
  session TEXT NOT NULL DEFAULT '', youtube_id TEXT NOT NULL DEFAULT '', actual_visibility TEXT NOT NULL DEFAULT '',
  message TEXT NOT NULL DEFAULT '', finished INTEGER, created INTEGER NOT NULL, views INTEGER, likes INTEGER, comments INTEGER);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts ON DELETE CASCADE,
  at INTEGER NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS due ON posts(status, publish_at);
"""


class DB:
    """One connection. Open a new one in every request and every thread."""

    def __init__(self, path):
        self.con = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.execute("PRAGMA journal_mode = WAL")

    def create(self):
        self.con.executescript(SCHEMA)
        have = {r["name"] for r in self.all("PRAGMA table_info(posts)")}
        for column in {"views", "likes", "comments"} - have:                  # a database from the first version
            self.run(f"ALTER TABLE posts ADD COLUMN {column} INTEGER")
        return self

    def all(self, sql, *a):
        return self.con.execute(sql, a).fetchall()

    def one(self, sql, *a):
        return self.con.execute(sql, a).fetchone()

    def run(self, sql, *a):
        """Returns the number of changed rows."""
        return self.con.execute(sql, a).rowcount

    def add(self, table, **v):
        cur = self.con.execute(f"INSERT INTO {table}({','.join(v)}) VALUES({','.join('?' * len(v))})", list(v.values()))
        return cur.lastrowid

    def note(self, post_id, text):
        self.add("history", post_id=post_id, at=int(time.time()), text=text)

    def close(self):
        self.con.close()
