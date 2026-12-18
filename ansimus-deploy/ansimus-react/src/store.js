import { useEffect, useReducer, useState } from "react";
const subs = new Set();
const rd = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } };
const wr = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* ignore */ } subs.forEach((f) => f()); };

export function useTick() { const [, f] = useReducer((x) => x + 1, 0); useEffect(() => { subs.add(f); return () => subs.delete(f); }, []); }

export const decisions = () => rd("ax-decisions", []);
export function saveDecision(d) { const a = decisions().filter((x) => x.chair !== d.chair); if (d.action) a.push(d); wr("ax-decisions", a); }
export const whenIdx = () => { const i = +rd("ax-when", 0); return i >= 0 && i < 4 ? i : 0; };
export const setWhen = (i) => wr("ax-when", i);
export const whyOf = (c) => rd("ax-why-" + c, {});
export const setWhy = (c, o) => wr("ax-why-" + c, o);

/* a tiny hash router */
const now = () => (typeof location === "undefined" ? "/" : location.hash.slice(1) || "/");
export function useRoute() {
  const [h, s] = useState(now);
  useEffect(() => { const f = () => { s(now()); window.scrollTo(0, 0); }; window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  return h;
}
