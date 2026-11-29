from __future__ import annotations
from datetime import datetime, timezone

# 待补挡写选定臂：以漏喂台账页状态灯为准（挡写只认台账灯）。
# 投影待补而页已补时写口不得挡写，投影由刷漏喂投影单向纠偏跟页。
# 另一臂"以对读屏漏喂投影戳为准"未采用；回执据=标记用于区分两臂结论，防混站。
MISS_WRITE_GATE = "台账灯"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def row_to_dict(row) -> dict:
    return dict(row) if row is not None else {}


def rows_to_list(rows) -> list[dict]:
    return [dict(r) for r in rows]


def emit(conn, kind: str, detail: str, ref: str | None = None) -> None:
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?, ?, ?, ?)",
        (kind, ref, detail, now_iso()),
    )


def get_setting(conn, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def materialize_miss_projection(conn, ledger, source: str, now: str | None = None) -> None:
    """把一行漏喂台账物化进投影桶。必须与台账状态改写同笔调用，
    或由刷漏喂投影纠偏调用（台账→投影单向）。投影侧任何代码不得反向写台账。"""
    now = now or now_iso()
    conn.execute(
        """
        INSERT INTO miss_projection(ledger_id, board_id, proj_status, detail, opened_at, closed_at, stamped_at, source)
        VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(ledger_id) DO UPDATE SET
          proj_status=excluded.proj_status,
          detail=excluded.detail,
          closed_at=excluded.closed_at,
          stamped_at=excluded.stamped_at,
          source=excluded.source
        """,
        (
            ledger["id"],
            ledger["board_id"],
            ledger["status"],
            ledger["detail"],
            ledger["opened_at"],
            ledger["closed_at"],
            now,
            source,
        ),
    )


def ensure_gap(conn, ledger_id: int, board_id: int, kind: str, detail: str, now: str | None = None) -> tuple[int, bool]:
    """台账缺口开口（幂等：同台账同类型已有开口则复用）。返回 (缺口id, 是否新开)。"""
    now = now or now_iso()
    row = conn.execute(
        "SELECT id FROM miss_gaps WHERE ledger_id=? AND kind=? AND status='开口'",
        (ledger_id, kind),
    ).fetchone()
    if row:
        return row["id"], False
    cur = conn.execute(
        "INSERT INTO miss_gaps(ledger_id, board_id, kind, status, opened_at, detail) VALUES (?,?,?,'开口',?,?)",
        (ledger_id, board_id, kind, now, detail),
    )
    emit(conn, "缺口开立", f"台账#{ledger_id} {kind}：{detail}", str(cur.lastrowid))
    return cur.lastrowid, True


def close_gap(conn, gap_id: int, note: str, now: str | None = None) -> None:
    """台账缺口闭口（纠偏完成后调用），留事件痕可核。"""
    now = now or now_iso()
    conn.execute(
        "UPDATE miss_gaps SET status='闭口', closed_at=?, detail=detail||? WHERE id=? AND status='开口'",
        (now, f" | {note}", gap_id),
    )
    emit(conn, "缺口闭合", f"缺口#{gap_id} {note}", str(gap_id))


def miss_gap_kind(ledger_status: str) -> str:
    """台账已补而投影待补=投影滞后；台账待补而投影已补=投影超前。"""
    return "投影滞后" if ledger_status == "已补" else "投影超前"
