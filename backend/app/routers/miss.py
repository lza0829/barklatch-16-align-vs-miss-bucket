from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, write_db
from app.services.common import emit, materialize_miss_projection, now_iso, row_to_dict, rows_to_list

router = APIRouter(tags=["漏喂台账"])


class CloseIn(BaseModel):
    ledger_id: int
    note: str = "已补"


@router.get("/漏喂")
def list_miss(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM miss_ledgers ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM miss_ledgers WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


@router.post("/漏喂/关闭")
def close_miss(body: CloseIn):
    # 台账状态改写与漏喂投影物化同笔：要么一起落，要么一起回滚，
    # 不存在"页已补而投影仍待补"的半截关。
    with write_db() as conn:
        row = conn.execute("SELECT * FROM miss_ledgers WHERE id=?", (body.ledger_id,)).fetchone()
        if not row:
            raise HTTPException(404, "台账不存在")
        now = now_iso()
        cur = conn.execute(
            "UPDATE miss_ledgers SET status='已补', closed_at=?, detail=? WHERE id=? AND status='待补'",
            (now, f"{row['detail']} | {body.note}", body.ledger_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(409, "台账已关闭")
        updated = conn.execute("SELECT * FROM miss_ledgers WHERE id=?", (body.ledger_id,)).fetchone()
        materialize_miss_projection(conn, updated, "同笔物化", now)
        emit(conn, "漏喂关闭", f"台账#{body.ledger_id} 已补，投影同笔跟页", str(body.ledger_id))
        return row_to_dict(updated)
