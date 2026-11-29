"""写口待补挡写夹具：选定臂=台账灯。

核心对照断言（两臂结论必须可区分、不得混站）：
- 投影待补、页已补 → 本臂放行（据=台账灯）；另一臂（投影戳）在此必挡——本臂断不可挡。
- 台账待补、投影已补 → 本臂挡写（据=台账灯）；投影不得偷写成台账抢赢。
"""
from __future__ import annotations

from conftest import (
    bucket,
    close_ledger,
    one,
    open_ledger,
    plant_ahead,
    plant_lag,
    q,
    recover,
    refresh,
    trip,
    try_write,
)


def test_挡写臂已选定台账灯(client):
    settings = {s["key"]: s["value"] for s in client.get("/api/板规").json()}
    assert settings["miss_write_gate"] == "台账灯"
    assert client.get("/api/对读").json()["挡写臂"] == "台账灯"


def test_挡写臂被篡改时拒写不混站(client):
    r = client.post("/api/板规", json={"key": "miss_write_gate", "value": "投影戳"})
    assert r.status_code == 200
    w = try_write(client, 1)
    assert w.status_code == 500
    assert "挡写臂未落实" in w.json()["detail"]
    assert q("SELECT * FROM write_attempts") == []  # 未按任何臂下结论，不留混站回执


def test_台账待补_写口挡写(client):
    ledger = open_ledger(client, 1)
    w = try_write(client, 1)
    assert w.status_code == 409
    assert "码=漏喂待补" in w.json()["detail"] and "据=台账灯" in w.json()["detail"]
    row = one("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 1")
    assert row["result"] == "拒写" and f"台账#{ledger['id']}" in row["note"]


def test_复位窗禁写_拒写留痕(client):
    trip(client, 1)  # 开窗禁写中
    w = try_write(client, 1)
    assert w.status_code == 409 and "码=复位窗禁写" in w.json()["detail"]
    rows = q("SELECT * FROM write_attempts WHERE board_id=1")
    assert len(rows) == 1 and rows[0]["result"] == "拒写"  # 拒写回执已落库（不再被回滚）


def test_投影待补页已补_写口放行据台账灯(client):
    """对照断言·放行侧：投影待补、页已补 → 放行，且回执标明据=台账灯。"""
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])
    assert [b["id"] for b in bucket(client)] == [ledger["id"]]  # 投影仍待补
    w = try_write(client, 1)
    assert w.status_code == 200, w.text  # 本臂放行；若按投影戳臂此处必挡——不得混站
    row = w.json()
    assert row["result"] == "写成"
    assert "码=放行" in row["note"] and "据=台账灯" in row["note"]
    assert "投影=待补" in row["note"] and "投影滞后" in row["note"]  # 背离被观察记录
    gap = one("SELECT * FROM miss_gaps WHERE ledger_id=?", (ledger["id"],))
    assert gap["kind"] == "投影滞后" and gap["status"] == "开口"
    assert f"缺口#{gap['id']}" in row["note"]


def test_台账待补投影已补_写口挡写_投影不抢赢(client):
    """对照断言·挡写侧：台账待补、投影已补 → 挡写；投影已补不得偷赢台账。"""
    ledger = open_ledger(client, 1)
    plant_ahead(ledger["id"])
    assert bucket(client) == []  # 投影桶已空
    w = try_write(client, 1)
    assert w.status_code == 409  # 台账灯说待补就必须挡
    assert "码=漏喂待补" in w.json()["detail"] and "据=台账灯" in w.json()["detail"]
    row = one("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 1")
    assert row["result"] == "拒写" and "投影超前" in row["note"]
    gap = one("SELECT * FROM miss_gaps WHERE ledger_id=?", (ledger["id"],))
    assert gap["kind"] == "投影超前" and gap["status"] == "开口"


def test_台账缺口关闭后再点写(client):
    """缺口关闭前后各点写一次：两次都只听台账灯（投影永不领先挡写）。"""
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])
    w1 = try_write(client, 1)  # 缺口开口中：放行（据台账灯），并挂缺口
    assert w1.status_code == 200 and "投影滞后" in w1.json()["note"]
    gap = one("SELECT * FROM miss_gaps WHERE ledger_id=?", (ledger["id"],))
    assert gap["status"] == "开口"
    refresh(client)  # 纠偏跟页，缺口闭口
    assert one("SELECT status FROM miss_gaps WHERE id=?", (gap["id"],))["status"] == "闭口"
    w2 = try_write(client, 1)  # 缺口关闭后再点写：干净放行
    assert w2.status_code == 200
    assert "据=台账灯" in w2.json()["note"] and "投影" not in w2.json()["note"].split("据=台账灯")[1]


def test_缺口闭合后投影不能再领先挡写(client):
    """缺口闭口后再来新待补：挡写仍只听台账灯，与投影桶状态无关。"""
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])
    try_write(client, 1)
    refresh(client)
    assert one("SELECT COUNT(*) c FROM miss_gaps WHERE status='开口'")["c"] == 0
    # 新一轮待补：台账灯亮 → 挡
    ledger2 = open_ledger(client, 1)
    w = try_write(client, 1)
    assert w.status_code == 409 and "码=漏喂待补" in w.json()["detail"]
    # 手改投影超前（桶空）也不放行：投影永不领先
    plant_ahead(ledger2["id"])
    assert bucket(client) == []
    assert try_write(client, 1).status_code == 409
    # 台账关已补 → 放行
    assert close_ledger(client, ledger2["id"]).status_code == 200
    assert try_write(client, 1).status_code == 200


def test_三条入口各自复现(client):
    # 入口一：台账关已补 —— 同笔跟页，桶与灯一致
    l1 = open_ledger(client, 1)
    assert close_ledger(client, l1["id"]).status_code == 200
    assert bucket(client) == []
    assert try_write(client, 1).status_code == 200

    # 入口二：对读刷漏喂投影 —— 手改脏桶后纠偏跟页
    l2 = open_ledger(client, 2)
    plant_lag(l2["id"])
    rep = refresh(client)
    assert rep["纠偏"][0]["台账id"] == l2["id"]
    assert bucket(client) == []

    # 入口三：写口试挡写 —— 回执自带据=台账灯与缺口戳
    l3 = open_ledger(client, 3)
    plant_lag(l3["id"])
    w = try_write(client, 3)
    assert w.status_code == 200 and "据=台账灯" in w.json()["note"]
    assert one("SELECT * FROM miss_gaps WHERE ledger_id=? AND status='开口'", (l3["id"],))


def test_复位窗与闩判定不受漏喂臂影响(client):
    # 闩投影已扳判定另题：复位窗/扳闩挡写路径保持原语义
    trip(client, 1)
    w = try_write(client, 1)
    assert w.status_code == 409 and "码=复位窗禁写" in w.json()["detail"]
    recover(client, 1)
    trip(client, 1)
    from conftest import exec_sql

    exec_sql("UPDATE reset_windows SET status='关窗' WHERE board_id=1 AND status='开窗'")
    w = try_write(client, 1)
    assert w.status_code == 409 and "码=已扳闩" in w.json()["detail"]
