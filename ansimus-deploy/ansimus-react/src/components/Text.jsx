/* Renders API text: light markdown, and evidence as readable lines with the raw calls folded away. */
import { evidenceItems, splitHeadline } from "../api/text";

function inline(s, key = "") {
  return String(s).split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*)/g).map((p, i) => {
    if (/^\*\*[^*]+\*\*$/.test(p)) return <b key={key + i}>{p.slice(2, -2)}</b>;
    if (/^`[^`]+`$/.test(p)) return <code key={key + i}>{p.slice(1, -1)}</code>;
    if (/^\*[^*\n]+\*$/.test(p)) return <em key={key + i}>{p.slice(1, -1)}</em>;
    return p;
  });
}

export function Md({ text }) {
  if (text == null || text === "") return null;
  const lines = String(text).replace(/\\n/g, "\n").split(/\r?\n/), blocks = [];
  lines.forEach((ln) => {
    const b = /^\s*[-*•]\s+(.*)$/.exec(ln), n = /^\s*\d+[.)]\s+(.*)$/.exec(ln), last = blocks[blocks.length - 1];
    if (b || n) { const t = b ? "ul" : "ol"; if (last && last.t === t) last.items.push((b || n)[1]); else blocks.push({ t, items: [(b || n)[1]] }); }
    else if (!ln.trim()) blocks.push({ t: "gap" });
    else if (last && last.t === "p") last.text += " " + ln.trim();
    else blocks.push({ t: "p", text: ln.trim() });
  });
  const real = blocks.filter((b) => b.t !== "gap");
  if (real.length === 1 && real[0].t === "p") return <>{inline(real[0].text)}</>;
  return <>{real.map((b, i) => b.t === "p" ? <p key={i} style={{ margin: "0 0 6px" }}>{inline(b.text, i + "-")}</p>
    : b.t === "ul" ? <ul key={i} className="ax-evl">{b.items.map((x, j) => <li key={j}>{inline(x, j + "-")}</li>)}</ul>
    : <ol key={i} className="ax-evl">{b.items.map((x, j) => <li key={j}>{inline(x, j + "-")}</li>)}</ol>)}</>;
}

export function Headline({ text }) {
  const { label, rest } = splitHeadline(text);
  return <>{label && <span className="ax-chip" style={{ display: "inline-block", marginBottom: 8 }}>{label}</span>}<p className="hd" style={label ? { marginTop: 0 } : undefined}><Md text={rest} /></p></>;
}

export function Evidence({ ev }) {
  if (ev == null || ev === "") return null;
  const p = evidenceItems(ev);
  if (!p) return typeof ev === "string" ? <Md text={ev} /> : <pre className="ax-rawpre">{JSON.stringify(ev, null, 2)}</pre>;
  return (
    <>
      <ul className="ax-evl">{p.items.map((x, i) => <li key={i}>{x.title && <b>{x.title}. </b>}{x.text}</li>)}</ul>
      {p.hidden > 0 && <p className="ax-desc" style={{ marginTop: 6 }}>{p.hidden} further lookup{p.hidden > 1 ? "s" : ""} returned nothing usable.</p>}
      <details className="ax-raw"><summary>Show the raw tool calls</summary><pre className="ax-rawpre">{JSON.stringify(ev, null, 2)}</pre></details>
    </>
  );
}
