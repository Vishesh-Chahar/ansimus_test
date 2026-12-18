/* Session bootstrap and response adapters.
   The OpenAPI file declares every response as an untyped object, so each adapter reads the fields it
   expects defensively and returns null when the shape is not recognised. Callers then fall back to the
   local engine, so the screens never break. Once you have seen real responses, tighten the adapters here. */
import { api, BASE } from "./client";
import { safeJson, num, METRIC } from "./text";
import { setData, setBaseline, LEV, NAMEK } from "../engine/engine";

export const COMPANY = "Meridian Works Ltd";
export const session = { online: false, status: "loading", error: null, data: null, workspaceId: null, ingested: false, listeners: new Set() };
const emit = () => session.listeners.forEach((f) => f());

const pick = (o, keys) => { for (const k of keys) if (o && o[k] != null) return o[k]; return null; };
export const idOf = (o) => pick(o, ["run_id", "id", "workspace_id", "wid", "step_id", "runId"]);

/* Load everything the screens show from the backend: make sure the business data exists, then fetch the monthly
   history and the baseline computed from it. Nothing is generated in the browser. */
const packs = new Map();
/* The decision pack for one director: options, projected outcomes, confidence, ranking, all computed by the backend's scenario engine. */
export function loadPack(chair) {
  if (!packs.has(chair)) {
    const p = api.decisionPack(chair, COMPANY).catch((e) => { packs.delete(chair); throw e; });
    packs.set(chair, p);
  }
  return packs.get(chair);
}

export async function bootstrap() {
  packs.clear();
  session.status = "loading"; session.error = null; emit();
  try { await api.health(); session.online = true; }
  catch { session.online = false; session.status = "error"; session.error = "The backend is not reachable at " + (BASE || window.location.origin) + "."; emit(); return; }
  try {
    await api.bootstrap();                                   // loads the Meridian data if the backend has none; no-op otherwise
    const [series, baseline] = await Promise.all([api.series(COMPANY), api.baseline(COMPANY)]);
    if (!series.rows || !series.rows.length) throw new Error("The backend returned no monthly records.");
    if (!baseline.nps) throw new Error("The data has no NPS feed, which the commercial screens need.");
    setData(series.rows.map((r) => ({ Company: series.company, ...r })));
    setBaseline(baseline);
    session.data = { series, baseline };
    session.ingested = true; session.status = "ready";
  } catch (e) { session.status = "error"; session.error = e.message || String(e); emit(); return; }
  try { const w = await api.workspaces("Meridian Works demo", COMPANY); session.workspaceId = idOf(w); } catch { /* optional */ }
  emit();
}

/* one scenario run for a set of moves. Returns { runId, raw } or null */
export async function runScenario(moveKeys, horizon = 3) {
  if (!session.online) return null;
  try {
    const raw = await api.scenario({ company: COMPANY, horizon_months: horizon, moves: moveKeys.map((k) => ({ id: k, name: k, lever: LEV[k] || {} })) });
    return { runId: idOf(raw), raw };
  } catch { return null; }
}
export async function rerunScenario(runId) {
  try { const raw = await api.rerun(runId); return { runId: idOf(raw) || runId, raw }; } catch { return null; }
}

/* the backend's reading of what drives a metric, given the belief in the room */
export async function loadDrivers(metric, belief, monthsBack = 5) {
  if (!session.online) return null;
  try {
    const top = await api.drivers({ company: COMPANY, metric, months_back: monthsBack, belief });
    const inner = typeof top.summary === "string" ? safeJson(top.summary) : top.summary && typeof top.summary === "object" ? top.summary : null;
    const raw = inner && (inner.drivers || inner.change_pts != null) ? { ...top, ...inner } : top;
    const list = pick(raw, ["drivers", "top_drivers", "contributions", "items"]);
    const rows = Array.isArray(list) ? list.map((d) => ({
      name: pick(d, ["driver", "name", "feature", "variable", "label"]) || "",
      value: pick(d, ["contribution_pts", "contribution", "effect", "impact", "delta", "value"]),
      pts: d.contribution_pts != null,
      share: pick(d, ["share_of_change", "share"]),
    })).filter((d) => d.name) : [];
    let verdict = pick(raw, ["verdict", "belief_verdict", "headline", "message"]);
    if (typeof verdict !== "string" && raw.change_pts != null) verdict = `${METRIC[raw.metric] || METRIC[metric] || "The metric"} ${raw.change_pts < 0 ? "fell" : "rose"} ${num(Math.abs(raw.change_pts), 1)} points, from ${num(raw.from_value, 1)} (${raw.from}) to ${num(raw.to_value, 1)} (${raw.to}).`;
    if (typeof verdict !== "string") verdict = typeof raw.summary === "string" && !safeJson(raw.summary) ? raw.summary : null;
    return rows.length || verdict ? { rows, verdict } : null;
  } catch { return null; }
}

/* a plain-language question. Always returns something to show: an answer { hd, mech, evid, lim, path, stop, live },
   or a notice { notice, kind: "setup" | "error" } saying why there is no answer. It never returns an empty card. */
const ROUTE = { facts: "Facts from the data", what_if: "What-if on the engines", decision: "Decision recorded", clarify: "Needs a clearer question",
  answer: "The model's own reading, no calculation", unavailable: "Not available" };
const bullets = (a) => (Array.isArray(a) && a.length ? a.map((x) => "- " + x).join("\n") : "");

export async function askLive(question, sessionId) {
  if (!session.online) return { notice: "The backend is not reachable, so there is no live answer.", kind: "error" };
  let raw;
  try { raw = await api.ask(question, sessionId); }
  catch (e) { return { notice: "The backend returned an error. " + (e.message || e), kind: "error" }; }
  if (!raw || typeof raw !== "object") return { notice: "The backend sent a reply the screen could not read.", kind: "error" };
  if (raw.route === "unavailable") return { notice: (raw.check && raw.check.reason) || "The backend cannot answer questions right now.", kind: "setup" };

  const chk = raw.check || {}, passed = chk.passed !== false;
  const reply = typeof raw.reply === "string" ? raw.reply.trim() : "";
  const hd = (typeof raw.headline === "string" && raw.headline.trim()) || reply;
  if (!hd) return { notice: "The backend answered with no text (run " + (raw.answer_run_id || "n/a") + ").", kind: "error" };
  const rest = reply && reply !== hd && reply.startsWith(hd) ? reply.slice(hd.length).trim() : "";
  const mech = [rest, bullets(typeof raw.mechanism === "string" && raw.mechanism ? raw.mechanism.split(" | ") : [])].filter(Boolean).join("\n\n");
  const ask2 = [chk.reason, chk.better_question, bullets(chk.options)].filter(Boolean).join("\n\n");
  return {
    live: true, stop: !passed, hd, mech,
    evid: Array.isArray(raw.evidence) && raw.evidence.length ? raw.evidence : "",
    lim: passed ? bullets(raw.limits) : ask2 || bullets(raw.limits),
    path: [["Plausibility check", passed ? "Passed" : "Stopped", !passed ? 1 : 0], ["Route", ROUTE[raw.route] || raw.route || "n/a"], ["Answer run", raw.answer_run_id || "n/a"]],
  };
}

/* record a commitment against the backend: workspace decision, then the owner/review metadata */
export async function recordCommitment(d) {
  if (!session.online) return;
  try {
    let wid = session.workspaceId;
    if (!wid) { const w = await api.workspaceCreate(`${d.who} · ${d.action}`); wid = idOf(w); session.workspaceId = wid; }
    const step = await api.pushDecision(wid, "commitment", d);
    const stepId = pick(step, ["step_id", "id"]) || d.k || d.chair;
    await api.decisionMeta(wid, String(stepId), { company: COMPANY, owner: d.owner, check_month: d.check, expected_effect: { text: d.effect, move: d.k, confidence: d.conf } });
  } catch { /* the local record is the source of truth for the screen */ }
}

export async function loadLog() {
  if (!session.online) return null;
  try { const raw = await api.decisionLog(COMPANY); const l = Array.isArray(raw) ? raw : pick(raw, ["decisions", "log", "items"]); return Array.isArray(l) ? l : null; } catch { return null; }
}
export async function loadLearning() {
  if (!session.online) return null;
  try {
    const raw = await api.decisionsLearning();
    const l = Array.isArray(raw) ? raw : pick(raw, ["learning", "lessons", "items"]);
    return Array.isArray(l) ? l.map((x) => (typeof x === "string" ? x : pick(x, ["lesson", "text", "summary", "message"]))).filter(Boolean) : null;
  } catch { return null; }
}
export const keyOf = (d) => NAMEK[d.action] || d.k;
