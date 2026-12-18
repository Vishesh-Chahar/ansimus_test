"""Decision packs for the director screens, built entirely on the backend.

A pack holds everything one director screen shows after the charts of history: the belief set against the data,
the options, each option's projected outcome (run through the real scenario engine, never estimated here), the engine's own
confidence, what the option takes, how it touches the other functions, and the ranked next actions.

Rules this module keeps:
  * Outcomes come only from ``runtime.scenario(...)``. Nothing here simulates.
  * Option SIZES are either read from the data (supplier share of cost, the drift of the last six months, the rise in admin cost)
    or are named proposals that the pack states as such (``sizing``). Nothing is hidden in the frontend.
  * Confidence is the engine's (history length, backtest against 'nothing changes', guardrails), not a label written by hand.
  * Levers the engines cannot model are listed under ``not_modelled`` with the reason, not given invented effects.
  * Text carries numbers formatted the way the UI formats them (en-IN grouping, thousands of rupees as ₹…k).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

import meridian_engine as ME
import meridian_views as MV

MN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEIGHT = {"high": 1.0, "medium": 0.85, "low": 0.5}
ASSUMED_RESPONSE = {"raise_price", "improve_delivery_reliability"}     # effect depends on a behavioural parameter nobody measured here
EVIDENCE_WEIGHT = {"data": 1.0, "assumed": 0.5}
CHAIRS = ("ops", "finance", "commercial")

# ---------------------------------------------------------------- formatting (mirrors the UI's n0 / rs / pc / sg / p1 / nice)

def _indian(n: float, d: int) -> str:
    s = f"{abs(n):.{d}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return whole + ("." + frac if frac else "")


def n0(v: Optional[float], d: int = 0) -> str:
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else _indian(v, d)


def rs(v: float) -> str:
    return "₹" + n0(v) + "k"


def pc(v: float, d: int = 1) -> str:
    return n0(v, d) + "%"


def p1(v: float) -> str:
    return n0(v, 1)


def sg(v: float, f=n0) -> str:
    rounded_zero = f(abs(v)) in ("0", "0.0", "₹0k", "0.0%", "0%")
    return ("" if v == 0 or rounded_zero else "+" if v > 0 else "−") + f(abs(v))


def nice(period: str) -> str:
    y, m = period.split("-")
    return f"{MN[int(m) - 1]} {y}"


# ---------------------------------------------------------------- data context

def supplier_context(ent: dict, cogs_3m: float) -> Optional[dict]:
    sup = ent.get("supplier")
    if sup is None or not len(sup) or cogs_3m <= 0:
        return None
    last = sorted(sup["Period"].unique())[-3:]
    t = sup[sup["Period"].isin(last)]
    g = t.groupby("Supplier").agg(spend=("Amount_000s", "sum"), lead=("Lead_days", "mean"), otif=("OTIF_pct", "mean"),
                                  cat=("Category", "first")).sort_values("spend", ascending=False)
    g["share"] = g["spend"] / cogs_3m * 100
    cat_share = (t.groupby("Category")["Amount_000s"].sum() / cogs_3m * 100).sort_values(ascending=False)
    top = g.head(2)
    main_cat = cat_share.index[0]
    in_cat = g[g["cat"] == main_cat]
    lead_w = float((in_cat["lead"] * in_cat["spend"]).sum() / in_cat["spend"].sum())
    return {
        "covers_pct_of_cost": float(t["Amount_000s"].sum() / cogs_3m * 100),
        "top2": [{"supplier": i, "share_pct": float(r.share), "lead_days": float(r.lead), "otif_pct": float(r.otif)} for i, r in top.iterrows()],
        "top2_share_pct": float(top["share"].sum()),
        "top1_share_pct": float(g["share"].iloc[0]),
        "main_category": main_cat, "main_category_share_pct": float(cat_share.iloc[0]),
        "main_category_lead_days": lead_w,
    }


# ---------------------------------------------------------------- one scenario run -> a compact, JSON-clean summary

class Runner:
    """Runs moves through the runtime once per distinct (moves, horizon) and keeps the answer."""

    def __init__(self, rt, company: str, horizon: int, cash_conversion: float):
        self.rt, self.company, self.h, self.k = rt, company, horizon, cash_conversion
        self.cache: Dict[str, dict] = {}

    def run(self, moves: List[dict]) -> dict:
        key = repr(moves)
        if key not in self.cache:
            res = self.rt.scenario(self.company, moves, self.h)
            self.cache[key] = res
        return self.cache[key]

    def months(self, rows: List[dict]) -> List[dict]:
        out = []
        for r in rows:
            rev, cogs = r["Revenue_000s"], r["CostOfRevenue_000s"]
            out.append({"period": r["period"], "Revenue_000s": rev, "CostOfRevenue_000s": cogs, "CostShare_pct": cogs / rev * 100,
                        "GrossMargin_pct": r["GrossMargin_pct"], "OperatingIncome_000s": r["OperatingIncome_000s"],
                        "FCF_000s": r["OperatingIncome_000s"] * self.k, "NRR_pct": r["NRR_pct"]})
        return out


def _delta(a: dict, b: dict) -> dict:
    return {k: a[k] - b[k] for k in a if k != "period"}


# ---------------------------------------------------------------- what an option takes (from the engine's own move catalog)

def requires(moves: List[dict]) -> dict:
    cats = [ME.MOVE_CATALOG[m["type"]] for m in moves]
    uniq = lambda key: list(dict.fromkeys(c[key] for c in cats))  # noqa: E731
    first = min(c["lead_months"] for c in cats) + 1
    full = max(c["lead_months"] + c["ramp_months"] for c in cats)
    return {"owners": uniq("owner"), "people": uniq("people"), "process": uniq("process"), "technology": uniq("technology"),
            "cost_note": uniq("cost_note"), "gives_up": uniq("gives_up"),
            "first_effect": f"Starts to show in month {first}; full strength by month {full}", "effort": None}


def move_assumptions(moves: List[dict]) -> List[str]:
    out = []
    for m in moves:
        p = {**ME.MOVE_CATALOG[m["type"]]["defaults"], **m["payload"]}
        t = m["type"]
        if t == "raise_price":
            out.append(f"A {p['percent']:g}% rise loses {p['elasticity'] * p['percent']:.1f}% of volume. The 0.5 elasticity is an assumption; the data holds no price-response history.")
        elif t == "switch_supplier":
            out.append(f"The supplier(s) cover {p['share_of_cost_pct']:.1f}% of cost and a {p['price_saving_pct']:g}% saving is won. The saving is a proposal to be negotiated, not evidence."
                       + (f" Lead time rises {p['lead_time_days_delta']:g} days." if p["lead_time_days_delta"] else ""))
        elif t == "change_cost_of_revenue":
            out.append(f"Cost of revenue is {abs(p['percent']):.1f}% {'lower' if p['percent'] < 0 else 'higher'} than the trend.")
        elif t == "cut_overheads":
            out.append(f"Operating expenses are {p['percent']:.1f}% lower.")
        elif t == "improve_delivery_reliability":
            out.append(f"Customer score rises {p['nps_delta']:g} points. The persistence engine behind this is calibrated on B2B software, so it gives direction and size of change only.")
        elif t == "improve_plant_yield":
            out.append(f"Scrap falls so cost of revenue is {p['percent']:g}% lower.")
    return out


# ---------------------------------------------------------------- option definitions per chair

def _mv(t: str, **payload) -> dict:
    return {"type": t, "payload": payload}


def option_specs(chair: str, b: dict, sup: Optional[dict], H: int) -> Tuple[List[dict], List[str]]:
    """Each option: id, name, desc, moves, sizing (how the number was chosen), flag."""
    L, six = b["L"], b["six"]
    cr_now = b["cost_share_pct"][b["n"]]
    drift = b["slope_per_month"]["cost_share"]                       # points of revenue per month
    hold_pct = -min(10.0, max(0.0, drift * H / cr_now * 100))
    hold = _mv("change_cost_of_revenue", percent=round(hold_pct, 2))
    hold_sizing = (f"Sized to cancel the drift of the last six months ({sg(drift, p1)} points of revenue a month) over {H} months, "
                   f"which is {abs(hold_pct):.1f}% of cost of revenue.")
    steel = second = None
    steel_sizing = second_sizing = ""
    lead_flag = None
    if sup:
        steel = _mv("switch_supplier", share_of_cost_pct=round(sup["top2_share_pct"], 2), price_saving_pct=4.0, lead_time_days_delta=0.0)
        steel_sizing = (f"The two largest suppliers ({', '.join(s['supplier'] for s in sup['top2'])}) are {sup['top2_share_pct']:.1f}% of cost of revenue. "
                        f"A 4% price cut is a proposal to negotiate.")
        second = _mv("switch_supplier", share_of_cost_pct=round(sup["top1_share_pct"] / 2, 2), price_saving_pct=7.0, lead_time_days_delta=10.0)
        second_sizing = (f"Half of {sup['top2'][0]['supplier']}'s volume ({sup['top1_share_pct'] / 2:.1f}% of cost) moves to a new supplier at 7% less. "
                         f"Both the 7% and the +10 days of lead time are proposals.")
        lead_flag = (f"Lead time rises by about 10 days on the volume moved. {sup['top2'][0]['supplier']} already averages "
                     f"{sup['top2'][0]['lead_days']:.0f} days and delivers {sup['top2'][0]['otif_pct']:.0f}% on time. That reaches customer delivery dates.")
    notes: List[str] = []
    ga, n = b["admin_share_pct"], b["n"]
    now3 = sum(ga[n - 2:n + 1]) / 3                                    # single months swing, so compare 3-month averages
    then_slice = ga[max(0, n - 8):max(1, n - 5)]
    then3 = sum(then_slice) / len(then_slice)
    ga_rise_pts = now3 - then3
    ga_rise = ga_rise_pts / 100 * L["Revenue_000s"]
    opex = L["RD_000s"] + L["SM_000s"] + L["GA_000s"]
    has_admin = ga_rise_pts >= 0.2
    admin = _mv("cut_overheads", percent=round(max(0.0, min(15.0, ga_rise / opex * 100)), 2))
    admin_sizing = (f"Admin averaged {pc(then3)} of revenue around {nice(b['six_months_ago'])} and {pc(now3)} over the last three months. "
                    f"Taking that rise back is {admin['payload']['percent']:.1f}% of operating expenses.")
    if not has_admin:
        notes.append(f"Admin cost has not risen as a share of revenue ({pc(then3)} around {nice(b['six_months_ago'])}, {pc(now3)} over the last three months), "
                     f"so there is no admin rise to take back. No admin option is offered.")
    delivery = _mv("improve_delivery_reliability", nps_delta=6.0)
    price3 = _mv("raise_price", percent=3.0)

    S: Dict[str, dict] = {
        "base": {"id": "base", "name": "Carry on as now", "desc": "Costs keep moving at the pace the forecast finds in the history.", "moves": [], "lever": "No change"},
    }
    if chair == "ops":
        S["hold"] = {"id": "hold", "name": "Hold the cost to make", "desc": "Stop the rise in the plant through scrap, rework and overtime.", "moves": [hold], "lever": f"Cost of revenue {abs(hold_pct):.1f}% lower", "sizing": hold_sizing}
        if steel:
            S["steel"] = {"id": "steel", "name": "Reprice the steel supply", "desc": "Reopen terms with the two largest suppliers and cap future rises.", "moves": [steel], "lever": "Top-two supplier prices −4%", "sizing": steel_sizing}
            S["both"] = {"id": "both", "name": "Hold the cost to make and reprice the steel supply", "desc": "Do both together. The engine nets moves that touch the same cost line.", "moves": [hold, steel], "lever": "Plant held, supplier prices −4%", "sizing": hold_sizing + " " + steel_sizing}
            S["second"] = {"id": "second", "name": "Move part of the steel volume to a cheaper second source", "desc": "Shift part of the volume to a new supplier.", "moves": [second], "lever": "Part volume at −7%", "sizing": second_sizing, "flag": lead_flag}
        S["price"] = {"id": "price", "name": "Raise prices by 3%", "desc": "The belief to test: another price rise will fix it.", "moves": [price3], "lever": "Prices +3%", "sizing": "A 3% rise is a proposal.", "flag": "Volume loss rests on an assumed elasticity of 0.5."}
    elif chair == "finance":
        cost_moves = [hold] + ([steel] if steel else []) + ([admin] if has_admin else [])
        parts = [("Operations", "Hold the cost to make", [hold])] + ([("Purchasing", "Reprice the steel supply", [steel])] if steel else []) \
            + ([("Finance", "Take back the rise in admin cost", [admin])] if has_admin else []) + [("Commercial", "Improve on-time delivery", [delivery])]
        S["costs"] = {"id": "costs", "name": "A forecast on the cost commitments", "desc": "Operations holds the cost to make" + (" and reprices steel" if steel else "") + (". Finance takes back the rise in admin." if has_admin else "."),
                      "moves": cost_moves, "lever": "Cost commitments", "parts": parts,
                      "sizing": hold_sizing + " " + (steel_sizing + " " if steel else "") + (admin_sizing if has_admin else "")}
        S["every"] = {"id": "every", "name": "A forecast on every modelled commitment", "desc": "Add the on-time delivery work. Retention offers are not modelled (see below).", "moves": cost_moves + [delivery],
                      "lever": "Every modelled commitment", "sizing": "Cost commitments plus a 6 point rise in customer score from on-time delivery (a proposal)."}
        if has_admin:
            S["admin"] = {"id": "admin", "name": "Take back the rise in admin cost", "desc": "Your own lever, on its own.", "moves": [admin], "lever": f"Operating expenses {admin['payload']['percent']:.1f}% lower", "sizing": admin_sizing, "own": True}
    else:
        S["delivery"] = {"id": "delivery", "name": "Improve on-time delivery", "desc": "Fix late orders, which the customer score reflects.", "moves": [delivery], "lever": "Customer score +6", "sizing": "A 6 point rise is a proposal; the supplier records show on-time delivery below 85% for the largest steel supplier."}
        S["price"] = {"id": "price", "name": "Raise prices by 3%", "desc": "Test the price lever against retention.", "moves": [price3], "lever": "Prices +3%", "sizing": "A 3% rise is a proposal.", "flag": "Volume loss rests on an assumed elasticity of 0.5, and higher prices add to churn."}
    return list(S.values()), notes


NOT_MODELLED = {
    "ops": [],
    "finance": [("Retention offer to existing accounts", "No retention engine is calibrated for this business. Any effect would be an assumption, so none is shown.")],
    "commercial": [
        ("Retention offer to existing accounts", "No retention engine is calibrated for this business. Any effect would be an assumption, so none is shown."),
        ("New customer push", "No acquisition engine is calibrated, and there is no cost-per-customer history by channel."),
        ("Interview the detractors, then fix the cause", "There is no account-level survey data, so the cause cannot be tested. This is a hypothesis step, not a modelled move."),
    ],
}


# ---------------------------------------------------------------- the pack

def _belief_and_tiles(chair: str, b: dict, ser: dict, joint_info: Optional[dict]) -> Tuple[str, Tuple[str, str], List[dict]]:
    L, six, n = b["L"], b["six"], b["n"]
    cr = b["cost_share_pct"]
    miss = len(b["months_without_cash_figure"])
    if chair == "ops":
        d_op = six["OpMargin_pct"] - L["OpMargin_pct"]
        d_cr = cr[n] - six["CostShare_pct"]
        lost = d_cr / 100 * L["Revenue_000s"]
        ps = b["production_share_of_margin_fall_pct"]
        direction = "fallen" if d_op > 0 else "risen"
        lead = f"Operating margin has {direction} from {pc(six['OpMargin_pct'])} in {nice(b['six_months_ago'])} to {pc(L['OpMargin_pct'])} in {nice(b['latest'])}. The bridge shows which cost line moved it."
        finding = (f"{n0(ps)}% of the change in operating margin sits in the cost to make. Cost of revenue has gone from {pc(six['CostShare_pct'], 0)} to {pc(cr[n], 0)} of revenue."
                   if ps is not None else "The cost to make cannot be separated from the other lines with this data.")
        tiles = [{"value": n0(ps) + "%" if ps is not None else "n/a", "label": "of the change sits in the cost to make", "note": f"{sg(d_cr, p1)} of {p1(abs(d_op))} points"},
                 {"value": rs(lost), "label": "of margin lost each month to cost of revenue", "note": f"against the cost ratio in {nice(b['six_months_ago'])}"},
                 {"value": pc(L["GrossMargin_pct"]), "label": "Gross margin now", "note": f"was {pc(six['GrossMargin_pct'])} in {nice(b['six_months_ago'])}"}]
        return lead, ("It is a pricing issue. Another price rise will fix it.", finding), tiles
    if chair == "finance":
        falls = 0
        oi = ser["OperatingIncome_000s"]
        for i in range(n, 0, -1):
            if oi[i] < oi[i - 1]:
                falls += 1
            else:
                break
        lead = (f"Operating income has fallen for {falls} month{'s' if falls != 1 else ''} running. " if falls else "Operating income has not fallen in the latest month. ") \
            + (f"{miss} month{'s' if miss != 1 else ''} in the series {'has' if miss == 1 else 'have'} no cash figure." if miss else "Every month has a cash figure.")
        if joint_info:
            s_, j_ = joint_info["claimed_sum"], joint_info["joint"]
            finding = (f"Added up, the owners' options promise {rs(s_)} a month. Run together through the engine they deliver {rs(j_)}. "
                       + (f"{rs(s_ - j_)} a month is counted twice." if joint_info["overlap"] > joint_info["tolerance"] else "In this model they do not overlap materially."))
        else:
            finding = "The owners' options could not be run together."
        tiles = [{"value": rs(L["OperatingIncome_000s"]), "label": "Operating income this month", "note": f"was {rs(six['OperatingIncome_000s'])} in {nice(b['six_months_ago'])}"},
                 {"value": pc(L["OpMargin_pct"]), "label": "Operating margin", "note": f"was {pc(six['OpMargin_pct'])}"},
                 {"value": f"{miss} of {b['months']}", "label": "months with no cash figure", "note": "disclose before sign-off"}]
        return lead, ("Each owner has given me a recovery number. I add them up and take the total to the board.", finding), tiles
    valid = [(i, v) for i, v in enumerate(b["nps"]) if v is not None]       # the survey feed has gaps; use the months that have a value
    (i0, nps0), (i1, nps1) = valid[0], valid[-1]
    p0 = ser["Period"][i0]
    nrr0, nrr1 = ser["NRR_pct"][0], L["NRR_pct"]
    cust = L["Customers"] - six["Customers"]
    leak = (100 - L["NRR_pct"]) / 100 * L["Revenue_000s"] * 12
    nps_move = nps1 - nps0
    lead = (f"Net Promoter Score has {'fallen' if nps_move < 0 else 'risen'} {n0(abs(nps_move))} points since {nice(p0)}. "
            f"Retention is {pc(nrr1)}, against {pc(nrr0)} at the start of the series.")
    finding = (f"Net Promoter Score has {'fallen' if nps_move < 0 else 'risen'} {n0(abs(nps_move))} points and retention is {pc(nrr1)}. "
               f"{sg(cust, n0)} customers in six months {'hide' if nrr1 < nrr0 else 'sit beside'} the change in existing accounts.")
    tiles = [{"value": n0(nps1), "label": "Net Promoter Score now", "note": f"was {n0(nps0)} in {nice(p0)}"},
             {"value": pc(nrr1), "label": "Net revenue retention", "note": f"was {pc(nrr0)}. {sg(cust, n0)} customers in six months."},
             {"value": rs(leak), "label": "of yearly revenue not retained", "note": "revenue below 100% retention, at this month's level"}]
    return lead, ("The customer count is up, so customers are happy. Growth comes from new accounts.", finding), tiles


METRIC = {
    "ops": {"key": "GrossMargin_pct", "unit": "Gross margin", "fmt": "pct"},
    "finance": {"key": "OperatingIncome_000s", "unit": "Operating income a month", "fmt": "inr_000s"},
    "commercial": {"key": "NRR_pct", "unit": "Net revenue retention", "fmt": "pct"},
}
WHO = {"ops": ("Arjun", "Operations Director", "Operations"), "finance": ("Kavita", "Finance Director", "Finance"), "commercial": ("Anita", "Commercial Director", "Commercial")}


def _effect_text(chair: str, d: dict, cur: dict) -> str:
    if chair == "commercial":
        t = f"{sg(d['NRR_pct'], p1)} points retention"
        if abs(d["Revenue_000s"]) >= 1:
            t += f", {sg(d['Revenue_000s'], rs)} revenue a month"
        if abs(d["OperatingIncome_000s"]) >= 1:
            t += f", operating income {sg(d['OperatingIncome_000s'], rs)} a month"
        return t
    return f"{sg(d['OperatingIncome_000s'], rs)} a month"


def _card2(chair: str, cur: dict, d: dict, is_base: bool) -> str:
    if chair == "ops":
        return f"Operating income {rs(cur['OperatingIncome_000s'])} a month" if is_base or abs(d["OperatingIncome_000s"]) < 1 else f"{sg(d['OperatingIncome_000s'], rs)} operating income a month"
    if chair == "finance":
        return f"Free cash flow about {rs(cur['FCF_000s'])} a month (operating income × recent cash conversion)"
    return f"Revenue {rs(cur['Revenue_000s'])} a month" if is_base or abs(d["Revenue_000s"]) < 1 else f"{sg(d['Revenue_000s'], rs)} revenue a month"


def _dots(chair: str, s: dict, cur: dict, d: dict) -> List[List[str]]:
    head = [["The move", s["lever"], ""]]
    if chair == "ops":
        return head + [["Cost of revenue", pc(cur["CostShare_pct"]), f"{sg(d['CostShare_pct'], p1)} pts vs carrying on"],
                       ["Gross margin", pc(cur["GrossMargin_pct"]), f"{sg(d['GrossMargin_pct'], p1)} pts vs carrying on"],
                       ["Operating income", rs(cur["OperatingIncome_000s"]), f"{sg(d['OperatingIncome_000s'], rs)} vs carrying on"]]
    if chair == "finance":
        return head + [["Gross margin", pc(cur["GrossMargin_pct"]), f"{sg(d['GrossMargin_pct'], p1)} pts vs the trend"],
                       ["Operating income", rs(cur["OperatingIncome_000s"]), f"{sg(d['OperatingIncome_000s'], rs)} vs the trend"],
                       ["Free cash flow", rs(cur["FCF_000s"]), f"{sg(d['FCF_000s'], rs)} vs the trend"]]
    return head + [["Retention", pc(cur["NRR_pct"]), f"{sg(d['NRR_pct'], p1)} pts vs no action"],
                   ["Revenue", rs(cur["Revenue_000s"]), f"{sg(d['Revenue_000s'], rs)} vs no action"],
                   ["Operating income", rs(cur["OperatingIncome_000s"]), f"{sg(d['OperatingIncome_000s'], rs)} vs no action"]]


def _outbound(chair: str, s: dict, d: dict, period: str) -> List[List[str]]:
    lines: List[List[str]] = []
    if chair != "finance":
        lines.append(["Finance", f"Operating income {sg(d['OperatingIncome_000s'], rs)} a month and free cash flow about {sg(d['FCF_000s'], rs)} by {nice(period)}."])
    if chair != "ops":
        lines.append(["Operations", f"Gross margin {sg(d['GrossMargin_pct'], p1)} points and cost of revenue {sg(d['CostOfRevenue_000s'], rs)} a month by {nice(period)}."])
    if chair != "commercial":
        lines.append(["Commercial", f"Retention {sg(d['NRR_pct'], p1)} points and revenue {sg(d['Revenue_000s'], rs)} a month by {nice(period)}."])
    for m in s["moves"]:
        p = {**ME.MOVE_CATALOG[m["type"]]["defaults"], **m["payload"]}
        if m["type"] == "switch_supplier" and p.get("lead_time_days_delta", 0) > 0:
            lines.append(["Customers", f"{p['lead_time_days_delta']:g} more days of lead time is modelled as {ME.NPS_PER_LEAD_DAY * p['lead_time_days_delta']:.1f} fewer Net Promoter points (an assumption), which the retention engine passes into retention."])
    return lines


def build_pack(rt, chair: str, company: Optional[str] = None, horizon: int = 6, _shared: Optional[dict] = None) -> dict:
    if chair not in CHAIRS:
        return {"error": f"unknown chair '{chair}'; use one of {list(CHAIRS)}"}
    name, ent, err = rt.resolve(company)
    if err:
        return {"error": err}
    b = MV.baseline_payload(name, ent)
    if "error" in b:
        return b
    ser_df = MV.history_frame(ent["monthly"])
    ser = {c: list(ser_df[c]) for c in ser_df.columns}
    H = horizon
    runner = (_shared or {}).get("runner") or Runner(rt, name, H, b["cash_conversion"])
    cogs3 = float(ent["monthly"].sort_values("Period").tail(3)["CostOfRevenue_000s"].sum())
    sup = supplier_context(ent, cogs3)
    who, role, short = WHO[chair]
    metric = METRIC[chair]
    notes: List[str] = []

    specs, spec_notes = option_specs(chair, b, sup, H)
    notes.extend(spec_notes)
    base_res = runner.run([])
    if base_res.get("accepted") is False:
        return {"error": "the baseline forecast could not be produced: " + str(base_res.get("reason"))}
    base_months = runner.months(base_res["baseline_path"])
    final_i = H - 1
    out_s: List[dict] = []
    score_key, score_unit = ("NRR_pct", "points of retention") if chair == "commercial" else ("OperatingIncome_000s", "₹000s of operating income a month")
    for spec in specs:
        res = base_res if not spec["moves"] else runner.run(spec["moves"])
        s = {k: spec[k] for k in ("id", "name", "desc", "lever") if k in spec}
        s["moves"] = spec["moves"]
        s["evidence"] = "assumed" if any(m["type"] in ASSUMED_RESPONSE for m in spec["moves"]) else "data"
        for k in ("sizing", "flag", "own"):
            if spec.get(k):
                s[k] = spec[k]
        if res.get("accepted") is False:
            s.update({"kind": "rejected", "rejected": "Stopped by the engine's plausibility check: " + str(res.get("reason"))})
            out_s.append(s)
            continue
        cur = runner.months(res["path"])
        delta = [_delta(c, bm) for c, bm in zip(cur, base_months)]
        is_base = not spec["moves"]
        band = (res.get("bands") or [{}])[-1]
        hw = None
        if band.get(score_key):
            lo, hi = band[score_key]
            hw = (hi - lo) / 2                                   # half-width of the forecast's own range for the headline metric
        s.update({
            "kind": "baseline" if is_base else "option",
            "run_id": res.get("scenario_run_id"), "input_hash": res.get("input_hash"),
            "confidence": res.get("confidence"), "confidence_reasons": res.get("confidence_reasons", []),
            "backtest": {k: res.get("backtest", {}).get(k) for k in ("passed", "wins", "of", "holdout_months")},
            "warnings": res.get("warnings", []),
            "months": cur, "delta_months": delta, "final": cur[final_i], "delta": delta[final_i],
            "band": {k: v for k, v in band.items() if k != "period"},
            "band_months": [dict(bm) for bm in (res.get("bands") or [])],           # the engine's own range for every month, for the chart
            "noise": hw, "noise_unit": score_unit,
            "distinguishable_from_noise": (abs(delta[final_i][score_key]) > hw) if (hw is not None and not is_base) else None,
            "card": _card2(chair, cur[final_i], delta[final_i], is_base),
            "dots": _dots(chair, s | {"lever": spec["lever"]}, cur[final_i], delta[final_i]),
            "assumptions": move_assumptions(spec["moves"]),
            "outbound": [] if is_base else _outbound(chair, spec, delta[final_i], cur[final_i]["period"]),
            "requires": requires(spec["moves"]) if spec["moves"] else None,
        })
        if not is_base:
            s["effect"] = _effect_text(chair, delta[final_i], cur[final_i])
            if hw is not None:
                dv = delta[final_i][score_key]
                s["range"] = (f"retention {sg(dv - hw, p1)} to {sg(dv + hw, p1)} points" if chair == "commercial"
                              else f"operating income {sg(dv - hw, rs)} to {sg(dv + hw, rs)} a month")
        out_s.append(s)

    # finance: do the owners' separate numbers survive being run together?
    across = None
    joint_info = None
    if chair == "finance":
        parts = next(x for x in specs if x["id"] == "costs")["parts"]
        rows, claimed = [], 0.0
        for owner, label, mv in parts:
            if not mv:
                continue
            r = runner.run(mv)
            if r.get("accepted") is False:
                continue
            d_oi = runner.months(r["path"])[final_i]["OperatingIncome_000s"] - base_months[final_i]["OperatingIncome_000s"]
            claimed += d_oi
            rows.append({"owner": owner, "move": label, "effect_000s": d_oi, "run_id": r.get("scenario_run_id"), "requires": requires(mv)})
        every = next((x for x in out_s if x["id"] == "every" and x.get("kind") == "option"), None)
        if every:
            joint = every["delta"]["OperatingIncome_000s"]
            tol = max(10.0, 0.05 * abs(joint))
            joint_info = {"claimed_sum": claimed, "joint": joint, "overlap": claimed - joint, "tolerance": tol}
            across = {"parts": rows, "added_up_000s": claimed, "run_together_000s": joint, "counted_twice_000s": claimed - joint,
                      "overlap_material": (claimed - joint) > tol, "counted_twice_pct_of_joint": ((claimed - joint) / abs(joint) * 100) if joint else None,
                      "note": "Each part is run alone through the engine and compared with all of them run together. The engine nets moves that touch the same cost line."}
            if joint_info["overlap"] > tol:
                out_s.append({"id": "added", "name": "Every owner's number, added up", "desc": "The total of the separate estimates.", "lever": "Sum of parts", "kind": "rejected",
                              "rejected": f"Not run. Added up, the options promise {rs(claimed)} a month; run together they deliver {rs(joint)}. {rs(claimed - joint)} a month would be counted twice."})

    lead, belief, tiles = _belief_and_tiles(chair, b, ser, joint_info)

    # ranking: each chair is ranked on its own headline (operating income for operations and finance, retention for commercial)
    acts, avoid = [], []
    for s in out_s:
        if s.get("kind") == "rejected":
            avoid.append([s["name"], s["rejected"]])
            continue
        if s.get("kind") != "option":
            continue
        d_oi, d_nrr = s["delta"]["OperatingIncome_000s"], s["delta"]["NRR_pct"]
        if all(abs(v) < 1e-6 for v in s["delta"].values()):
            lead_m = max(ME.MOVE_CATALOG[m["type"]]["lead_months"] for m in s["moves"])
            avoid.append([s["name"], f"The engine shows no effect inside {H} months: it takes {lead_m} months to start. Look further out before ruling it out."])
            continue
        score = s["delta"][score_key]
        if score <= 0:
            other = f" It moves operating income {sg(d_oi, rs)} a month and retention {sg(d_nrr, p1)} points." if chair == "commercial" else ""
            avoid.append([s["name"], f"The engine puts the {'retention' if chair == 'commercial' else 'operating income'} effect at "
                          + (f"{sg(score, p1)} points" if chair == "commercial" else f"{sg(score, rs)} a month") + " against carrying on." + other + (" " + s["flag"] if s.get("flag") else "")])
            continue
        w = WEIGHT.get(s.get("confidence") or "low", 0.5) * EVIDENCE_WEIGHT[s["evidence"]]
        noise = s.get("noise")
        within = s["distinguishable_from_noise"] is False
        what = f"±{p1(noise)} points of retention" if chair == "commercial" else f"±{rs(noise)} a month of operating income"
        noise_note = (f"Smaller than the forecast's own range of about {what}, so it cannot be told apart from noise inside {H} months." if within and noise else None)
        acts.append({"scenario_id": s["id"], "name": s["name"], "effect": s["effect"], "range": s.get("range", ""), "confidence": s["confidence"],
                     "rests": " ".join(s["assumptions"]) or s.get("sizing", ""), "flag": s.get("flag"), "noise_note": noise_note,
                     "score": score, "score_unit": score_unit, "rank_score": score * w, "evidence": s["evidence"], "run_id": s["run_id"], "requires": s["requires"],
                     "distinguishable_from_noise": s["distinguishable_from_noise"], "own": bool(s.get("own"))})
    acts.sort(key=lambda a: -a["rank_score"])
    if acts:
        acts[0]["best"] = True
    extras: List[dict] = []
    if chair == "finance":
        miss = b["months_without_cash_figure"]
        if miss:
            extras.append({"scenario_id": None, "name": "Disclose the data gaps before sign-off", "effect": "Protects the pack", "confidence": "high",
                           "rests": f"{len(miss)} month{'s' if len(miss) != 1 else ''} ({', '.join(nice(p) for p in miss)}) {'has' if len(miss) == 1 else 'have'} no cash figure. A director will find it.", "first": True})
    if chair == "commercial":
        extras.append({"scenario_id": None, "name": "Connect the account-level survey feed", "effect": "Turns a hypothesis into evidence", "confidence": "high",
                       "rests": "The Net Promoter Score in the data is one company-level series. Segments and reasons for leaving need account-level feeds."})

    # inbound: the best option of each other function, on this function's headline metric
    inbound: List[List[str]] = []
    if not (_shared or {}).get("no_inbound"):
        for other in CHAIRS:
            if other == chair:
                continue
            pk = build_pack(rt, other, company, horizon, _shared={"runner": runner, "no_inbound": True})
            best = next((a for a in pk.get("actions", []) if a.get("best")), None)
            if not best:
                continue
            sc = next(x for x in pk["scenarios"] if x["id"] == best["scenario_id"])
            key = metric["key"]
            dv = sc["delta"][key]
            if abs(dv) < (1.0 if metric["fmt"] == "inr_000s" else 0.05):
                continue
            txt = sg(dv, rs) if metric["fmt"] == "inr_000s" else sg(dv, p1) + " points"
            inbound.append([WHO[other][2], f"{sc['name']} would move {metric['unit'].lower()} by {txt} by {nice(sc['final']['period'])}", f"Run {sc['run_id']}."])

    return MV.json_safe({
        "chair": chair, "who": who, "role": role, "company": name, "horizon": H, "data_hash": ent["data_hash"],
        "periods": [m["period"] for m in base_months], "metric": metric,
        "lead": lead, "belief": {"claim": belief[0], "finding": belief[1]}, "tiles": tiles,
        "scenarios": out_s, "actions": acts, "extra_actions": extras, "avoid": avoid,
        "not_modelled": [{"name": n_, "reason": r_} for n_, r_ in NOT_MODELLED[chair]],
        "across": across, "inbound": inbound,
        "supplier_context": sup, "data_notes": notes, "rank_basis": f"Ranked on {score_unit}, weighted by the engine's confidence and by whether the size rests on data (1.0) or an assumed response (0.5).",
        "provenance": {"engine_version": ME.ENGINE_VERSION, "assumptions_version": ME.ASSUMPTIONS_VERSION,
                       "free_cash_flow": f"derived: operating income × {b['cash_conversion']:.2f} (the latest month with both figures, {b['cash_conversion_from']})"},
    }, 6)
