from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db, write_db
from app.services.common import (
    MISS_WRITE_GATE,
    emit,
    ensure_gap,
    get_setting,
    miss_gap_kind,
    now_iso,
    row_to_dict,
    rows_to_list,
)

router = APIRouter(tags=["业务写口"])


class WriteIn(BaseModel):
    board_id: int
    payload: str = Field(min_length=1, max_length=200)


@router.get("/写口")
def list_writes(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM write_attempts WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


def _observe_projection_gaps(conn, board_id: int, now: str) -> list[str]:
    """旁路观察投影与台账的背离，挂台账缺口供核。
    只审计、不挡写：挡写结论只认台账灯，投影状态绝不参与放行/拒写判定。"""
    rows = conn.execute(
        """
        SELECT p.ledger_id, p.board_id, p.proj_status, l.status AS ledger_status
        FROM miss_projection p JOIN miss_ledgers l ON l.id = p.ledger_id
        WHERE p.board_id=? AND p.proj_status != l.status
        ORDER BY p.ledger_id
        """,
        (board_id,),
    ).fetchall()
    notes = []
    for r in rows:
        kind = miss_gap_kind(r["ledger_status"])
        gid, _ = ensure_gap(
            conn,
            r["ledger_id"],
            r["board_id"],
            kind,
            f"写口观察：台账={r['ledger_status']} 投影={r['proj_status']}",
            now,
        )
        notes.append(f"台账#{r['ledger_id']}投影={r['proj_status']}({kind},缺口#{gid})")
    return notes


@router.post("/写口/试写")
def try_write(body: WriteIn):
    blocked: tuple[str, str] | None = None  # (挡写码, 说明)
    with write_db() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        gate = get_setting(conn, "miss_write_gate", MISS_WRITE_GATE)
        if gate != MISS_WRITE_GATE:
            # 选定臂只落实了"台账灯"。配置被改成别的臂时宁可拒一切写，
            # 也不按未落实的臂混站出结论。
            raise HTTPException(500, f"挡写臂未落实：miss_write_gate={gate}（已选定{MISS_WRITE_GATE}）")
        now = now_iso()
        win = conn.execute(
            "SELECT * FROM reset_windows WHERE board_id=? AND status='开窗' ORDER BY id DESC LIMIT 1",
            (body.board_id,),
        ).fetchone()
        if win and win["forbid_write"]:
            blocked = ("复位窗禁写", "复位窗内禁业务写")
        elif b["latch_state"] == "已扳闩" and not win:
            blocked = ("已扳闩", "已扳闩，禁止业务写")
        else:
            # 待补挡写只认台账灯（miss_ledgers.status），不读投影做判定。
            open_miss = conn.execute(
                "SELECT id FROM miss_ledgers WHERE board_id=? AND status='待补' ORDER BY id",
                (body.board_id,),
            ).fetchall()
            if open_miss:
                ids = ",".join(f"#{r['id']}" for r in open_miss)
                blocked = ("漏喂待补", f"漏喂待补未收口（台账{ids}），禁业务写")
        gap_notes = _observe_projection_gaps(conn, body.board_id, now)
        suffix = f"；据={MISS_WRITE_GATE}"
        if gap_notes:
            suffix += "；" + "；".join(gap_notes)
        if blocked:
            code, msg = blocked
            cur = conn.execute(
                "INSERT INTO write_attempts(board_id, payload, result, at, note) VALUES (?,?,?,?,?)",
                (body.board_id, body.payload, "拒写", now, f"码={code}；{msg}{suffix}"),
            )
            emit(conn, "拒写", f"板#{body.board_id} 码={code} 据={MISS_WRITE_GATE}", str(cur.lastrowid))
            receipt = row_to_dict(
                conn.execute("SELECT * FROM write_attempts WHERE id=?", (cur.lastrowid,)).fetchone()
            )
        else:
            cur = conn.execute(
                "INSERT INTO write_attempts(board_id, payload, result, at, note) VALUES (?,?,?,?,?)",
                (body.board_id, body.payload, "写成", now, f"码=放行{suffix}"),
            )
            emit(conn, "业务写", f"板#{body.board_id} 写成 据={MISS_WRITE_GATE}", str(cur.lastrowid))
            receipt = row_to_dict(
                conn.execute("SELECT * FROM write_attempts WHERE id=?", (cur.lastrowid,)).fetchone()
            )
    # 拒写回执随事务提交落库（留痕可互证），再在事务外以 409 告知调用方。
    if blocked:
        code, msg = blocked
        raise HTTPException(409, f"码={code}；据={MISS_WRITE_GATE}；{msg}")
    return receipt
