"""旁读与互证夹具。

板号旁读、复位闩旁读不得偷看投影抢赢台账；
台账灯、关已补、投影桶、写口回执、旁读、事件痕纠偏行、台账缺口要能互证。
"""
from __future__ import annotations

from conftest import (
    bucket,
    close_ledger,
    one,
    open_ledger,
    plant_lag,
    q,
    recover,
    refresh,
    trip,
    try_write,
)


def test_板号旁读不偷看投影(client):
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])  # 投影待补、页已补
    proj_before = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    r = client.get("/api/对读/板/1")
    assert r.status_code == 200
    data = r.json()
    assert data["台账灯"] == "已补"  # 旁读结论取自台账，不被投影待补带偏
    assert data["最近漏喂"]["status"] == "已补"
    assert data["旁读来源"] == "台账(不读投影)"
    assert not any("投影" in k for k in data.keys())  # 旁读不夹带投影字段
    # 旁读过后投影原样（旁读不触发纠偏、不偷写）
    assert one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],)) == proj_before
    assert q("SELECT * FROM miss_gaps") == []


def test_复位闩旁读不偷看投影(client):
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])
    proj_before = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    # 闩全流程（扳闩→恢复）不读旧投影、不动旧投影行
    trip(client, 1)
    new_ledger = one("SELECT * FROM miss_ledgers WHERE board_id=1 AND status='待补'")
    assert new_ledger["id"] != ledger["id"]
    new_proj = one("SELECT * FROM miss_projection WHERE ledger_id=?", (new_ledger["id"],))
    assert new_proj["proj_status"] == "待补" and new_proj["source"] == "同笔物化"
    assert one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],)) == proj_before
    recover(client, 1)
    assert one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],)) == proj_before
    # 闩事件痕只记闩事，不夹投影结论
    assert q("SELECT * FROM latch_events WHERE detail LIKE '%投影%'") == []


def test_互证全链(client):
    """台账灯、关已补钮、投影桶、写口回执、板号旁读、事件痕纠偏行、台账缺口互证。"""
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])

    # ① 灯与桶背离可同时观察：台账页已补，对读投影桶仍待补
    assert one("SELECT status FROM miss_ledgers WHERE id=?", (ledger["id"],))["status"] == "已补"
    assert [b["id"] for b in bucket(client)] == [ledger["id"]]

    # ② 板号旁读站在台账一侧
    assert client.get("/api/对读/板/1").json()["台账灯"] == "已补"

    # ③ 写口回执：放行但据=台账灯，并挂缺口
    w = try_write(client, 1)
    assert w.status_code == 200 and "据=台账灯" in w.json()["note"]
    gap = one("SELECT * FROM miss_gaps WHERE ledger_id=?", (ledger["id"],))
    assert gap["status"] == "开口" and f"缺口#{gap['id']}" in w.json()["note"]

    # ④ 刷漏喂投影纠偏：桶跟页、缺口闭口
    rep = refresh(client)
    assert rep["纠偏"][0]["缺口id"] == gap["id"]
    assert bucket(client) == []
    assert one("SELECT status FROM miss_gaps WHERE id=?", (gap["id"],))["status"] == "闭口"

    # ⑤ 事件痕：开立→闭合→纠偏三行互指，可核
    kinds = [e["kind"] for e in q("SELECT * FROM events ORDER BY id")]
    for k in ("缺口开立", "投影纠偏", "缺口闭合"):
        assert k in kinds
    ev_close = one("SELECT * FROM events WHERE kind='缺口闭合' AND ref=?", (str(gap["id"]),))
    ev_fix = one("SELECT * FROM events WHERE kind='投影纠偏' AND ref=?", (str(ledger["id"]),))
    assert ev_close and ev_fix and f"缺口#{gap['id']}" in ev_fix["detail"]

    # ⑥ 纠偏后写口干净放行，台账行全程未被投影偷写
    assert "手改已补" in one("SELECT detail FROM miss_ledgers WHERE id=?", (ledger["id"],))["detail"]
    w2 = try_write(client, 1)
    assert w2.status_code == 200 and "投影" not in w2.json()["note"].split("据=台账灯")[1]


def test_关已补钮与投影桶同笔互证(client):
    ledger = open_ledger(client, 1)
    r = close_ledger(client, ledger["id"])
    assert r.status_code == 200 and r.json()["status"] == "已补"
    # 关已补一落，灯、桶、旁读三处即一致，无需等刷投影
    assert bucket(client) == []
    assert client.get("/api/对读/板/1").json()["台账灯"] == "已补"
    assert one("SELECT proj_status FROM miss_projection WHERE ledger_id=?", (ledger["id"],))["proj_status"] == "已补"
