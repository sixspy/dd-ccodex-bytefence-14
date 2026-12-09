"""SQLite 连接与表结构。库路径由环境变量 BYTEFENCE_DB 指定。"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role_name TEXT NOT NULL,
  bench_lane TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  username TEXT NOT NULL REFERENCES users(username),
  issued_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sample_catalog (
  id INTEGER PRIMARY KEY,
  sample_code TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  kind TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  hex_preview TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS decode_sessions (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL,
  operator_name TEXT NOT NULL,
  opened_at TEXT NOT NULL,
  closed_at TEXT,
  status TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS ingest_buffer (
  session_code TEXT NOT NULL,
  stream_id TEXT NOT NULL,
  raw_bytes BLOB NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (session_code, stream_id)
);

CREATE TABLE IF NOT EXISTS official_records (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL REFERENCES decode_sessions(session_code),
  record_id TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  decoded_at TEXT NOT NULL,
  container_version INTEGER NOT NULL,
  official INTEGER NOT NULL DEFAULT 1,
  block_no INTEGER,
  journal_seq INTEGER
);

CREATE TABLE IF NOT EXISTS isolated_drafts (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  reason TEXT NOT NULL,
  hex_preview TEXT NOT NULL,
  isolated_at TEXT NOT NULL,
  byte_len INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_rejects (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  stream_id TEXT NOT NULL,
  reason TEXT NOT NULL,
  rejected_at TEXT NOT NULL,
  byte_len INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_stability_log (
  id INTEGER PRIMARY KEY,
  captured_at TEXT NOT NULL,
  decode_heap_kb REAL NOT NULL,
  peak_heap_kb REAL NOT NULL,
  samples_decoded INTEGER NOT NULL,
  rejects_count INTEGER NOT NULL,
  budget_green INTEGER NOT NULL DEFAULT 0,
  ttfb_ms REAL NOT NULL,
  notes TEXT NOT NULL DEFAULT ''
);

-- 切口 14：解码日志（WAL）确认序持久面 -------------------------------------------------
-- 每一帧对应一个“已完整落盘”的确认块；半写残帧只扫描隔离，不进本表确认号。
CREATE TABLE IF NOT EXISTS decode_journal_entries (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  seq INTEGER NOT NULL,
  block_no INTEGER NOT NULL,
  record_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL DEFAULT '',
  frame_crc INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'confirmed',
  written_at TEXT NOT NULL,
  UNIQUE(session_code, seq)
);

-- 每会话一行的确认块高水位（单调 CAS，任何恢复路径都只能向上 / 持平）。
CREATE TABLE IF NOT EXISTS journal_hwm (
  session_code TEXT PRIMARY KEY,
  policy TEXT NOT NULL DEFAULT 'A_freeze_monotonic',
  hwm_block INTEGER NOT NULL DEFAULT 0,
  hwm_seq INTEGER NOT NULL DEFAULT 0,
  checkpoint_block INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open',
  last_green INTEGER NOT NULL DEFAULT 0,
  recover_count INTEGER NOT NULL DEFAULT 0,
  regression_refused INTEGER NOT NULL DEFAULT 0,
  torn_detected INTEGER NOT NULL DEFAULT 0,
  torn_offset INTEGER NOT NULL DEFAULT 0,
  torn_fingerprint TEXT NOT NULL DEFAULT '',
  torn_draft_id INTEGER,
  last_recover_ms REAL NOT NULL DEFAULT 0,
  last_recovered_at TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journal_recovery_events (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  event_type TEXT NOT NULL,
  from_block INTEGER,
  to_block INTEGER,
  detail TEXT NOT NULL DEFAULT '',
  wall_ms REAL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_records_session ON official_records (session_code, decoded_at);
CREATE INDEX IF NOT EXISTS idx_drafts_session ON isolated_drafts (session_code, isolated_at);
CREATE INDEX IF NOT EXISTS idx_reject_session ON ingest_rejects (session_code, rejected_at);
CREATE INDEX IF NOT EXISTS idx_decode_open ON decode_sessions (status, opened_at);
CREATE INDEX IF NOT EXISTS idx_journal_entries_session_block
  ON decode_journal_entries (session_code, block_no);
CREATE INDEX IF NOT EXISTS idx_journal_events_session
  ON journal_recovery_events (session_code, id);

-- 正式记录册：同一会话的块号唯一（种子行 block_no 为 NULL，不受约束）。
CREATE UNIQUE INDEX IF NOT EXISTS ux_official_session_block
  ON official_records (session_code, block_no) WHERE block_no IS NOT NULL;

-- 数据库层兜底：任何把已成行块号向下改写的 UPDATE 都直接 ABORT。
CREATE TRIGGER IF NOT EXISTS trg_official_block_no_down
BEFORE UPDATE OF block_no ON official_records
WHEN NEW.block_no IS NOT NULL
 AND OLD.block_no IS NOT NULL
 AND NEW.block_no < OLD.block_no
BEGIN
  SELECT RAISE(ABORT, 'official block_no regression is forbidden (monotonic forward)');
END;
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """对旧库补列（CREATE TABLE IF NOT EXISTS 不会改已存在的表）。

    必须在含 ``block_no`` 引用的触发器建表脚本之前跑一次：旧库的
    ``official_records`` 已存在但缺列时，先 ALTER 再建触发器。
    """
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'official_records'"
    ).fetchone()
    if exists is None:
        return
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(official_records)").fetchall()}
    if "block_no" not in cols:
        conn.execute("ALTER TABLE official_records ADD COLUMN block_no INTEGER")
    if "journal_seq" not in cols:
        conn.execute("ALTER TABLE official_records ADD COLUMN journal_seq INTEGER")


def init_schema(conn: sqlite3.Connection) -> None:
    _migrate(conn)
    conn.executescript(SCHEMA)
    _migrate(conn)


def db_path() -> Path:
    raw = os.environ.get("BYTEFENCE_DB")
    if raw:
        return Path(raw)
    return ROOT / "data" / "bytefence.sqlite"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)


def one(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchone()


def all_rows(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchall()


def as_bool(value) -> bool:
    return bool(value)


def num(value, places: int = 2):
    if value is None:
        return None
    return round(float(value), places)


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()