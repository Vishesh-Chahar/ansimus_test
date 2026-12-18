/* Plain helpers for turning API output into something readable. */
export const safeJson = (s) => { if (typeof s !== "string") return null; try { return JSON.parse(s); } catch { return null; } };
export const num = (v, d = 2) => (typeof v === "number" && isFinite(v) ? v.toLocaleString("en-IN", { maximumFractionDigits: d }) : v == null ? "n/a" : String(v));
export const signed = (v, d = 2) => (typeof v === "number" ? (v > 0 ? "+" : v < 0 ? "−" : "") + num(Math.abs(v), d) : num(v));
export const METRIC = { GrossMargin_pct: "Gross margin", OpMargin_pct: "Operating margin", OperatingIncome_000s: "Operating income", NRR_pct: "Net revenue retention", Revenue_000s: "Revenue" };

/* "**Margin drop** - Gross margin fell ..." becomes a label and a headline */
export function splitHeadline(text) {
  const m = /^\s*\*\*(.+?)\*\*\s*[-–—:]\s*([\s\S]*)$/.exec(String(text || ""));
  return m ? { label: m[1].trim(), rest: m[2].trim() } : { label: "", rest: String(text || "") };
}

const TOOL = { explain_drivers: "What drove the change", sql_query: "Records queried", run_causal_pipeline: "Causal run", get_guidelines: "Guidelines consulted", run_meridian_scenario: "Scenario run" };
const human = (t) => String(t || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

/* a list of tool calls ({tool, args, summary}) becomes short readable lines. Noise is counted, not shown. */
export function evidenceItems(ev) {
  if (!Array.isArray(ev)) return null;
  const items = []; let hidden = 0;
  ev.forEach((e) => {
    if (!e || typeof e !== "object" || !e.tool) { items.push({ title: "", text: typeof e === "string" ? e : JSON.stringify(e) }); return; }
    const s = typeof e.summary === "string" ? safeJson(e.summary) : e.summary, title = TOOL[e.tool] || human(e.tool);
    if (e.tool === "explain_drivers" && s && typeof s === "object") {
      const lab = METRIC[s.metric] || s.metric || "The metric", d = Array.isArray(s.drivers) ? s.drivers : [];
      const head = s.change_pts != null ? `${lab} ${s.change_pts < 0 ? "fell" : "rose"} ${num(Math.abs(s.change_pts), 1)} points, from ${num(s.from_value, 1)} (${s.from}) to ${num(s.to_value, 1)} (${s.to}).` : "";
      const tail = d.map((x) => `${x.driver || x.name}: ${signed(x.contribution_pts, 2)} pts${x.share_of_change != null ? " (" + num(x.share_of_change * 100, 0) + "% of the change)" : ""}`).join("; ");
      items.push({ title, text: [head, tail].filter(Boolean).join(" ") });
    } else if (e.tool === "sql_query") {
      const sqlText = e.args && e.args.sql ? String(e.args.sql) : "", schema = /PRAGMA|sqlite_master|information_schema/i.test(sqlText) || (Array.isArray(s && s.columns) && s.columns.includes("cid"));
      if (!s || s.error || schema) { hidden++; return; }
      const rows = Array.isArray(s.rows) ? s.rows.slice(0, 3) : [];
      if (!rows.length) { hidden++; return; }
      items.push({ title, text: rows.map((r) => Object.entries(r).map(([k, v]) => `${k.replace(/_000s$/, " (000s)").replace(/_/g, " ")} ${num(v, 2)}`).join(", ")).join("; ") });
    } else if (e.tool === "run_causal_pipeline") {
      const t = typeof e.summary === "string" ? e.summary : JSON.stringify(e.summary);
      items.push({ title, text: t.replace(/=None/g, ": no estimate returned") });
    } else if (e.tool === "run_meridian_scenario" && s && s.final) {
      const f = s.final, b = s.carrying_on_final || {}, mv = (s.moves || []).join(" and ") || "No change";
      items.push({ title, text: `${mv}. By ${f.period}: gross margin ${num(f.GrossMargin_pct, 1)}% (carrying on ${num(b.GrossMargin_pct, 1)}%), operating income ₹${num(f.OperatingIncome_000s, 0)}k a month (carrying on ₹${num(b.OperatingIncome_000s, 0)}k). Engine confidence ${s.confidence || "n/a"}. Run ${s.scenario_run_id}.` });
    } else if (e.tool === "get_guidelines") {
      items.push({ title, text: e.args && e.args.query ? String(e.args.query) : "Operating guidance" });
    } else {
      const t = typeof e.summary === "string" ? e.summary : JSON.stringify(e.summary || e.args || "");
      items.push({ title, text: t.length > 220 ? t.slice(0, 220) + "…" : t });
    }
  });
  return { items, hidden };
}
