import { useEffect, useMemo, useState } from "react";
import { CHART, projection } from "./directors";
import { read, KPI, WHY, nice, mon, n0, rs, pc, sg, NAVY, BLUE, ORANGE, GREY } from "../engine/engine";
import { Step, Tiles, Legend, Conf, BeliefBox, AvoidBox, Chain, Svg, Link, LiveTag } from "../components/ui";
import Listen from "../components/Listen";
import Drivers from "../components/Drivers";
import { PAGES } from "../components/Shell";
import { decisions, saveDecision, setWhen, whyOf, setWhy, useTick } from "../store";
import { session, loadPack, rerunScenario, recordCommitment } from "../api/live";

/* Everything below the charts on a director screen is the backend's decision pack: the options, each projected outcome from the
   scenario engine, the engine's confidence, the ranking, what each option takes, and how it touches the other functions. */

const cap = (c) => (c ? c[0].toUpperCase() + c.slice(1) : "");
/* the move catalogue uses "None" as a placeholder; a list of requirements shows one bullet per real item and never the placeholder */
const real = (a) => (a || []).filter((x) => x && x.trim() && x.trim().toLowerCase() != "none");
const List = ({ items }) => { const v = real(items); return v.length ? <ul className="ax-list">{v.map((x, i) => <li key={i}>{x}</li>)}</ul> : <span className="ax-none">Nothing new</span>; };
/* the tracking screens (Commitments, "How it is playing out") still use the earlier option keys; options without one fall back to a generic tracker */
const LEGACY = { hold: "hold", steel: "steel", both: "opsBoth", second: "second", costs: "costFirst", every: "joint", admin: "admin" };

function usePack(chair) {
  const [st, setSt] = useState({ status: "loading" }), [n, setN] = useState(0);
  useEffect(() => {
    let on = true; setSt({ status: "loading" });
    loadPack(chair).then((data) => on && setSt({ status: "ready", data })).catch((e) => on && setSt({ status: "error", error: e.message }));
    return () => { on = false; };
  }, [chair, n]);
  return [st, () => setN(n + 1)];
}

function Why({ chair, who, B }) {
  useTick();
  const w = WHY[chair](B), st = whyOf(chair), q0 = PAGES.find((p) => p.id == chair).q, q = st.q || q0;
  const [edit, setEdit] = useState(false), [draft, setDraft] = useState(q);
  const save = (e) => { e.preventDefault(); const v = draft.trim(), o = { ...st, kept: 1 }; if (v && v != q0) o.q = v; else delete o.q; setWhy(chair, o); setEdit(false); };
  return (
    <section className={"ax-why" + (st.aside ? " aside" : "")}>
      <h2>Why this is in front of {who} now</h2>
      <div className="ax-why-row">
        <div><small>{who}'s standing question</small><p>“{q}”</p><span className="ax-feed own">{st.q ? "Reworded by " + who : "Set by " + who + " at set-up"}</span></div>
        <div><small>{who}'s calendar</small><p>{w.cal[0]}</p><span className="ax-feed connect">{w.cal[1]} · Feed to connect</span></div>
        <div className="heard"><small>What AnsimusAi heard in the data</small><p>{w.data}</p><span className="ax-feed live">Tally ledger, monthly close · In the pipeline today</span></div>
      </div>
      {edit
        ? <form className="ax-why-ctl" onSubmit={save}><label htmlFor="why-q">{who}'s question, in {who}'s own words</label><input id="why-q" value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={90} autoComplete="off" autoFocus /><button type="submit">Save</button><button type="button" className="ghost" onClick={() => setEdit(false)}>Cancel</button></form>
        : st.aside
          ? <div className="ax-why-ctl aside"><span><b>{who} has set this aside.</b></span><button type="button" onClick={() => setWhy(chair, { ...st, aside: 0 })}>Bring it back</button></div>
          : <div className="ax-why-ctl"><span>{who} decides whether it is the right question.</span>
              <button type="button" aria-pressed={!!st.kept} onClick={() => setWhy(chair, { ...st, kept: st.kept ? 0 : 1 })}>{st.kept ? "Kept as my question" : "Yes, this is my question"}</button>
              <button type="button" className="ghost" onClick={() => { setDraft(q); setEdit(true); }}>Reword it</button>
              <button type="button" className="ghost" onClick={() => setWhy(chair, { ...st, aside: 1, kept: 0 })}>Not now</button></div>}
    </section>
  );
}

function Kpis({ chair, who, B }) {
  return (
    <section className="ax-kpis-own"><h2>The numbers {who} owns</h2>
      <div className="ax-kpi-row">{KPI[chair](B).map((x, i) => <div className={"ax-kpi-own " + x[3]} key={i}><small>{x[0]}</small><b>{x[1]}</b><span><i />{x[2]}</span></div>)}</div>
    </section>
  );
}

function Across({ pack, lastPeriod }) {
  const A = pack.across;
  if (!A) return null;
  return (
    <div className="ax-across">
      <h3>My forecast, built from what each owner has committed to</h3>
      <small>Operating income a month by {lastPeriod}, against carrying on. Each part is run alone through the engine, then all of them together.</small>
      <div className="ax-tablewrap"><table className="ax-t">
        <thead><tr><th>Owner</th><th className="l">Their move</th><th className="l">Who it needs</th><th className="l">First effect</th><th>Run alone</th></tr></thead>
        <tbody>
          {A.parts.map((p, i) => <tr key={i}><td><b>{p.owner}</b></td><td className="l">{p.move}</td><td className="l">{real(p.requires.people).join("; ")}</td><td className="l">{p.requires.first_effect}</td><td className={p.effect_000s < 0 ? "neg" : ""}>{sg(p.effect_000s, rs)}</td></tr>)}
          <tr><td><b>Added up</b></td><td className="l" colSpan={3}>The separate results added together</td><td><b>{sg(A.added_up_000s, rs)}</b></td></tr>
          <tr className="sel"><td><b>Run together</b></td><td className="l" colSpan={3}>The same moves in one simulation, with overlaps netted</td><td><b>{sg(A.run_together_000s, rs)}</b></td></tr>
          <tr><td><b>Counted twice</b></td><td className="l" colSpan={3}>{A.overlap_material ? "What the board would have been promised and not received" : "Small: the engine finds these moves barely overlap"}</td><td className={A.overlap_material ? "neg" : ""}><b>{rs(A.counted_twice_000s)}{A.counted_twice_pct_of_joint != null ? " (" + n0(A.counted_twice_pct_of_joint, 1) + "%)" : ""}</b></td></tr>
        </tbody>
      </table></div>
      <p style={{ fontSize: 13, color: "var(--muted)" }}>{A.note}</p>
    </div>
  );
}

function Wait({ chair, st, retry }) {
  const who = PAGES.find((p) => p.id == chair);
  return (
    <div className="ax-decision"><div className="ax-tile" style={{ maxWidth: 640, margin: "48px auto" }}>
      {st.status == "error"
        ? <><b>The scenarios could not be run</b><span>{st.error}</span><small><button type="button" onClick={retry}>Try again</button></small></>
        : <><b>Running the scenarios in the backend…</b><span>{who ? who.label || "" : ""} Each option is simulated by the scenario engine against the real history.</span></>}
    </div></div>
  );
}

export default function Director({ chair }) {
  const [st, retry] = usePack(chair);
  if (st.status != "ready") return <Wait chair={chair} st={st} retry={retry} />;
  return <DirectorView key={chair + st.data.data_hash} chair={chair} pack={st.data} />;
}

export function DirectorView({ chair, pack }) {
  useTick();
  const B = useMemo(() => read(), []);
  const S = pack.scenarios, base = S[0], who = pack.who, key = pack.metric.key;
  const fm = pack.metric.fmt == "pct" ? (v) => pc(v, 1) : (v) => rs(v);
  const firstOpt = Math.max(1, S.findIndex((s) => s.kind == "option"));
  const [sel, setSel] = useState(firstOpt);
  const [rerunOut, setRerunOut] = useState("");
  const ss = S[sel] && S[sel].kind != "rejected" ? S[sel] : base, isBase = ss.kind == "baseline", selIdx = S.indexOf(ss);
  const lastPeriod = nice(base.final.period);
  const C = CHART[chair], P1 = C.problem(B), bl = [pack.belief.claim, pack.belief.finding];
  const mine = decisions().find((d) => d.chair == chair && d.action);
  const rerun = async () => {
    const t = new Date().toLocaleTimeString(), r = ss.run_id ? await rerunScenario(ss.run_id) : null, id = r && r.raw && r.raw.identical;
    setRerunOut("Run again at " + t + ". " + (id === true ? "Identical." : id === false ? "The results differ." : r && r.raw && r.raw.reason ? r.raw.reason : "Could not reach the API."));
  };
  const acts = pack.extra_actions.filter((e) => e.first).concat(pack.actions, pack.extra_actions.filter((e) => !e.first));
  const choose = (a) => {
    if (mine && mine.action == a.name) { saveDecision({ chair }); return; }
    const d = { chair, who, role: pack.role, k: LEGACY[a.scenario_id] || "", action: a.name, effect: a.effect, conf: cap(a.confidence), owner: who, at: nice(B.L.Period), check: lastPeriod };
    saveDecision(d); setWhen(0); recordCommitment(d);
    setTimeout(() => { const el = document.getElementById("ax-step-listen"); if (el && el.scrollIntoView) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 60);
  };
  const q = ss.requires, inn = pack.inbound;
  let letter = 0;

  return (
    <div className="ax-decision">
      <Why chair={chair} who={who} B={B} />
      <Kpis chair={chair} who={who} B={B} />

      <Step n={1} title="Data insights on the challenge" lead={pack.lead}>
        <BeliefBox b={bl} />
        {pack.data_notes.map((t, i) => <div className="ax-flag" key={i} style={{ marginTop: 10 }}>{t}</div>)}
        <div className="ax-two-col">
          <div className="ax-chart"><h3>{P1.title}</h3><small>{P1.sub}</small><Legend items={P1.legend} /><Svg html={P1.svg} /></div>
          <Tiles tiles={pack.tiles.map((t) => [t.value, t.label, t.note])} />
        </div>
        <Drivers metric={C.driverMetric} belief={bl[0]} />
      </Step>

      <Step n={2} title="Scenarios">
        <div className="ax-chart"><h3>{pack.metric.unit}, projected to {lastPeriod}</h3>
          <Legend items={[[NAVY, "Actual"], [ORANGE, "If nothing changes"], [BLUE, "Selected scenario, with the engine's range"], [GREY, "Other scenarios"]]} />
          <Svg html={projection(B, pack, selIdx, { navy: NAVY, orange: ORANGE, blue: BLUE, grey: GREY })} />
        </div>
        <div className="ax-scns">
          {S.map((s, i) => {
            if (s.kind == "rejected") return <div className="ax-scn rej" key={i}><span className="ax-chip rej">Not run</span><h3>{s.name}</h3><p>{s.rejected}</p></div>;
            if (i) letter++;
            const rg = s.band && s.band[key];
            return (
              <button className={"ax-scn" + (i == 0 ? " base" : "")} key={i} aria-pressed={i == selIdx} onClick={() => setSel(i || firstOpt)}>
                <span className={"ax-chip" + (i == 0 ? " base" : "")}>{i == 0 ? "If nothing changes" : "Scenario " + String.fromCharCode(64 + letter)}</span>
                <h3>{s.name}</h3><p>{s.desc}</p>
                <div className="ax-out"><b>{fm(s.final[key])}</b><span>{pack.metric.unit} in {lastPeriod}{rg ? <><br />engine range {fm(rg[0])} to {fm(rg[1])}</> : null}</span></div>
                <div className="ax-out2">{s.card}</div>
                {s.flag && <div className="ax-flag">{s.flag}</div>}
                {s.evidence == "assumed" && i ? <div className="ax-flag">The size of this effect rests on an assumed response, not on anything measured in the data.</div> : null}
                {i ? <Conf c={cap(s.confidence)} /> : null}
              </button>
            );
          })}
        </div>

        <Chain title="Connecting the dots." sub={ss.name + ", by " + lastPeriod} items={ss.dots} />

        {ss.sizing && <p className="ax-sizing"><b>How the size was set.</b> {ss.sizing}</p>}
        {ss.confidence_reasons && ss.confidence_reasons.length > 0 && !isBase && <p className="ax-sizing"><b>Why the engine rates this {ss.confidence}.</b> {ss.confidence_reasons.join(". ")}.{ss.backtest && ss.backtest.of ? " Backtest: the forecast beat “nothing changes” on " + ss.backtest.wins + " of " + ss.backtest.of + " held-out months." : ""}</p>}

        <div className="ax-takes">
          <div className="ax-takes-h"><b>What it takes.</b> {ss.name}</div>
          {q ? (<>
            <div className="ax-ppt"><div><small>People</small><List items={q.people} /></div><div><small>Process</small><List items={q.process} /></div><div><small>Technology and data</small><List items={q.technology} /></div></div>
            <div className="ax-meta4">
              <div><small>First effect</small><b>{q.first_effect}</b></div>
              {q.effort && <div><small>Effort</small><b>{q.effort}</b></div>}
              <div><small>What it costs</small><List items={q.cost_note} /></div>
              <div className="wide"><small>What you give up</small><List items={q.gives_up} /></div>
            </div>
          </>) : (
            <div className="ax-meta4"><div className="wide"><small>What it costs</small><span>{pack.metric.unit} reaches {fm(base.final[key])} by {lastPeriod}, and operating income {rs(base.final.OperatingIncome_000s)} a month.</span></div></div>
          )}
        </div>

        <div className="ax-connect">
          <div className="ax-takes-h"><b>How this connects to the other functions.</b> The decision stays with {who}.</div>
          <div className="ax-conn2">
            <div><small>What this move does to the others</small><ul>{(ss.outbound || []).map((x, i) => <li key={i}><b>{x[0]}.</b> {x[1]}</li>)}{!(ss.outbound || []).length && <li>Nothing: carrying on changes no one else's numbers.</li>}</ul></div>
            <div><small>What their moves would do to my numbers</small><ul>{inn.map((x, i) => <li key={i}><b>{x[0]}.</b> {x[1]}. {x[2]}</li>)}{!inn.length && <li>No modelled move elsewhere changes {pack.metric.unit.toLowerCase()} materially.</li>}</ul></div>
          </div>
        </div>

        <div className="ax-run"><b>Run</b><code>{ss.run_id}</code><LiveTag live={!!ss.run_id} /><button type="button" onClick={rerun}>Run it again</button><span id="ax-rerun-out" role="status">{rerunOut}</span>
          <small style={{ marginLeft: 8, color: "var(--muted)" }}>{pack.provenance.engine_version} · assumptions {pack.provenance.assumptions_version}{pack.metric.key != "NRR_pct" && pack.provenance.free_cash_flow ? " · free cash flow is " + pack.provenance.free_cash_flow : ""}</small></div>
        {chair == "finance" && <Across pack={pack} lastPeriod={lastPeriod} />}
      </Step>

      <Step n={3} title="Next best actions">
        <ol className="ax-nba">
          {acts.map((a, i) => (
            <li key={i} className={a.best ? "best" : ""}>
              <span className="ax-rank">{i + 1}</span>
              <div className="ax-nba-main">
                <span className={"ax-chip " + (a.best ? "best" : "opt")}>{a.own ? "Your own lever" : a.best ? "Next best action" : a.scenario_id == null ? (a.first ? "Do first" : "Do alongside") : "Option"}</span>
                <h3>{a.name}</h3>
                <p><b>Rests on.</b> {a.rests}{a.flag && <> <span className="ax-flag-in">{a.flag}</span></>}</p>
                {a.noise_note && <p className="ax-need"><span>{a.noise_note}</span></p>}
                {a.requires && <p className="ax-need"><span>First effect. {a.requires.first_effect}</span><span>Needs. {a.requires.owners.join(", ")}</span></p>}
              </div>
              <div className="ax-nba-eff"><b>{a.effect}</b><span>{a.range || ""}</span><Conf c={cap(a.confidence)} /></div>
              <button className="ax-choose" aria-pressed={!!mine && mine.action == a.name} onClick={() => choose(a)}>{mine && mine.action == a.name ? "Committed" : "I will own this"}</button>
            </li>
          ))}
        </ol>
        <p style={{ fontSize: 13, color: "var(--muted)" }}>{pack.rank_basis}</p>
        <details className="ax-compare"><summary>Compare the options side by side</summary>
          <div className="ax-tablewrap"><table className="ax-t">
            <thead><tr><th>Option</th><th>Operating income, {lastPeriod}</th><th className="l">Confidence</th><th className="l">First effect</th><th className="l">Who it needs</th><th className="l">What you give up</th></tr></thead>
            <tbody>{S.map((s, i) => { if (s.kind == "rejected") return null;
              return <tr key={i}><td><b>{s.name}</b></td><td>{rs(s.final.OperatingIncome_000s)}{i ? <><br /><span style={{ fontSize: 12, color: "var(--muted)" }}>{sg(s.delta.OperatingIncome_000s, rs)}</span></> : null}</td><td className="l">{i ? cap(s.confidence) : ""}</td><td className="l">{s.requires ? s.requires.first_effect : ""}</td><td className="l">{s.requires ? s.requires.owners.join(", ") : ""}</td><td className="l">{s.requires ? real(s.requires.gives_up).join("; ") : ""}</td></tr>; })}</tbody>
          </table></div>
        </details>
        <AvoidBox items={pack.avoid} />
        {pack.not_modelled.length > 0 && (
          <div className="ax-avoid"><h3>Not modelled here, and why</h3><ul>{pack.not_modelled.map((x, i) => <li key={i}><b>{x.name}.</b> {x.reason}</li>)}</ul></div>
        )}
        {mine && <div className="ax-decided" role="status"><b>Committed.</b> {mine.action}. {who} owns it. <Link to="/commitments">See all commitments →</Link></div>}
      </Step>

      {mine && <div id="ax-step-listen"><Step n={4} title="How it is playing out"><Listen d={mine} /></Step></div>}
    </div>
  );
}
