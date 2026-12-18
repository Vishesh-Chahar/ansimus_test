import { useEffect, useState } from "react";
import { read, run, LEV, nice, mon, H, rs, sg, keyFor, partsOf, reading, STL, STC, WHEN, DELIV, LEARN } from "../engine/engine";
import { decisions, saveDecision, setWhen, whenIdx, useTick } from "../store";
import { Clock, Link, LiveTag } from "../components/ui";
import Listen from "../components/Listen";
import { Md } from "../components/Text";
import { session, loadLog, loadLearning } from "../api/live";

const OWN = [["finance", "Kavita", "Finance Director", "/finance"], ["ops", "Arjun", "Operations Director", "/ops"], ["commercial", "Anita", "Commercial Director", "/commercial"]];

export default function Commitments() {
  useTick();
  const [logN, setLogN] = useState(null), [learn, setLearn] = useState(null);
  useEffect(() => { let on = true; loadLog().then((l) => on && setLogN(l ? l.length : null)); loadLearning().then((l) => on && setLearn(l)); return () => { on = false; }; }, [session.online]);

  const by = {}; decisions().forEach((x) => { by[x.chair] = x; });
  const T = WHEN[whenIdx()], later = T >= 13;

  const example = () => {
    const B = read(), at = nice(B.L.Period), ck = nice(mon(B.L.Period, H)), base = run(B, {});
    const f = run(B, LEV.costFirst), o = run(B, LEV.opsBoth), c = run(B, LEV.interviews);
    saveDecision({ chair: "finance", who: "Kavita", role: "Finance Director", owner: "Kavita", k: "costFirst", action: "A forecast on the cost commitments", effect: sg(f.oi - base.oi, rs) + " a month", conf: "Medium", at, check: ck });
    saveDecision({ chair: "ops", who: "Arjun", role: "Operations Director", owner: "Arjun", k: "opsBoth", action: "Hold the cost to make and reprice the steel supply", effect: sg(o.oi - base.oi, rs) + " a month", conf: "Medium", at, check: ck });
    saveDecision({ chair: "commercial", who: "Anita", role: "Commercial Director", owner: "Anita", k: "interviews", action: "Interview the detractors, then fix the cause", effect: sg(c.rev - base.rev, rs) + " revenue a month", conf: "Low", at, check: ck });
    if (whenIdx() == 0) setWhen(2);
  };
  const clear = () => { decisions().forEach((x) => saveDecision({ chair: x.chair })); setWhen(0); };

  return (
    <main className="ax-page">
      <p className="ax-eyebrow">Commitments · Meridian Works</p>
      <h1 style={{ margin: "0 0 6px" }}>Who committed to what, and how it is playing out</h1>
      {logN != null && <p style={{ margin: "6px 0 0" }}><LiveTag live /> <span className="ax-desc" style={{ display: "inline" }}>{logN} recorded in the backend for this company.</span></p>}
      <div style={{ marginTop: 16 }}><Clock label="The point in the quarter" /></div>
      <div className="ax-toolbar"><button className="ax-btn ghost" onClick={example}>Load an example commitment for each director</button><button className="ax-btn ghost" onClick={clear}>Clear</button></div>
      <div className="ax-own">
        {OWN.map((o) => {
          const x = by[o[0]];
          if (!x) return (
            <section className="ax-step-box" style={{ margin: 0 }} key={o[0]}>
              <div className="ax-step-head" style={{ marginBottom: 10 }}><div><h2>{o[1]}, {o[2]}</h2><p>Nothing committed yet.</p></div></div>
              <div className="ax-empty" style={{ padding: 16 }}>Open <Link to={o[3]} style={{ color: "var(--navy)", fontWeight: 600 }}>{o[1]}'s screen</Link> and press “I will own this”.</div>
            </section>
          );
          const k = keyFor(x), R = reading(x, T), m = /₹([\d,]+)k/.exec(x.effect || ""), f = (DELIV[k] || [1, 1, 1])[2];
          let act = "", ver = null;
          if (later) { if (m && DELIV[k]) { const v = +m[1].replace(/,/g, ""); act = (x.effect.charAt(0) == "−" ? "−" : "+") + rs(v * f) + (/revenue/.test(x.effect) ? " revenue" : "") + " a month"; ver = f >= 0.8 ? <span className="ax-st ok">Within range</span> : <span className="ax-st stall">Below range</span>; } else { act = "Done"; ver = <span className="ax-st ok">Completed</span>; } }
          const L = []; if (later) { if (o[0] == "finance" && partsOf(k).indexOf("steel") >= 0) L.push("The forecast was moved by a month in week 6, when the steel cue was late. The board saw the change before it saw a miss."); partsOf(k).forEach((p) => { if (LEARN[p] && L.length < 3) L.push(LEARN[p]); }); }
          return (
            <section className="ax-step-box" style={{ margin: 0 }} key={o[0]}>
              <div className="ax-step-head" style={{ marginBottom: 10 }}><div><h2>{o[1]}, {o[2]}</h2><p>One commitment, owned by {o[1]}.</p></div></div>
              <div className="ax-tablewrap"><table className="ax-t">
                <thead><tr><th>Commitment</th><th>Expected effect</th><th className="l">Confidence</th><th className="l">Committed</th><th className="l">Review</th>{later ? <><th>Actual</th><th className="l">Against the commitment</th></> : <th className="l">How it is playing out</th>}</tr></thead>
                <tbody><tr><td><b>{x.action}</b></td><td>{x.effect}</td><td className="l">{x.conf}</td><td className="l">{x.at}</td><td className="l">{x.check}</td>{later ? <><td><b>{act}</b></td><td className="l">{ver}</td></> : <td className="l"><span className={"ax-st " + STC[R.st]}>{STL[R.st]}</span></td>}</tr></tbody>
              </table></div>
              <div style={{ marginTop: 14 }}><Listen d={x} fold clock={false} /></div>
              {later && <div className="ax-learn"><h3>What the system learned</h3><ul>{(learn || []).concat(L).map((t, i) => <li key={i}><Md text={t} /></li>)}</ul></div>}
            </section>
          );
        })}
      </div>
    </main>
  );
}
