from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND))

# app 导入即播种；种子库指到临时目录，避免污染仓库 data/。
os.environ.setdefault("BARKLATCH_DB", str(Path(tempfile.mkdtemp(prefix="barklatch-seed-")) / "seed.db"))
# 测试环境 fsync 极慢（WSL2），关掉 synchronous 提速；锁与原子性语义不变。
os.environ.setdefault("BARKLATCH_SYNC", "OFF")

import app.db as dbmod  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import ensure_defaults, seed_if_empty  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """每测一库：三板块种子 + 已选定挡写臂（台账灯）。"""
    dbfile = tmp_path / "test.db"
    monkeypatch.setattr(dbmod, "DB_PATH", dbfile)
    seed_if_empty()
    ensure_defaults()
    yield TestClient(app)


# ---------- 直读/直写工具（断言与夹具种植用） ----------

def q(sql, args=()):
    conn = dbmod.connect()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def one(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def exec_sql(sql, args=()):
    conn = dbmod.connect()
    try:
        return conn.execute(sql, args).rowcount
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------- 场景夹具 ----------

def trip(client, board_id=1, reason="测试漏喂"):
    r = client.post("/api/闩/扳闩", json={"board_id": board_id, "reason": reason})
    assert r.status_code == 200, r.text
    return r.json()


def recover(client, board_id=1):
    r = client.post("/api/闩/恢复", json={"board_id": board_id, "reason": "测试恢复"})
    assert r.status_code == 200, r.text
    return r.json()


def open_ledger(client, board_id=1):
    """扳闩再恢复：留下一条待补台账（投影同笔待补），板回到可写状态。"""
    trip(client, board_id)
    recover(client, board_id)
    row = one("SELECT * FROM miss_ledgers WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,))
    assert row and row["status"] == "待补"
    return row


def plant_lag(ledger_id):
    """手改台账为已补但不刷投影 → 投影待补、页已补（脏桶）。"""
    exec_sql(
        "UPDATE miss_ledgers SET status='已补', closed_at=?, detail=detail||' | 手改已补' WHERE id=?",
        (_now(), ledger_id),
    )


def plant_ahead(ledger_id):
    """手改投影为已补但台账仍待补 → 投影超前。"""
    exec_sql(
        "UPDATE miss_projection SET proj_status='已补', source='手改投影' WHERE ledger_id=?",
        (ledger_id,),
    )


def bucket(client):
    return client.get("/api/对读").json()["待补漏喂"]


def try_write(client, board_id=1, payload="cfg=1"):
    return client.post("/api/写口/试写", json={"board_id": board_id, "payload": payload})


def refresh(client):
    r = client.post("/api/对读/刷漏喂投影")
    assert r.status_code == 200, r.text
    return r.json()


def close_ledger(client, ledger_id):
    return client.post("/api/漏喂/关闭", json={"ledger_id": ledger_id, "note": "已补"})
