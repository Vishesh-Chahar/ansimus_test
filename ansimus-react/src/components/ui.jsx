import { whenIdx, setWhen } from "../store";
import { WLAB } from "../engine/engine";

export const Svg = ({ html }) => <div dangerouslySetInnerHTML={{ __html: html }} />;
export const Link = ({ to, children, ...p }) => <a href={"#" + to} {...p}>{children}</a>;

export const Step = ({ n, title, lead, children, id }) => (
  <section className="ax-step-box" id={id}>
    <div className="ax-step-head"><span className="ax-num">{n}</span><div><h2>{title}</h2>{lead && <p>{lead}</p>}</div></div>
    {children}
  </section>
);

export const Tiles = ({ tiles, three }) => (
  <div className={"ax-tiles" + (three ? " three" : "")}>
    {tiles.map((x, i) => <div className="ax-tile" key={i}><b>{x[0]}</b><span>{x[1]}</span><small>{x[2]}</small></div>)}
  </div>
);

export const Legend = ({ items }) => items ? (
  <div className="ax-legend">{items.map((x, i) => <span key={i}><i style={{ background: x[0] }} />{x[1]}</span>)}</div>
) : null;

export const Conf = ({ c }) => {
  const k = { High: 3, Medium: 2, Low: 1 }[c] || 0;
  return <span className="ax-conf" title={"Confidence " + c}>{[1, 2, 3].map((j) => <i key={j} className={k >= j ? "on" : ""} />)} {c} confidence</span>;
};

export const BeliefBox = ({ b }) => (
  <div className="ax-belief">
    <div className="b"><div className="lab">What the room believed</div>{b[0]}</div>
    <div className="d"><div className="lab">What the data says</div>{b[1]}</div>
  </div>
);

export const AvoidBox = ({ items }) => items.length ? (
  <div className="ax-avoid"><h3>Not recommended, and why</h3><ul>{items.map((x, i) => <li key={i}><b>{x[0]}.</b> {x[1]}</li>)}</ul></div>
) : null;

export const Chain = ({ title, sub, items }) => (
  <div className="ax-dots">
    <div className="ax-dots-h"><b>{title}</b> {sub}</div>
    <div className="ax-chain">
      {items.map((x, i) => [
        i > 0 && <span className="ax-arrow" key={"a" + i} aria-hidden="true">→</span>,
        <div className={"ax-link" + (i == 0 ? " first" : "")} key={i}><small>{x[0]}</small><b>{x[1]}</b><span>{x[2]}</span></div>,
      ])}
    </div>
  </div>
);

export function Clock({ label = "Move the clock forward" }) {
  const i = whenIdx();
  return (
    <div className="ax-when">
      <span>{label}</span>
      {WLAB.map((l, j) => <button type="button" key={j} aria-pressed={j == i} onClick={() => setWhen(j)}>{l}</button>)}
    </div>
  );
}

/* small source indicator for anything the backend answered */
export const LiveTag = ({ live }) => <span className={"ax-feed " + (live ? "live" : "own")}>{live ? "Live from the API" : "Local engine"}</span>;
