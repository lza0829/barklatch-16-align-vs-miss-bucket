from __future__ import annotations
from fastapi import APIRouter
from app.db import db, write_db
from app.services.common import (
    MISS_WRITE_GATE,
    close_gap,
    emit,
    ensure_gap,
    get_setting,
    materialize_miss_projection,
    miss_gap_kind,
    now_iso,
    row_to_dict,
    rows_to_list,
)

router = APIRouter(tags=["对读屏"])

_BUCKET_SQL = (
    "SELECT ledger_id AS id, board_id, detail, opened_at, stamped_at, source "
    "FROM miss_projection WHERE proj_status='待补' ORDER BY ledger_id"
)


@router.get("/对读")
def align_snapshot():
    # 纯读：待补漏喂读物化投影桶（不再现查台账），台账缺口与挡写臂同屏互证。
    with db() as conn:
        boards = rows_to_list(conn.execute("SELECT * FROM boards ORDER BY id").fetchall())
        open_windows = rows_to_list(
            conn.execute("SELECT * FROM reset_windows WHERE status='开窗' ORDER BY id").fetchall()
        )
        bucket = rows_to_list(conn.execute(_BUCKET_SQL).fetchall())
        gaps = rows_to_list(
            conn.execute("SELECT * FROM miss_gaps ORDER BY id DESC LIMIT 20").fetchall()
        )
        recent_feeds = rows_to_list(
            conn.execute("SELECT * FROM feed_ticks ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_writes = rows_to_list(
            conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 12").fetchall()
        )
        return {
            "板卡投影": boards,
            "开窗投影": open_windows,
            "待补漏喂": bucket,
            "台账缺口": gaps,
            "挡写臂": get_setting(conn, "miss_write_gate", MISS_WRITE_GATE),
            "近节拍": recent_feeds,
            "近写口": recent_writes,
        }


@router.post("/对读/刷漏喂投影")
def refresh_miss_projection():
    """漏喂投影纠偏：以台账为准单向跟页（台账→投影）。
    发现背离先挂台账缺口（开口），纠偏落笔后缺口闭口，全程事件痕可核。
    本入口永不回写 miss_ledgers——投影不得偷写成台账抢赢且无缺口。"""
    with write_db() as conn:
        now = now_iso()
        corrections = []
        opened = 0
        closed = 0
        ledgers = conn.execute("SELECT * FROM miss_ledgers ORDER BY id").fetchall()
        proj = {
            r["ledger_id"]: r
            for r in conn.execute("SELECT * FROM miss_projection").fetchall()
        }
        for ledger in ledgers:
            p = proj.get(ledger["id"])
            if p is None:
                materialize_miss_projection(conn, ledger, "纠偏补物化", now)
                emit(conn, "投影纠偏", f"台账#{ledger['id']} 补物化为{ledger['status']}", str(ledger["id"]))
                corrections.append({"台账id": ledger["id"], "从": "缺行", "到": ledger["status"], "缺口id": None})
                continue
            if p["proj_status"] == ledger["status"]:
                continue
            kind = miss_gap_kind(ledger["status"])
            gid, created = ensure_gap(
                conn,
                ledger["id"],
                ledger["board_id"],
                kind,
                f"刷漏喂投影检出：台账={ledger['status']} 投影={p['proj_status']}",
                now,
            )
            opened += 1 if created else 0
            materialize_miss_projection(conn, ledger, "纠偏", now)
            close_gap(conn, gid, f"刷漏喂投影纠偏：投影{p['proj_status']}→{ledger['status']} 跟页", now)
            closed += 1
            emit(
                conn,
                "投影纠偏",
                f"台账#{ledger['id']} 投影{p['proj_status']}→{ledger['status']} 跟页纠回，缺口#{gid}闭口",
                str(ledger["id"]),
            )
            corrections.append({"台账id": ledger["id"], "从": p["proj_status"], "到": ledger["status"], "缺口id": gid})
        bucket = rows_to_list(conn.execute(_BUCKET_SQL).fetchall())
        return {"纠偏": corrections, "开口缺口": opened, "闭口缺口": closed, "投影桶": bucket}


@router.get("/对读/板/{board_id}")
def align_board(board_id: int):
    # 板号旁读：只读事实表（boards/reset_windows/miss_ledgers/feed_ticks），
    # 不读漏喂投影——旁读不得偷看投影抢赢台账。台账灯取自 miss_ledgers。
    with db() as conn:
        board = row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone())
        win = row_to_dict(
            conn.execute(
                "SELECT * FROM reset_windows WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        miss = row_to_dict(
            conn.execute(
                "SELECT * FROM miss_ledgers WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        last_feed = row_to_dict(
            conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        return {
            "板": board,
            "最近复位窗": win,
            "最近漏喂": miss,
            "台账灯": miss.get("status", "无台账"),
            "旁读来源": "台账(不读投影)",
            "最近节拍": last_feed,
        }
