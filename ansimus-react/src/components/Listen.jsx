/* Step 4. How a commitment is playing out: earned value, the reading, and what is tracked. */
import { CUES, SRC, FEED, TYPE, MOVE, STL, STC, DELIV, WHEN, WLAB, GREY, NAVY, BLUE, ORANGE, reading, evChart, cueState, n0 } from "../engine/engine";
import { whenIdx, saveDecision, decisions } from "../store";
import { Clock, Svg } from "./ui";

const RANK = { listen: 0, ok: 1, done: 1, watch: 2, drift: 3, part: 3, off: 4, miss: 4 };
const FeedTag = ({ s }) => <span className={"ax-feed " + SRC[s][1]}>{FEED[SRC[s][1]]}</span>;
const ORDER = { people: 0, process: 1, tech: 2, metric: 3, side: 4 };

function CueTable({ p, T }) {
  return (
    <div className="ax-tablewrap">
      <table className="ax-t ax-cues">
        <thead><tr><th className="l">Listening for</th><th className="l">Pulled by AnsimusAi.data from</th><th className="l">Expected</th><th className="l">Status</th><th className="l">What was found</th></tr></thead>
        <tbody>
          {CUES[p].slice().sort((a, b) => ORDER[a[0]] - ORDER[b[0]]).map((c, i) => {
            const z = cueState(c, T);
            return (
              <tr key={i}>
                <td className="l"><span className={"ax-ctype " + c[0]}>{TYPE[c[0]]}</span><b>{c[1]}</b></td>
                <td className="l">{SRC[c[2]][0]}<br /><FeedTag s={c[2]} /></td>
                <td className="l">{c[0] == "side" ? "Watched all quarter" : "Week " + c[3]}</td>
                <td className="l"><span className={"ax-st cue-" + z.st}>{z.lab}</span></td>
                <td className="l">{z.note || <span style={{ color: "var(--muted)" }}>{T == 0 ? "Nothing yet" : "Nothing yet. Not due."}</span>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const Pt = ({ lab, a, word, met }) => (
  <div className={"ax-ppt1" + (a[1] && a[0] == a[1] ? " full" : "") + (met ? " met" : "")}>
    <small>{lab}</small><b>{a[0]} of {a[1]}</b><span>{word}</span><i><u style={{ width: (a[1] ? a[0] / a[1] * 100 : 0) + "%" }} /></i>
  </div>
);

export default function Listen({ d, fold = false, clock = true }) {
  const i = whenIdx(), T = WHEN[i], R = reading(d, T), ch = evChart(d, T), multi = R.parts.length > 1, rd = (d.rd || {})[T], who = d.who || "the owner";
  const setRead = (v) => { const cur = decisions().find((x) => x.chair == d.chair) || d; const o = { ...cur, rd: { ...(cur.rd || {}) } }; if (v) o.rd[T] = v; else delete o.rd[T]; saveDecision(o); };

  let say, opt;
  if (T == 0) { const nc = R.by.people[1] + R.by.process[1] + R.by.tech[1]; say = "AnsimusAi is tracking " + nc + " things the move needs across people, process and technology, and the metrics they should drive. The first is due in week " + R.first + "."; opt = "The evidence is pulled from " + R.src.length + " sources. The month-end figures follow from week 5."; }
  else if (multi) {
    let good = 0; const rest = [];
    R.parts.forEach((r) => { if (RANK[r.st] <= 2) good++; else rest.push(MOVE[r.p][0] + (T >= 13 ? " was " : " is ") + STL[r.st].toLowerCase() + "."); });
    say = (d.chair == "finance" ? "This forecast rests on " : "This commitment has ") + R.parts.length + " moves. " + (good == R.parts.length ? "All " + good : good + " of them") + (T >= 13 ? (good == 1 ? " was delivered. " : " were delivered. ") : (good == 1 ? " is on track. " : " are on track. ")) + rest.join(" ");
    opt = RANK[R.worst.st] <= 1 ? "Hold. No change is needed." : MOVE[R.worst.p][0] + ". " + R.worst.opt;
  } else { say = R.parts[0].say; opt = R.parts[0].opt; }
  const gapLine = !multi && R.parts[0].gap ? R.parts[0].gap : multi && R.worst.gap && T < 13 ? MOVE[R.worst.p][0] + ". " + R.worst.gap : "";
  const nm = R.met[1];

  return (
    <div className="ax-listen">
      {clock && <Clock />}
      <div className={"ax-reading " + STC[R.st]}>
        <span className={"ax-st " + STC[R.st]}>{STL[R.st]}</span>
        <div><p className="hd">{say}</p><p className="sg">{T == 0 ? opt : <><b>AnsimusAi suggests.</b> {opt}</>}</p></div>
        <div className="ev">
          {T >= 13 && DELIV[R.k]
            ? <><b>{n0(DELIV[R.k][2] * 100)}%</b><span>of the simulated gain<br />shows in the March figures</span></>
            : <><b>{n0(ch.earn)}%</b><span>of what the move needs is in place<br />{n0(ch.plan)}% was planned by now</span></>}
        </div>
      </div>
      <div className="ax-ppt4">
        <Pt lab="People" a={R.by.people} word="in place" />
        <Pt lab="Process" a={R.by.process} word="in place" />
        <Pt lab="Technology and data" a={R.by.tech} word="in place" />
        <span className="ax-arrow" aria-hidden="true">→</span>
        {T == 0 ? <div className="ax-ppt1 met"><small>The metrics they should drive</small><b>Listening</b><span>none due yet</span><i><u style={{ width: 0 }} /></i></div>
          : nm ? <Pt lab="The metrics they should drive" a={R.met} word="due so far are showing" met />
          : <div className="ax-ppt1 met"><small>The metrics they should drive</small><b>None due</b><span>the first is still to come</span><i><u style={{ width: 0 }} /></i></div>}
      </div>
      {gapLine && <p className="ax-gap"><b>Where the gap is.</b> {gapLine}</p>}
      {T > 0 && (rd
        ? <div className="ax-confirm done"><b>{who} {rd == "agree" ? "agreed with this reading." : "read it differently."}</b> {rd == "agree" ? "It is logged with the commitment." : "The owner's reading is logged beside the system's."} <button type="button" className="ax-link-btn" onClick={() => setRead("")}>Change</button></div>
        : <div className="ax-confirm"><span>The evidence is the system's. The reading is {who}'s to make.</span><button type="button" data-read="agree" onClick={() => setRead("agree")}>I agree with this reading</button><button type="button" onClick={() => setRead("differ")}>I read it differently</button></div>)}
      <div className="ax-chart ax-ev">
        <h3>Earned value tracker</h3>
        <div className="ax-legend"><span><i style={{ background: GREY }} />Planned</span><span><i style={{ background: NAVY }} />In place, and the metric as reported</span>{ch.hasRes && <><span><i style={{ background: BLUE }} />Metric as simulated</span><span><i style={{ background: ORANGE }} />Metric if nothing changes</span></>}</div>
        <Svg html={ch.svg} />
      </div>
      {multi
        ? <>
            <div className="ax-tablewrap"><table className="ax-t">
              <thead><tr><th className="l">Move</th><th className="l">Owner</th><th className="l">Reading</th><th>In place</th><th className="l">What AnsimusAi found</th></tr></thead>
              <tbody>{R.parts.map((r) => (
                <tr key={r.p}><td className="l"><b>{MOVE[r.p][0]}</b></td><td className="l">{MOVE[r.p][1]}</td><td className="l"><span className={"ax-st " + STC[r.st]}>{STL[r.st]}</span></td>
                  <td>{n0(r.earn)}%<br /><span style={{ fontSize: 12, color: "var(--muted)" }}>of {n0(r.plan)}% planned</span></td><td className="l">{T == 0 ? "Tracking set up." : r.say}</td></tr>))}</tbody>
            </table></div>
            <details className="ax-compare"><summary>Show what is tracked for each move</summary>{R.parts.map((r) => <div key={r.p}><h3 style={{ margin: "14px 16px 6px" }}>{MOVE[r.p][0]}</h3><CueTable p={r.p} T={T} /></div>)}</details>
          </>
        : fold
          ? <details className="ax-compare"><summary>Show the {R.cues} things tracked and where each one comes from</summary><CueTable p={R.parts[0].p} T={T} /></details>
          : <CueTable p={R.parts[0].p} T={T} />}
    </div>
  );
}
