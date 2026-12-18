import { useEffect, useState } from "react";
import logo from "../assets/logo.png";
import { Link } from "./ui";
import { session } from "../api/live";

export const PAGES = [
  { id: "home", path: "/", tab: "Choose your role", sub: "Meridian Works" },
  { id: "finance", path: "/finance", chair: 1, tab: "Finance", sub: "Finance Director", who: "Kavita", role: "Finance Director", q: "Can I defend my forecast to the board?" },
  { id: "ops", path: "/ops", chair: 1, tab: "Operations", sub: "Operations Director", who: "Arjun", role: "Operations Director", q: "My margin is slipping. Where is it going?" },
  { id: "commercial", path: "/commercial", chair: 1, tab: "Commercial", sub: "Commercial Director", who: "Anita", role: "Commercial Director", q: "Am I keeping the customers I have?" },
  { id: "data", path: "/data", tab: "The data", sub: "Under every role", who: "Meera", role: "Finance analyst", q: "Why do we have four margin numbers?" },
  { id: "md", path: "/md", tab: "Managing Director", sub: "Read-only view", who: "Vikram", role: "Managing Director", q: "Has each director got it in hand?" },
  { id: "ask", path: "/ask", tab: "Ask AnsimusAi", sub: "Plain-language questions" },
  { id: "log", path: "/commitments", tab: "Commitments", sub: "By owner" },
];

function useOnline() {
  const [on, set] = useState(session.online);
  useEffect(() => { const f = () => set(session.online); session.listeners.add(f); f(); return () => session.listeners.delete(f); }, []);
  return on;
}

export default function Shell({ page, children }) {
  const online = useOnline();
  return (
    <>
      <header className="ax-top">
        <Link className="ax-logo" to="/" aria-label="AnsimusAi home"><img src={logo} alt="AnsimusAi" /></Link>
        <span className="ax-crumb">Meridian Works{page.id !== "home" && <> &nbsp;›&nbsp; <b>{page.tab}</b></>}</span>
        <span className="ax-pill" title={online ? "Connected to the API" : "API not reachable."}>{online ? "Live" : "Offline"}</span>
      </header>
      <nav className="ax-nav" aria-label="Pages">
        {PAGES.map((p) => [
          <Link key={p.id} to={p.path} aria-current={p.id === page.id ? "page" : undefined} className={p.chair ? "role" : "plain"}><span>{p.tab}<small>{p.sub}</small></span></Link>,
          p.id === "commercial" && <span key="gap" className="ax-nav-gap" />,
        ])}
      </nav>
      {page.q && (
        <section className="ax-story">
          <div className="in">
            <div className="ax-who"><p className="ax-eyebrow">{page.who}, {page.role} · Meridian Works</p><p className="ax-q">“{page.q}”</p></div>
            <div className="ax-meta"><span className="ax-badge prod">AnsimusAi.{page.id === "data" ? "data" : "CxO"}</span></div>
          </div>
        </section>
      )}
      {children}
    </>
  );
}
