from __future__ import annotations
import os
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH

_SYNC_MODES = {"OFF", "NORMAL", "FULL", "EXTRA"}


def connect() -> sqlite3.Connection:
    # isolation_level=None: 事务边界由 db()/write_db() 显式控制，
    # 写路径一律 BEGIN IMMEDIATE，先取写锁再读，杜绝"读旧快照后写"的半截竞态。
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    sync = os.environ.get("BARKLATCH_SYNC", "FULL").upper()
    conn.execute(f"PRAGMA synchronous={sync if sync in _SYNC_MODES else 'FULL'}")
    return conn


@contextmanager
def db():
    """读事务（延迟锁）。只读查询走这里。"""
    conn = connect()
    try:
        conn.execute("BEGIN DEFERRED")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def write_db():
    """写事务（立即锁）。凡改库入口走这里：先抢写锁串行化，
    两人同时关待补/刷投影/试写时后者排队，读到的是前者已提交的事实。"""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS boards (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          timeout_sec INTEGER NOT NULL DEFAULT 8,
          latch_state TEXT NOT NULL DEFAULT '开闩',
          feed_generation INTEGER NOT NULL DEFAULT 1,
          last_feed_at TEXT,
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS feed_ticks (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          generation INTEGER NOT NULL,
          at TEXT NOT NULL,
          source TEXT NOT NULL DEFAULT '人工',
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS latch_events (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          generation INTEGER NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS reset_windows (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closes_at TEXT,
          forbid_write INTEGER NOT NULL DEFAULT 1,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS write_attempts (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          payload TEXT NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS miss_ledgers (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT NOT NULL,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        -- 漏喂投影桶：对读屏"待补漏喂"的物化读模型。
        -- 只能由两条路径写入：①台账状态改写的同一笔事务（同笔物化）；
        -- ②刷漏喂投影纠偏（台账→投影单向跟页）。投影永不回写台账。
        CREATE TABLE IF NOT EXISTS miss_projection (
          ledger_id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          proj_status TEXT NOT NULL,
          detail TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          stamped_at TEXT NOT NULL,
          source TEXT NOT NULL,
          FOREIGN KEY(ledger_id) REFERENCES miss_ledgers(id)
        );
        -- 台账缺口：投影与台账不一致的可核审计记录。
        -- 开口=发现不一致（写口观察或刷投影检出）；闭口=刷漏喂投影已纠偏跟页。
        CREATE TABLE IF NOT EXISTS miss_gaps (
          id INTEGER PRIMARY KEY,
          ledger_id INTEGER NOT NULL,
          board_id INTEGER NOT NULL,
          kind TEXT NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT NOT NULL,
          FOREIGN KEY(ledger_id) REFERENCES miss_ledgers(id)
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        """
    )
