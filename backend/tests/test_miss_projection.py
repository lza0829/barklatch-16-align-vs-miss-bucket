"""漏喂投影物化与同笔/纠偏夹具。

覆盖：扳闩同笔物化、关已补同笔跟页（已补单不挂待补）、半截脏漏喂回滚、
手改台账后再刷投影、先刷投影再关待补、投影超前纠偏、对读纯读不纠偏、老库回填。
"""
from __future__ import annotations

import pytest
from conftest import (
    bucket,
    close_ledger,
    exec_sql,
    one,
    open_ledger,
    plant_ahead,
    plant_lag,
    q,
    refresh,
    trip,
)


def test_扳闩同笔物化投影(client):
    trip(client, 1)
    ledger = one("SELECT * FROM miss_ledgers WHERE board_id=1")
    proj = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    assert ledger["status"] == "待补"
    assert proj and proj["proj_status"] == "待补"
    assert proj["source"] == "同笔物化"
    assert proj["stamped_at"] == ledger["opened_at"]
    assert [b["id"] for b in bucket(client)] == [ledger["id"]]


def test_关已补同笔投影跟页_已补单不挂待补(client):
    ledger = open_ledger(client, 1)
    r = close_ledger(client, ledger["id"])
    assert r.status_code == 200, r.text
    proj = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    assert proj["proj_status"] == "已补"
    assert proj["source"] == "同笔物化"
    assert proj["closed_at"] == r.json()["closed_at"]
    assert bucket(client) == []  # 已补单投影不再挂待补


def test_半截脏漏喂回滚(client, monkeypatch):
    ledger = open_ledger(client, 1)

    def boom(*a, **k):
        raise RuntimeError("断供：模拟半截关")

    monkeypatch.setattr("app.routers.miss.emit", boom)
    with pytest.raises(RuntimeError):
        close_ledger(client, ledger["id"])
    # 台账与投影必须一起回滚，不许出现"页已补而投影待补"的半截
    assert one("SELECT status FROM miss_ledgers WHERE id=?", (ledger["id"],))["status"] == "待补"
    assert one("SELECT proj_status FROM miss_projection WHERE ledger_id=?", (ledger["id"],))["proj_status"] == "待补"
    assert q("SELECT * FROM events WHERE kind='漏喂关闭'") == []
    assert bucket(client)[0]["id"] == ledger["id"]


def test_手改台账后再刷漏喂投影_纠偏跟页(client):
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])  # 手改台账：页已补，投影仍待补
    assert [b["id"] for b in bucket(client)] == [ledger["id"]]  # 脏桶可见
    before = one("SELECT * FROM miss_ledgers WHERE id=?", (ledger["id"],))

    rep = refresh(client)
    assert rep["纠偏"] == [{"台账id": ledger["id"], "从": "待补", "到": "已补", "缺口id": rep["纠偏"][0]["缺口id"]}]
    assert rep["闭口缺口"] == 1
    proj = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    assert proj["proj_status"] == "已补" and proj["source"] == "纠偏"
    assert bucket(client) == []
    # 投影不得偷写成台账：纠偏前后台账行一字未动
    after = one("SELECT * FROM miss_ledgers WHERE id=?", (ledger["id"],))
    assert after == before
    # 事件痕投影纠偏行 + 缺口闭口可核
    assert one("SELECT * FROM events WHERE kind='投影纠偏' AND ref=?", (str(ledger["id"]),))
    gap = one("SELECT * FROM miss_gaps WHERE ledger_id=?", (ledger["id"],))
    assert gap["kind"] == "投影滞后" and gap["status"] == "闭口" and gap["closed_at"]


def test_先刷投影再关待补_不留脏(client):
    ledger = open_ledger(client, 1)
    rep = refresh(client)  # 先刷：无背离，零纠偏
    assert rep["纠偏"] == [] and rep["开口缺口"] == 0
    r = close_ledger(client, ledger["id"])  # 再关：同笔跟页
    assert r.status_code == 200
    assert bucket(client) == []
    assert q("SELECT * FROM miss_gaps") == []


def test_投影超前也纠偏_投影不抢赢(client):
    ledger = open_ledger(client, 1)
    plant_ahead(ledger["id"])  # 台账待补、投影已补
    assert bucket(client) == []  # 投影桶被手改成空
    rep = refresh(client)
    assert rep["纠偏"][0]["从"] == "已补" and rep["纠偏"][0]["到"] == "待补"
    proj = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    assert proj["proj_status"] == "待补"  # 投影被纠回台账，而非台账被偷改
    assert one("SELECT status FROM miss_ledgers WHERE id=?", (ledger["id"],))["status"] == "待补"
    gap = one("SELECT * FROM miss_gaps WHERE ledger_id=?", (ledger["id"],))
    assert gap["kind"] == "投影超前" and gap["status"] == "闭口"
    assert [b["id"] for b in bucket(client)] == [ledger["id"]]


def test_对读纯读不纠偏不开缺口(client):
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])
    data = client.get("/api/对读").json()
    assert [b["id"] for b in data["待补漏喂"]] == [ledger["id"]]  # 脏桶如实呈现
    assert data["台账缺口"] == []  # 纯读不开缺口，检出归写口观察与刷投影
    assert data["挡写臂"] == "台账灯"


def test_老库回填投影(client):
    # 模拟老库：直接插台账行（无投影行），ensure_defaults 应回填
    exec_sql("INSERT INTO miss_ledgers(board_id, status, opened_at, detail) VALUES (2,'待补','2026-01-01T00:00:00+00:00','老库遗留')")
    from app.seed import ensure_defaults

    ensure_defaults()
    proj = one("SELECT p.* FROM miss_projection p JOIN miss_ledgers l ON l.id=p.ledger_id WHERE l.detail='老库遗留'")
    assert proj and proj["proj_status"] == "待补" and proj["source"] == "回填"
    assert [b["id"] for b in bucket(client)] == [proj["ledger_id"]]
