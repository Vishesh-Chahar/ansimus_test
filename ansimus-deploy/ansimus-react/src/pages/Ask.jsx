import { useMemo, useState } from "react";
import { read, run, three, band, nice, mon, H, pc, n0, rs, sg, p1, reading, STL, STC, WLAB, WHEN, MOVE, SRC } from "../engine/engine";
import { decisions, whenIdx, useTick } from "../store";
import { askLive, session } from "../api/live";
import { Link, LiveTag } from "../components/ui";
import { Md, Headline, Evidence } from "../components/Text";

function buildQs() {
  const B = read(), L = B.L, base = run(B, {}), mar = nice(mon(L.Period, H)), n = B.r.length;
  const gm = B.r.map((x) => x.GrossMargin_pct); let fall = 0; for (let i = B.n; i > 0 && gm[i] < gm[i - 1] - 0.5; i--) fall++;
  return [
    { q: "Why did our margin fall?", re: /why|margin|fall|fell/i, f: () => ({
      path: [["Plausibility check", "Passed"], ["Route", "Facts from the KPI tables"], ["Confidence", "High"]],
      hd: "Gross margin fell from " + pc(gm[B.n - fall]) + " to " + pc(L.GrossMargin_pct) + " because cost of revenue rose faster than revenue.",
      mech: "Cost of revenue moved from " + pc(B.cr[B.n - fall]) + " to " + pc(B.cr[B.n]) + " of revenue in " + fall + " months. That is " + n0(B.prodShare) + "% of the fall in operating margin. Admin growth accounts for most of the rest.",
      evid: n + " months of reconciled records. Revenue and cost of revenue are present in every month.",
      lim: "The records do not split cost by product or supplier yet. The answer says which cost line moved. It cannot yet say which product or supplier.",
      link: ["See it in Operations", "/ops"] }) },
    { q: "What happens if we raise sales and marketing spend by 20%?", re: /market|spend|20/i, f: () => {
      const extra = 0.2 * L.SM_000s, e = B.r.slice(-4).map((x) => x.SM_Efficiency).filter((x) => x != null), eff = e.reduce((a, b) => a + b, 0) / e.length;
      const r = run(B, { sm: extra, addRev: extra * eff * 0.7 * H });
      return { path: [["Plausibility check", "Passed"], ["Route", "What-if on the four linked engines"], ["Confidence", "Low"]],
        hd: "A 20% rise costs " + rs(extra) + " a month and adds about " + rs(r.rev - base.rev) + " of monthly revenue by " + mar + ". Operating income is lower by about " + rs(base.oi - r.oi) + " a month while it runs.",
        chain: [["Commercial", sg(r.rev - base.rev, rs), "new monthly revenue"], ["Retention", pc(r.nrr), "no change"], ["Operating", rs(r.oi), sg(r.oi - base.oi, rs) + " operating income"], ["Valuation", sg((r.oi - base.oi) * 12, rs), "a year at this rate"]],
        mech: "The extra spend buys new revenue slowly. Each rupee has added about ₹" + n0(eff, 2) + " of new monthly revenue. The cost lands at once and the revenue builds over time.",
        evid: "Revenue added per rupee of sales and marketing over the last four months.",
        lim: "The estimate is blended across every channel. Spend would also reach " + pc(r.smPct) + " of revenue, over the 10% cap.",
        link: ["See the alternatives in Commercial", "/commercial"] }; } },
    { q: "Can we get retention back to 105% by March?", re: /retention|105|back/i, f: () => {
      const need = (105 - L.NRR_pct) / H;
      return { stop: 1, path: [["Plausibility check", "Stopped", 1], ["Route", "Not run"], ["Confidence", "Not applicable"]],
        hd: "Stopped. A return to 105% by " + mar + " is outside anything this business has done.",
        mech: "It needs " + p1(need) + " points a month. Net revenue retention has moved about " + p1(B.v.nrr) + " points a month.",
        evid: n + " months of retention history.",
        lim: "A target of about " + pc(L.NRR_pct + 2, 0) + " by " + mar + " is within reach. Ask for that.",
        link: ["See the options in Commercial", "/commercial"] }; } },
    { q: "Which single move adds the most operating income this quarter?", re: /move|most|best|action|single/i, f: () => {
      const t = three(B)[0], w = band(B, t, "oi");
      return { path: [["Plausibility check", "Passed"], ["Route", "Scenarios ranked against carrying on"], ["Confidence", t.conf]],
        hd: t.name + ". About " + t.effect + " by " + mar + ".", mech: t.rests,
        evid: "Simulated against carrying on, with a likely range of " + sg(t.sc - w, rs) + " to " + sg(t.sc + w, rs) + " a month.",
        lim: "The size of each move is an assumption to agree with the team. A price rise was also tested and ranks last.",
        link: ["See it on the Operations screen, where Arjun owns it", "/ops"] }; } },
    { q: "Is my commitment working?", re: /working|playing|track|commit|listen|cue/i, f: () => {
      const ds = decisions().filter((d) => d.action && /finance|ops|commercial/.test(d.chair)), eg = !ds.length, i = whenIdx() || 2, T = WHEN[i];
      const d = eg ? { chair: "ops", who: "Arjun", k: "opsBoth", action: "Hold the cost to make and reprice the steel supply" } : (ds.find((x) => x.chair == "ops") || ds[0]);
      const R = reading(d, T), w = R.worst, multi = R.parts.length > 1, src = R.src.map((k) => SRC[k][0]);
      return { path: [["Plausibility check", "Passed"], ["Route", "What is in place, read against the committed scenario"], ["Reading", STL[R.st], /drift|off/.test(STC[R.st]) ? 1 : 0]],
        hd: d.who + "'s commitment, “" + d.action + "”, reads as " + STL[R.st].toLowerCase() + " at " + WLAB[i].toLowerCase() + ". " + n0(R.earn) + "% of what the move needs is in place, against " + n0(R.plan) + "% planned by now.",
        mech: (multi ? MOVE[w.p][0] + ". " : "") + w.say + " " + w.opt,
        evid: R.cues + " items tracked across people, process, technology and the metrics, pulled from " + src.length + " sources.",
        lim: "What is in place is an early signal, not a result. The month-end figures arrive in weeks 5, 9 and 13." + (eg ? " No commitment is recorded yet, so this answer uses an example." : ""),
        link: ["See every commitment and what is tracked", "/commitments"] }; } },
  ];
}

export function Answer({ a }) {
  return (
    <div className={"ax-answer" + (a.stop ? " stop" : "")}>
      {a.path && <div className="ax-path">{a.path.map((p, j) => [j > 0 && <span key={"a" + j} className="ax-arrow" style={{ color: "var(--navy)" }} aria-hidden="true">→</span>, <div key={j} className={p[2] ? "stop" : ""}><small>{p[0]}</small>{p[1]}</div>])}</div>}
      <Headline text={a.hd} />
      {a.chain && <div className="ax-dots" style={{ margin: "0 0 4px" }}><div className="ax-dots-h"><b>Connecting the dots.</b> The four linked engines, each output feeding the next</div>
        <div className="ax-chain">{a.chain.map((x, j) => [j > 0 && <span key={"a" + j} className="ax-arrow" aria-hidden="true">→</span>, <div key={j} className={"ax-link" + (j == 0 ? " first" : "")}><small>{x[0]}</small><b>{x[1]}</b><span>{x[2]}</span></div>])}</div></div>}
      {(a.mech || a.evid || a.lim) && <div className="ax-mel">
        {a.mech && <div><small>The mechanism</small><Md text={a.mech} /></div>}
        {a.evid && <div style={Array.isArray(a.evid) ? { gridColumn: "1 / -1" } : undefined}><small>The evidence</small><Evidence ev={a.evid} /></div>}
        {a.lim && <div><small>{a.stop ? "What to ask instead" : "The limits"}</small><Md text={a.lim} /></div>}
      </div>}
      {a.link && <p style={{ margin: "14px 0 0" }}><Link to={a.link[1]} style={{ color: "var(--navy)", fontWeight: 600 }}>{a.link[0]} →</Link></p>}
    </div>
  );
}

/* shown instead of an answer when the backend cannot give one, so the screen is never blank */
export function Notice({ n }) {
  return (
    <div className="ax-answer stop" style={{ marginTop: 14 }} role="status">
      <p className="hd" style={{ margin: 0 }}>{n.kind === "setup" ? "The live answer is not available yet." : "The live answer could not be fetched."}</p>
      <p style={{ margin: "8px 0 0" }}>{n.notice}</p>
      {n.kind === "setup" && <p className="ax-desc" style={{ marginTop: 8 }}>Put GROQ_API_KEY in the advisor's .env file (next to AnsimusAi.exe if you use the packaged app) and restart it. The scripted answers above are computed in the browser from the loaded records; they are not API output.</p>}
    </div>
  );
}

export default function Ask() {
  useTick();
  const QS = useMemo(buildQs, []);
  const [text, setText] = useState(""), [k, setK] = useState(-1), [local, setLocal] = useState(null), [live, setLive] = useState(null), [busy, setBusy] = useState(false);

  const ask = async (question, idx) => {
    setText(question); setBusy(true); setLive(null);
    const i = idx != null ? idx : QS.findIndex((x) => x.re.test(question));
    setK(i); setLocal(i >= 0 ? QS[i].f() : null);
    const l = await askLive(question, "demo-" + (typeof window !== "undefined" ? window.__axSid || (window.__axSid = Math.random().toString(36).slice(2, 8)) : "x"));
    setLive(l); setBusy(false);
  };
  const submit = (e) => { e.preventDefault(); if (text.trim()) ask(text.trim()); };

  return (
    <main className="ax-page">
      <p className="ax-eyebrow">Ask AnsimusAi · AnsimusAi.CxO</p>
      <h1 style={{ margin: "0 0 6px" }}>Ask a question in plain language</h1>
      <form className="ax-ask" onSubmit={submit}>
        <label htmlFor="q" style={{ position: "absolute", left: -9999 }}>Your question</label>
        <input id="q" autoComplete="off" placeholder="Type a question, or choose one below" value={text} onChange={(e) => setText(e.target.value)} />
        <button type="submit" disabled={busy}>{busy ? "Asking…" : "Ask"}</button>
      </form>
      <div className="ax-qs">{QS.map((x, j) => <button key={j} type="button" aria-pressed={j == k} onClick={() => ask(x.q, j)}>{x.q}</button>)}</div>
      <div aria-live="polite">
        {local && <Answer a={local} />}
        {live && live.notice && <Notice n={live} />}
        {live && !live.notice && <div style={{ marginTop: 14 }}><div style={{ marginBottom: 6 }}><LiveTag live /></div><Answer a={live} /></div>}
      </div>
    </main>
  );
}
