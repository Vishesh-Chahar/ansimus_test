/* Charts for the director screens. Everything else on those screens (the belief against the data, the options, their projected
   outcomes, confidence, ranking, what each takes) comes from the backend's decision pack (GET /cxo/decision-pack).
   The charts here draw real history (B.r) and the engine's own projected months; they decide nothing. */
import { NAVY, BLUE, n0, nice, mon, line, marginBridge } from "../engine/engine";

export const CHART = {
  ops: {
    driverMetric: "GrossMargin_pct",
    problem: (B) => ({ title: "Where the operating margin went", sub: "Share of revenue, " + nice(B.six.Period) + " to " + nice(B.L.Period), svg: marginBridge(B) }),
  },
  finance: {
    driverMetric: "OperatingIncome_000s",
    problem: (B) => {
      const r = B.r, lab = r.map((x) => nice(x.Period));
      return {
        title: "Profit from operations, and the cash it produced",
        sub: "Thousands of rupees a month, " + nice(r[0].Period) + " to " + nice(B.L.Period) + ". The shaded months are the last five.",
        svg: line({ series: [{ v: r.map((x) => x.OperatingIncome_000s), c: NAVY, end: 1 }, { v: r.map((x) => x.OCF_000s), c: BLUE, wd: 1.8 }], labels: lab, fmt: (v) => n0(v), shade: [B.n - 5, B.n], alt: "Operating income and cash flow" }),
        legend: [[NAVY, "Operating income"], [BLUE, "Operating cash flow"]],
      };
    },
  },
  commercial: {
    driverMetric: "NRR_pct",
    problem: (B) => {
      const r = B.r, ser = B.nps, k = ser.length - 1, lab = r.map((x) => nice(x.Period));
      return {
        title: "Net Promoter Score", sub: "Promoters minus detractors, from customer surveys. The shaded months are the last six.",
        svg: line({ series: [{ v: ser, c: NAVY, end: 1 }], labels: lab, fmt: (v) => n0(v), shade: [k - 6, k], alt: "Net Promoter Score by month" }),
      };
    },
  },
};

/* the projection chart: nine months of actuals, then the engine's projected months for every option, with the selected option's own range */
export function projection(B, pack, sel, colors) {
  const key = pack.metric.key, pct = pack.metric.fmt == "pct";
  const hist = B.r.slice(-9), H = pack.horizon;
  const lab = hist.map((x) => nice(x.Period)).concat(pack.periods.map(nice));
  const act = hist.map((x) => x[key]), last = hist.length - 1;
  const ser = [{ v: act.concat(pack.periods.map(() => null)), c: colors.navy, wd: 2.6 }];
  pack.scenarios.forEach((s, i) => {
    if (s.kind == "rejected") return;
    const v = hist.map(() => null); v[last] = act[last]; s.months.forEach((m) => v.push(m[key]));
    ser.push({ v, c: i == 0 ? colors.orange : i == sel ? colors.blue : colors.grey, dash: 1, wd: i == sel || i == 0 ? 2.6 : 1.6, end: i == sel || i == 0 });
  });
  const lo = lab.map(() => null), hi = lo.slice(); lo[last] = hi[last] = act[last];
  const bm = pack.scenarios[sel] && pack.scenarios[sel].band_months;
  (bm || []).forEach((b, h) => { if (b[key]) { lo[last + 1 + h] = b[key][0]; hi[last + 1 + h] = b[key][1]; } });
  return line({ w: 1150, h: 250, series: ser, labels: lab, fmt: pct ? (v) => n0(v, 1) + "%" : (v) => n0(v), split: last, band: { lo, hi }, ticks: [0, last, lab.length - 1],
    alt: pack.metric.unit + " projected " + H + " months forward", ref: key == "NRR_pct" ? { y: 100, label: "100%" } : null });
}
