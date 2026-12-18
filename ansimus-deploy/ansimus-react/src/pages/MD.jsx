import { read, run, across, LEV, nice, pc, n0, rs, sg, reading, STL, STC, WHEN, MOVE, MDX } from "../engine/engine";
import { decisions, whenIdx, useTick } from "../store";
import { Clock, Link } from "../components/ui";

export default function MD() {
  useTick();
  const B = read(), L = B.L, a = B.six, k = B.nps.length - 1, base = run(B, {}), by = {}; decisions().forEach((d) => { by[d.chair] = d; });
  const T = WHEN[whenIdx()], RD = {}, esc8 = [], seen = {};
  ["finance", "ops", "commercial"].forEach((c) => { if (by[c]) { RD[c] = reading(by[c], T); RD[c].parts.forEach((r) => { const x = MDX[r.p] && MDX[r.p][T]; if (x && !seen[r.p]) { seen[r.p] = 1; esc8.push(x); } }); } });
  const F = [
    { id: "finance", name: "Finance", who: "Kavita", role: "Finance Director", to: "/finance", kpi: "Operating income a month", v: rs(L.OperatingIncome_000s), was: "was " + rs(a.OperatingIncome_000s) + " six months ago", say: "The owners' recovery numbers overlap. She is netting them into a forecast she can defend.", prop: "A forecast on the cost commitments", eff: sg(run(B, LEV.costFirst).oi - base.oi, rs) + " a month" },
    { id: "ops", name: "Operations", who: "Arjun", role: "Operations Director", to: "/ops", kpi: "Gross margin", v: pc(L.GrossMargin_pct), was: "was " + pc(a.GrossMargin_pct) + " six months ago", say: n0(B.prodShare) + "% of the fall in operating margin sits in the cost to make.", prop: "Hold the cost to make and reprice the steel supply", eff: sg(run(B, LEV.opsBoth).oi - base.oi, rs) + " a month" },
    { id: "commercial", name: "Commercial", who: "Anita", role: "Commercial Director", to: "/commercial", kpi: "Net revenue retention", v: pc(L.NRR_pct), was: "was " + pc(a.NRR_pct) + " six months ago", say: "Net Promoter Score has fallen " + n0(B.nps[0] - B.nps[k]) + " points since " + nice(B.r[0].Period) + ". New accounts are hiding the leak.", prop: "Interview the detractors, then fix the cause", eff: sg(run(B, LEV.interviews).rev - base.rev, rs) + " revenue a month" },
  ];
  const A = across(B);
  const Sec = ({ n, title, children }) => <section className="ax-step-box"><div className="ax-step-head"><span className="ax-num">{n}</span><div><h2>{title}</h2></div></div>{children}</section>;
  return (
    <div className="ax-decision">
      <Clock label="The point in the quarter" />
      <Sec n={1} title="Each function at a glance">
        <div className="ax-fn">
          {F.map((f) => { const d = by[f.id]; return (
            <Link key={f.id} to={f.to} className="ax-fn-card">
              <span className={"ax-chip " + (d ? "best" : "base")}>{d ? "Committed" : "Not committed yet"}</span>
              {d && T > 0 && <span className={"ax-st " + STC[RD[f.id].st]} style={{ alignSelf: "flex-start" }}>{STL[RD[f.id].st]}</span>}
              <h3>{f.name}</h3><small>{f.who}, {f.role}</small>
              <div className="ax-fn-kpi"><b>{f.v}</b><span>{f.kpi}<br />{f.was}</span></div>
              <p>{f.say}</p><span className="go">Open {f.name} →</span>
            </Link>); })}
        </div>
      </Sec>
      <Sec n={2} title="What each director has committed to">
        <div className="ax-tablewrap"><table className="ax-t">
          <thead><tr><th>Owner</th><th className="l">Commitment</th><th>Expected effect</th><th className="l">How it is playing out</th><th className="l">What AnsimusAi found</th><th className="l">Review</th></tr></thead>
          <tbody>{F.map((f) => { const d = by[f.id], R = RD[f.id]; return (
            <tr key={f.id}>
              <td><b>{f.who}</b><br /><span style={{ color: "var(--muted)", fontSize: 12 }}>{f.role}</span></td>
              <td className="l">{d ? <b>{d.action}</b> : <><span style={{ color: "var(--muted)" }}>Nothing committed yet. The system suggests</span><br />{f.prop}</>}</td>
              <td>{d ? d.effect : f.eff}</td>
              <td className="l">{d ? <><span className={"ax-st " + STC[R.st]}>{STL[R.st]}</span><br /><span style={{ fontSize: 12, color: "var(--muted)" }}>{T ? n0(R.earn) + "% in place of " + n0(R.plan) + "% planned" : "Committed " + d.at}</span></> : <span className="ax-st none">Awaiting {f.who}</span>}</td>
              <td className="l">{d ? (T ? (R.parts.length > 1 ? MOVE[R.worst.p][0] + ". " : "") + (R.worst.say || "") : "Tracking set up. The first item is due in week " + R.first + ".") : ""}</td>
              <td className="l">{d ? d.check : ""}</td>
            </tr>); })}</tbody>
        </table></div>
      </Sec>
      <Sec n={3} title="Where the Managing Director is needed">
        <ul className="ax-collide" style={{ fontSize: 15 }}>
          {esc8.map((x, i) => <li key={"e" + i} className="cue"><span className="ax-chip best">From the cues</span> <span dangerouslySetInnerHTML={{ __html: x }} /></li>)}
          <li><b>Admin freeze.</b> Exceptions to the hold on new roles are signed by the Managing Director.</li>
          {A.clash.map((c, i) => <li key={i}><b>A shared resource.</b> The {c[0].toLowerCase()} is needed by {c[1].length} commitments in the same quarter. One of them may have to wait.</li>)}
          <li><b>A second price rise.</b> Not recommended on any screen. The data holds no price history, and the cost rise would stay in place.</li>
        </ul>
      </Sec>
    </div>
  );
}
