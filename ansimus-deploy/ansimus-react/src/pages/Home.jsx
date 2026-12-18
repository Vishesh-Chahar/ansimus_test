import { read, pc } from "../engine/engine";
import { Link } from "../components/ui";

const ROLES = [
  { to: "/finance", tag: "Start here", name: "Finance Director", q: "“Can I defend my forecast to the board?”", d: "Her own numbers, the gaps in them, and a forecast built from what each owner has committed to.", go: "Open Finance →", lead: 1 },
  { to: "/ops", tag: "Role", name: "Operations Director", q: "“My margin is slipping. Where is it going?”", d: "His own numbers, the cost line that moved, and the plant and supply moves sized against each other.", go: "Open Operations →" },
  { to: "/commercial", tag: "Role", name: "Commercial Director", q: "“Am I keeping the customers I have?”", d: "Her own numbers, the leak under a rising customer count, and where her budget works hardest.", go: "Open Commercial →" },
];
const AROUND = [
  { to: "/data", name: "The data", d: "Four systems reconciled into one figure, and the sources behind what is tracked." },
  { to: "/commitments", name: "Commitments", d: "What each director has committed to, by owner, and how each one is playing out." },
  { to: "/ask", name: "Ask AnsimusAi", d: "A question in plain language, answered with the headline, the mechanism, the evidence and its limits." },
  { to: "/md", name: "Managing Director", d: "A read-only view. Each function at a glance and what each director has committed to." },
];

export default function Home() {
  const B = read();
  return (
    <main className="ax-page">
      <section className="ax-hero">
        <p className="ax-eyebrow">AnsimusAi demo · Decision intelligence for the mid-market</p>
        <h1>Your function. Your numbers.<br />Your decision.</h1>
        <p className="ax-lede">Meridian Works is a manufacturer of a few hundred people in a difficult quarter. Each director owns their own numbers and makes their own calls.</p>
        <div className="ax-trigger">
          <p className="ax-eyebrow">The event behind every screen</p>
          <p>Meridian Works put its prices up this year. Gross margin has still fallen from {pc(B.six.GrossMargin_pct, 0)} to {pc(B.L.GrossMargin_pct, 0)} in six months. The board pack is due in two weeks.</p>
        </div>
      </section>

      <h2>Choose your role</h2>
      <div className="ax-role-grid">
        {ROLES.map((r) => (
          <Link key={r.to} to={r.to} className={"ax-chair" + (r.lead ? " lead" : "")}>
            <span className={"ax-tag" + (r.lead ? "" : " ghost")}>{r.tag}</span><h3>{r.name}</h3><span className="qq">{r.q}</span><small>{r.d}</small><span className="go">{r.go}</span>
          </Link>
        ))}
      </div>

      <h2>Around the roles</h2>
      <div className="ax-grid" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(min(260px,100%),1fr))" }}>
        {AROUND.map((r) => <Link key={r.to} to={r.to} className="ax-chair" style={{ minHeight: 0 }}><h3>{r.name}</h3><small>{r.d}</small><span className="go">Open →</span></Link>)}
      </div>
    </main>
  );
}
