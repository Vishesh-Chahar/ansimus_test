/* Thin client for the RevOps Causal Intelligence API (openapi.json v6.0.0).
   Set VITE_API_BASE to point at the backend. Every function returns parsed JSON or throws. */
export const BASE = (import.meta.env && import.meta.env.VITE_API_BASE) ?? "http://localhost:8001";

async function req(path, { method = "GET", body, params, form } = {}) {
  const qs = params ? "?" + Object.entries(params).filter(([, v]) => v != null && v !== "").map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&") : "";
  const res = await fetch(BASE + path + qs, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: form || (body ? JSON.stringify(body) : undefined),
  });
  if (!res.ok) {
    let why = "";
    try { const j = await res.json(); const d = j && j.detail; why = typeof d === "string" ? d : d && d.error ? d.error : d ? JSON.stringify(d) : ""; } catch { /* no body */ }
    throw new Error(`${method} ${path} ${res.status}${why ? ": " + why : ""}`);
  }
  return res.json();
}

export const api = {
  health: () => req("/health"),
  bootstrap: (body = {}) => req("/cxo/bootstrap", { method: "POST", body }),
  series: (company) => req("/cxo/series", { params: { company } }),
  baseline: (company) => req("/cxo/baseline", { params: { company } }),
  decisionPack: (chair, company, horizon_months) => req("/cxo/decision-pack", { params: { chair, company, horizon_months } }),

  /* CxO */
  companies: () => req("/cxo/companies"),
  moves: () => req("/cxo/moves"),
  ingest: (rows, extra = {}) => req("/cxo/ingest", { method: "POST", body: { rows, ...extra } }),
  workspaces: (name, company) => req("/cxo/workspaces", { method: "POST", body: { name, company } }),
  scenario: ({ company, horizon_months = 3, moves = [], override_reason = null }) =>
    req("/cxo/scenario", { method: "POST", body: { company, horizon_months, moves, override_reason } }),
  getScenario: (id) => req(`/cxo/scenario/${encodeURIComponent(id)}`),
  rerun: (id) => req(`/cxo/scenario/${encodeURIComponent(id)}/rerun`, { method: "POST" }),
  drivers: ({ company, metric = "GrossMargin_pct", months_back = 5, belief } = {}) =>
    req("/cxo/drivers", { params: { company, metric, months_back, belief } }),
  ask: (question, session_id = "default") => req("/cxo/ask", { method: "POST", body: { question, session_id } }),

  /* decisions */
  decisionMeta: (workspaceId, stepId, body) =>
    req(`/cxo/decisions/${encodeURIComponent(workspaceId)}/${encodeURIComponent(stepId)}/meta`, { method: "POST", body }),
  decisionLog: (company) => req("/cxo/decisions/log", { params: { company } }),
  decisionsCompare: (company) => req("/cxo/decisions/compare", { method: "POST", params: { company } }),
  decisionsLearning: () => req("/cxo/decisions/learning"),

  /* workspaces */
  workspaceCreate: (name, based_on = null) => req("/workspace", { method: "POST", body: { name, based_on } }),
  workspaceGet: (wid) => req(`/workspace/${encodeURIComponent(wid)}`),
  workspaceTimeline: (wid) => req(`/workspace/${encodeURIComponent(wid)}/timeline`),
  pushDecision: (wid, type, payload = {}) => req(`/workspace/${encodeURIComponent(wid)}/decision`, { method: "POST", body: { type, payload } }),
  decisionsSuggest: (workspace_id, user_id = "default", top_k = 5) => req("/decisions/suggest", { params: { workspace_id, user_id, top_k } }),
  feedback: (body) => req("/feedback", { method: "POST", body }),

  /* general engines */
  chat: (message, session_id = "default") => req("/chat", { method: "POST", body: { message, session_id } }),
  engine: (engine, inputs, extra = {}) => req("/engine", { method: "POST", body: { engine, inputs, ...extra } }),
  causal: (body) => req("/causal", { method: "POST", body }),
  cascade: (entry_engine, inputs = {}) => req("/cascade", { method: "POST", body: { entry_engine, inputs } }),
  sql: (sql, max_rows = 50) => req("/sql", { method: "POST", body: { sql, max_rows } }),
  timeseries: (company = "DDOG", metrics = "") => req("/timeseries", { params: { company, metrics } }),
};
