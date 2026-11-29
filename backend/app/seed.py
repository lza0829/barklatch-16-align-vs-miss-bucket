from __future__ import annotations
from app.db import db, init_schema, write_db
from app.services.common import MISS_WRITE_GATE, emit, materialize_miss_projection, now_iso


def seed_if_empty() -> None:
    with db() as conn:
        init_schema(conn)
        n = conn.execute("SELECT COUNT(*) AS c FROM boards").fetchone()["c"]
        if n:
            return
        now = now_iso()
        boards = [
            ("北廊传感板-A", 8, "开闩", 1, now, "主传感"),
            ("北廊传感板-B", 10, "开闩", 1, now, "备传感"),
            ("南仓执行板-1", 6, "开闩", 1, now, "执行环"),
        ]
        for name, timeout, latch, gen, last, note in boards:
            conn.execute(
                "INSERT INTO boards(name, timeout_sec, latch_state, feed_generation, last_feed_at, note) VALUES (?,?,?,?,?,?)",
                (name, timeout, latch, gen, last, note),
            )
        for bid in (1, 2, 3):
            conn.execute(
                "INSERT INTO feed_ticks(board_id, generation, at, source) VALUES (?,?,?,?)",
                (bid, 1, now, "种子"),
            )
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?), (?, ?), (?, ?)",
            ("default_timeout_sec", "8", "reset_window_sec", "20", "miss_auto_open", "1"),
        )
        emit(conn, "种子", "三块板已登记，节拍世代=1，闩态=开闩")


def ensure_defaults() -> None:
    """启动兜底：①落实待补挡写选定臂（只认台账灯，选定后不再弹选型）；
    ②为历史台账回填投影行（老库升级后投影桶与台账同底起步）。"""
    with write_db() as conn:
        init_schema(conn)
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES ('miss_write_gate', ?)",
            (MISS_WRITE_GATE,),
        )
        rows = conn.execute(
            "SELECT l.* FROM miss_ledgers l LEFT JOIN miss_projection p ON p.ledger_id=l.id WHERE p.ledger_id IS NULL"
        ).fetchall()
        for ledger in rows:
            materialize_miss_projection(conn, ledger, "回填")
        if rows:
            emit(conn, "投影回填", f"历史漏喂台账补物化 {len(rows)} 行")
