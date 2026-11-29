"""并发夹具：两人同时关待补与刷投影、写口与刷投影并发半截。

写路径一律 BEGIN IMMEDIATE 串行化：并发不收半截脏，结论可重复。
"""
from __future__ import annotations

import threading

from conftest import (
    bucket,
    close_ledger,
    exec_sql,
    one,
    open_ledger,
    plant_lag,
    q,
    refresh,
    try_write,
)


def _run_parallel(**named_fns):
    barrier = threading.Barrier(len(named_fns))
    out = {}

    def make(name, fn):
        def run():
            barrier.wait()
            try:
                out[name] = ("ok", fn())
            except Exception as e:  # noqa: BLE001
                out[name] = ("err", e)

        return threading.Thread(target=run)

    threads = [make(n, f) for n, f in named_fns.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return out


def test_两人同时关待补(client):
    ledger = open_ledger(client, 1)
    out = _run_parallel(
        甲=lambda: close_ledger(client, ledger["id"]),
        乙=lambda: close_ledger(client, ledger["id"]),
    )
    codes = sorted(out[k][1].status_code for k in ("甲", "乙"))
    assert codes == [200, 409]  # 恰一人关成，另一人收到"台账已关闭"
    assert one("SELECT status FROM miss_ledgers WHERE id=?", (ledger["id"],))["status"] == "已补"
    proj = one("SELECT * FROM miss_projection WHERE ledger_id=?", (ledger["id"],))
    assert proj["proj_status"] == "已补"
    assert bucket(client) == []


def test_两人同时关待补与刷投影(client):
    ledger = open_ledger(client, 1)
    out = _run_parallel(
        关甲=lambda: close_ledger(client, ledger["id"]),
        关乙=lambda: close_ledger(client, ledger["id"]),
        刷=lambda: refresh(client),
    )
    codes = sorted(out[k][1].status_code for k in ("关甲", "关乙"))
    assert codes == [200, 409]
    assert out["刷"][0] == "ok"
    # 无论刷投影插在哪一笔前后，最终灯桶一致、无半截脏
    assert one("SELECT status FROM miss_ledgers WHERE id=?", (ledger["id"],))["status"] == "已补"
    assert one("SELECT proj_status FROM miss_projection WHERE ledger_id=?", (ledger["id"],))["proj_status"] == "已补"
    assert bucket(client) == []
    assert q("SELECT * FROM miss_gaps WHERE status='开口'") == []


def test_写口与刷投影并发半截(client):
    ledger = open_ledger(client, 1)
    plant_lag(ledger["id"])
    before = one("SELECT * FROM miss_ledgers WHERE id=?", (ledger["id"],))
    for round_ in range(5):
        if round_:
            # 每轮重新制造"投影待补、页已补"脏桶
            exec_sql("UPDATE miss_projection SET proj_status='待补', source='手改投影' WHERE ledger_id=?", (ledger["id"],))
        out = _run_parallel(
            写=lambda: try_write(client, 1),
            刷=lambda: refresh(client),
        )
        assert out["写"][0] == "ok" and out["刷"][0] == "ok"
        w = out["写"][1]
        # 写口结论只认台账灯：页已补 → 放行，与刷投影跑到哪一半无关
        assert w.status_code == 200, w.text
        assert "据=台账灯" in w.json()["note"]
        # 每轮结束投影都必须收敛到台账，不留半截脏桶
        assert one("SELECT proj_status FROM miss_projection WHERE ledger_id=?", (ledger["id"],))["proj_status"] == "已补"
        assert bucket(client) == []
        assert q("SELECT * FROM miss_gaps WHERE status='开口'") == []
    # 全程投影不得偷写台账
    assert one("SELECT * FROM miss_ledgers WHERE id=?", (ledger["id"],)) == before
    # 每轮背离都留有可核痕迹（纠偏行不少于轮数）
    assert one("SELECT COUNT(*) c FROM events WHERE kind='投影纠偏'")["c"] >= 5
