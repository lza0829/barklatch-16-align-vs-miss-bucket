import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Align() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [rep, setRep] = useState(null);

  const load = async () => {
    setErr("");
    try {
      setData(await api.align());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const refreshProjection = async () => {
    setErr("");
    setRep(null);
    try {
      const r = await api.refreshMissProjection();
      setRep(r);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  return (
    <div className="page">
      <h1>对读屏</h1>
      <p className="sub">
        板卡闩态、开窗、待补漏喂投影桶、台账缺口与近写口放在同一屏互证。待补挡写只认台账灯（已选定，不再选型）；
        投影背离台账时用「刷漏喂投影」单向纠偏跟页，投影永不回写台账。
      </p>
      <div className="panel">
        <div className="row">
          <button className="ghost" onClick={load}>
            刷新对读
          </button>
          <button onClick={refreshProjection}>刷漏喂投影</button>
          {data && <span className="tag open">挡写依据：{data.挡写臂}</span>}
        </div>
        {err && <div className="err">{err}</div>}
        {rep && (
          <div className="ok">
            纠偏 {rep.纠偏?.length || 0} 处（新开缺口 {rep.开口缺口}，闭口缺口 {rep.闭口缺口}）
            {rep.纠偏?.map((c) => (
              <div key={c.台账id} className="mono">
                台账#{c.台账id}：投影 {c.从} → {c.到}
                {c.缺口id ? `（缺口#${c.缺口id} 已闭口）` : ""}
              </div>
            ))}
          </div>
        )}
      </div>
      {data && (
        <>
          <div className="panel">
            <h3>板卡投影</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>名称</th>
                  <th>闩态</th>
                  <th>世代</th>
                  <th>最后喂狗</th>
                </tr>
              </thead>
              <tbody>
                {data.板卡投影?.map((b) => (
                  <tr key={b.id}>
                    <td className="mono">{b.id}</td>
                    <td>{b.name}</td>
                    <td>
                      <span className={`tag ${b.latch_state === "开闩" ? "open" : "tripped"}`}>{b.latch_state}</span>
                    </td>
                    <td className="mono">{b.feed_generation}</td>
                    <td className="mono">{b.last_feed_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>待补漏喂投影桶 · {data.待补漏喂?.length || 0}</h3>
            <table>
              <thead>
                <tr>
                  <th>台账ID</th>
                  <th>板</th>
                  <th>详情</th>
                  <th>投影戳</th>
                  <th>来源</th>
                </tr>
              </thead>
              <tbody>
                {(data.待补漏喂 || []).map((m) => (
                  <tr key={m.id}>
                    <td className="mono">{m.id}</td>
                    <td className="mono">{m.board_id}</td>
                    <td>{m.detail}</td>
                    <td className="mono">{m.stamped_at}</td>
                    <td className="mono">{m.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>台账缺口 · {data.台账缺口?.length || 0}</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>台账</th>
                  <th>板</th>
                  <th>类型</th>
                  <th>状态</th>
                  <th>开立</th>
                  <th>关闭</th>
                </tr>
              </thead>
              <tbody>
                {(data.台账缺口 || []).map((g) => (
                  <tr key={g.id}>
                    <td className="mono">{g.id}</td>
                    <td className="mono">{g.ledger_id}</td>
                    <td className="mono">{g.board_id}</td>
                    <td>{g.kind}</td>
                    <td>
                      <span className={`tag ${g.status === "开口" ? "tripped" : "open"}`}>{g.status}</span>
                    </td>
                    <td className="mono">{g.opened_at}</td>
                    <td className="mono">{g.closed_at || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>开窗投影 · {data.开窗投影?.length || 0}</h3>
            <pre className="mono" style={{ whiteSpace: "pre-wrap", color: "#cbb79a", margin: 0 }}>
              {JSON.stringify(data.开窗投影 || [], null, 2)}
            </pre>
          </div>
        </>
      )}
    </div>
  );
}
