"""Supplementary synthetic feeds that the leadership screens need but the core sources do not carry:
customer survey scores (NPS), average selling price, a supplier-level split of cost of revenue, and cash
tied up in working capital.

* Generated AFTER the core sources, with their own random stream, so adding them never changes the core data.
* The supplier split RECONCILES with the ledger: for every company and month, supplier amounts sum exactly
  to that month's ground-truth cost of revenue (the figure the Tally ledger is generated from).
* They bypass schema matching: clean, already in target shape, flagged synthetic. Real feeds should go
  through the matcher like every other source.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CATEGORIES = [  # (category, base share of cost of revenue, drift per month in share points)
    ("Steel & alloys", 0.34, 0.0045), ("Castings", 0.18, 0.0), ("Electronics & sensors", 0.14, -0.0010),
    ("Packaging", 0.08, 0.0), ("Freight inward", 0.12, 0.0010), ("Power & fuel", 0.14, -0.0020),
]
SUPPLIERS = {
    "Steel & alloys": [("Bharat Steel Corp", 0.60), ("Deccan Alloys", 0.40)],
    "Castings": [("Pune Castings", 0.70), ("Orient Foundry", 0.30)],
    "Electronics & sensors": [("Volt Sensors Asia", 1.0)], "Packaging": [("PackWell", 1.0)],
    "Freight inward": [("Coastal Freight", 1.0)], "Power & fuel": [("StateGrid Supply", 1.0)],
}
SUPPLIER_PROFILE = {  # supplier -> (base on-time-in-full %, base lead days, lead-day drift per month)
    "Bharat Steel Corp": (88, 24, 0.5), "Deccan Alloys": (94, 18, 0.0), "Pune Castings": (89, 28, 0.2),
    "Orient Foundry": (95, 20, 0.0), "Volt Sensors Asia": (80, 49, 0.4), "PackWell": (96, 9, 0.0),
    "Coastal Freight": (85, 12, 0.1), "StateGrid Supply": (99, 2, 0.0),
}


def generate_feeds(truth: pd.DataFrame, periods, seed: int) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed + 9001)
    periods = [str(p) for p in periods]
    n = len(periods)
    survey, price, supplier, wc = [], [], [], []
    for company in truth["Company"].unique():
        t = truth[truth["Company"] == company].set_index("Period")
        nps, nps_drift = rng.uniform(32, 46), rng.uniform(-1.8, -0.4)
        rise_at, price_idx = max(1, n // 3), 100.0
        lead_noise = {s: 0.0 for s in SUPPLIER_PROFILE}
        for i, p in enumerate(periods):
            rev, cogs = float(t.loc[p, "Revenue"]), float(t.loc[p, "COGS"])
            nps = float(np.clip(nps + nps_drift + rng.normal(0, 1.2), -100, 100))
            survey.append({"Company": company, "Period": p, "NPS": round(nps, 1), "Responses": int(rng.integers(25, 80))})
            step = 0.0
            if i == rise_at:
                step = float(rng.uniform(4.0, 7.0)); price_idx *= 1 + step / 100
            else:
                price_idx *= 1 + float(rng.normal(0, 0.002))
            price.append({"Company": company, "Period": p, "Avg_Price_Index": round(price_idx, 2), "List_Price_Change_pct": round(step, 2)})
            shares = np.array([c[1] + c[2] * i for c in CATEGORIES]) * (1 + rng.normal(0, 0.01, len(CATEGORIES)))
            shares = np.clip(shares, 0.01, None); shares = shares / shares.sum()
            for (category, _, _), share in zip(CATEGORIES, shares):
                for name, part in SUPPLIERS[category]:
                    otif0, lead0, drift = SUPPLIER_PROFILE[name]
                    lead_noise[name] += float(rng.normal(0, 0.4))
                    supplier.append({"Company": company, "Period": p, "Supplier": name, "Category": category,
                                     "Amount_000s": round(cogs * float(share) * part, 4),
                                     "OTIF_pct": round(float(np.clip(otif0 - 0.25 * i * (drift > 0) + rng.normal(0, 1.2), 50, 100)), 1),
                                     "Lead_days": round(max(1.0, lead0 + drift * i + lead_noise[name]), 1),
                                     "Single_Source": len(SUPPLIERS[category]) == 1})
            inventory = rev * float(rng.uniform(0.18, 0.26)) * (1 + 0.012 * i)
            receivables, payables = rev * float(rng.uniform(0.30, 0.40)), cogs * float(rng.uniform(0.25, 0.35))
            wc.append({"Company": company, "Period": p, "Inventory_000s": round(inventory, 2), "Receivables_000s": round(receivables, 2),
                       "Payables_000s": round(payables, 2), "Cash_Tied_000s": round(inventory + receivables - payables, 2)})
    return {"survey_nps": pd.DataFrame(survey), "price_index": pd.DataFrame(price),
            "supplier_spend": pd.DataFrame(supplier), "working_capital": pd.DataFrame(wc)}
