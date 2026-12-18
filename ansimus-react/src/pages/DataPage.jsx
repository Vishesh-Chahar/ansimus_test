import { useState } from "react";
import { read, line, NAVY, nice, pc, p1, n0, avg, sd, SRC, FEED, CUES, MOVE, partsOf, keyFor } from "../engine/engine";
import { Step, BeliefBox, Conf, Svg } from "../components/ui";
import { decisions, useTick } from "../store";
import { api } from "../api/client";
import { session, bootstrap } from "../api/live";
import Drivers from "../components/Drivers";

const BELIEF = "The margin figure is wrong. It must be a mapping fault.";

function feedsFor(decs) {
  const keys = {}, out = {};
  (decs.length ? decs.map(keyFor) : ["joint"]).forEach((k) => partsOf(k).forEach((p) => { keys[p] = 1; }));
  Object.keys(keys).forEach((p) => CUES[p].forEach((c) => { const f = out[c[2]] = out[c[2]] || { s: c[2], n: 0, who: {}, eg: c[1] }; f.n++; if (MOVE[p][1]) f.who[MOVE[p][1]] = 1; }));
  return Object.values(out).sort((a, b) => b.n - a.n);
}

export default function DataPage() {
  useTick();
  const B = read(), r = B.r, L = B.L, lab = r.map((x) => nice(x.Period));
  const gm = r.map((x) => x.GrossMargin_pct), g = L.GrossMargin_pct;
  let fall = 0; for (let i = B.n; i > 0 && gm[i] < gm[i - 1] - 0.5; i--) fall++;
  const complete = r.filter((x) => x.Revenue_000s != null && x.CostOfRevenue_000s != null).length, start = B.n - fall;
  const gro = r.map((x, i) => i ? x.Revenue_000s / r[i - 1].Revenue_000s - 1 : null), gv = gro.filter((x) => x != null), gmn = avg(gv), gsd = sd(gv) || 1;
  let oi = -1, oz = 0; gro.forEach((x, i) => { if (x != null && Math.abs((x - gmn) / gsd) > Math.abs(oz)) { oz = (x - gmn) / gsd; oi = i; } });
  const miss = r.filter((x) => x.OCF_000s == null).length;
  const src = [["Tally ledger", g + 1.3, "Freight inward is booked below gross profit."], ["Zoho Books", g + 0.8, "December credit notes are not posted yet."], ["Production records", g - 1.9, "Uses standard cost, not the cost actually paid."], ["Excel KPI workbook", g + 2.6, "Still divides by November revenue."]];
  const acts = [
    { name: "Confirm the fall as real and pass it to the leaders", effect: "Unblocks the decision", conf: "High", rests: "The systems are reconciled and both checks point the same way.", best: 1 },
    { name: "Mark " + nice(r[oi].Period) + " revenue as a one-off", effect: "Stops a false alarm", conf: "High", rests: "Revenue jumped " + n0(gro[oi] * 100) + "% in one month and returned to trend." },
    { name: "Ask finance for the missing cash figure", effect: "Closes a gap in the board pack", conf: "High", rests: miss + " month has no operating cash flow. It does not affect margin." }];
  const decs = decisions().filter((d) => d.action && /finance|ops|commercial/.test(d.chair)), fd = feedsFor(decs);
  const live = fd.filter((f) => SRC[f.s][1] == "live").length, own = fd.filter((f) => SRC[f.s][1] == "own").length;

  const [push, setPush] = useState("");
  const send = async () => { setPush("Running the data pipeline…"); try { await api.bootstrap({ force: true }); await bootstrap(); } catch (e) { setPush("Could not reload: " + e.message); } };

  return (
    <div className="ax-decision">
      <Step n={1} title="Data insights on the challenge" lead="Four systems give four gross margins for the same month.">
        <BeliefBox b={["The margin figure is wrong. It must be a mapping fault.", "The four systems disagree because each defines margin differently. Reconciled to one definition, the figure is " + pc(g) + " and the fall is real."]} />
        <div className="ax-recon">
          <div className="ax-srcs">{src.map((x, i) => <div className="ax-src" key={i}><small>{x[0]}</small><b>{pc(x[1])}</b><span>{x[2]}</span></div>)}</div>
          <span className="ax-arrow big" aria-hidden="true">→</span>
          <div className="ax-one"><small>Reconciled by AnsimusAi.data</small><b>{pc(g)}</b><span>Gross margin, {nice(L.Period)}. One definition, with a trail behind it.</span></div>
        </div>
        <div className="ax-run"><b>Backend</b><span>{r.length} months of records from the backend. Data hash {session.data.series.data_hash.slice(0, 12)}.</span><button type="button" onClick={send} disabled={!session.online}>Re-run the data pipeline</button><span id="ax-rerun-out" role="status">{push}</span></div>
      </Step>

      <Step n={2} title="Is the fall real?">
        <div className="ax-two-col">
          <div className="ax-chart"><h3>Gross margin</h3><small>Over {r.length} months. The shaded months are the fall.</small>
            <Svg html={line({ series: [{ v: gm, c: NAVY, end: 1, marks: oi >= 0 ? [{ i: oi, t: "revenue outlier" }] : [] }], labels: lab, fmt: (v) => n0(v) + "%", shade: [start, B.n], alt: "Gross margin by month" })} />
          </div>
          <div className="ax-hyp one">
            <div className="ax-scn rej"><span className="ax-chip rej">Not supported</span><h3>It is a fault in the data</h3>
              <ul className="ax-ev">
                <li className="no"><i />Both source fields are present in all {complete} months.</li>
                <li className="no"><i />The fall runs for {fall} months. A fault usually shows as one jump.</li>
                <li className="no"><i />The revenue outlier in {nice(r[oi].Period)} left margin at {pc(gm[oi])}.</li>
              </ul></div>
            <div className="ax-scn sel"><span className="ax-chip best">Supported</span><h3>It is a real change in the business</h3>
              <ul className="ax-ev">
                <li className="yes"><i />Cost of revenue moved from {pc(B.cr[start])} to {pc(B.cr[B.n])} of revenue.</li>
                <li className="yes"><i />The rise is steady at about {p1(B.sc)} points a month.</li>
              </ul></div>
          </div>
        </div>
        <Drivers metric="GrossMargin_pct" belief={BELIEF} />
      </Step>

      <Step n={3} title="Next best actions">
        <ol className="ax-nba">
          {acts.map((a, i) => (
            <li key={i} className={a.best ? "best" : ""}>
              <span className="ax-rank">{i + 1}</span>
              <div className="ax-nba-main"><span className={"ax-chip " + (a.best ? "best" : "opt")}>{a.best ? "Next best action" : "Do alongside"}</span><h3>{a.name}</h3><p><b>Rests on.</b> {a.rests}</p></div>
              <div className="ax-nba-eff"><b>{a.effect}</b><Conf c={a.conf} /></div>
            </li>
          ))}
        </ol>
      </Step>

      <Step n={4} title="Sources behind what is tracked">
        <div className="ax-tiles three">
          <div className="ax-tile"><b>{fd.length}</b><span>sources behind what is tracked</span><small>{decs.length ? "For the " + decs.length + " commitments recorded." : "For every move on the three director screens."}</small></div>
          <div className="ax-tile"><b>{live}</b><span>in the pipeline today</span><small>The monthly close from the ledger.</small></div>
          <div className="ax-tile"><b>{fd.length - live - own}</b><span>feeds to connect</span><small>{own} more are entered in AnsimusAi by the owners.</small></div>
        </div>
        <div className="ax-tablewrap" style={{ marginTop: 14 }}><table className="ax-t">
          <thead><tr><th className="l">Source</th><th className="l">How often</th><th className="l">State of the feed</th><th>Items</th><th className="l">For example</th><th className="l">For</th></tr></thead>
          <tbody>{fd.map((f) => <tr key={f.s}><td className="l"><b>{SRC[f.s][0]}</b></td><td className="l">{SRC[f.s][2]}</td><td className="l"><span className={"ax-feed " + SRC[f.s][1]}>{FEED[SRC[f.s][1]]}</span></td><td>{f.n}</td><td className="l">{f.eg}</td><td className="l">{Object.keys(f.who).join(", ")}</td></tr>)}</tbody>
        </table></div>
      </Step>
    </div>
  );
}
