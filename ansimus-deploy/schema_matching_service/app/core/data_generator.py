"""Synthetic data generator simulating 4 real source systems of Meridian Works Ltd, a mid-scale
Indian auto-components manufacturer with three plants (Pune forging, Chennai precision machining,
Aurangabad assembly):
  1. Tally ERP  -> ledger voucher export (CSV, Indian number format, needs GL rollup)
  2. Zoho Books -> GL export + Contacts export (CSV, customer/NRR signal)
  3. PostgreSQL -> employees & plants extract (CSV, headcount ground truth)
  4. Excel      -> manually maintained monthly KPI workbook (xlsx, very messy)

Deliberately injected faults: bad/cryptic column names, null values, duplicate
rows, mixed date formats, Indian numbering (lakhs, commas), unit mismatches
(Lacs vs absolute vs thousands), spelling variants of company names, and
values that require joins/aggregation before they map to the flat target
schema.

Refactored from the original notebook so generation is deterministic per
`seed` rather than relying on module-level global state, and so ground truth
(`TRUTH`) travels alongside the generated sources for downstream evaluation.
"""
from __future__ import annotations

import os
import random
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.core.feeds import generate_feeds
from app.logging_config import get_logger, log_debug

logger = get_logger("pipeline.data_generator")

# The business behind the live version. One legal entity, three plants (see PLANTS below).
COMPANY = "Meridian Works Ltd"
COMPANIES = [COMPANY]
COMPANY_CODE = {COMPANY: "MWL"}
# How each source system spells the company. Everything that needs to resolve a raw company label
# (executor, lineage, evaluation) reads these, so the name lives in one place.
CODE_TO_COMPANY = {code: name for name, code in COMPANY_CODE.items()}
BRANCH_ALIAS = {COMPANY: "Meridian Works"}
BRANCH_TO_COMPANY = {alias: name for name, alias in BRANCH_ALIAS.items()}
COMPANY_NORMALIZE = {
    "mwl": COMPANY, "meridian works": COMPANY, "meridian works ltd": COMPANY, "meridian": COMPANY,
}
PLANTS = [  # (plant_id, plant_name, share of the workforce)
    (1, "Meridian Pune Forging Plant", 0.40),
    (2, "Meridian Chennai Precision Plant", 0.35),
    (3, "Meridian Aurangabad Assembly Plant", 0.25),
]
DEFAULT_MONTHS = 24  # two years, so year-on-year metrics and the advisor's confidence rating are not capped
PERIODS = pd.period_range(end="2024-12", periods=DEFAULT_MONTHS, freq="M")


def make_periods(months: int = DEFAULT_MONTHS) -> pd.PeriodIndex:
    """The window always ends at 2024-12. 13 or more months make true year-on-year metrics computable."""
    if months < 3 or months > 60:
        raise ValueError("months must be between 3 and 60")
    return pd.period_range(end="2024-12", periods=months, freq="M")

LEDGER_MAP = {
    "Revenue": [("Sales Accounts", "Domestic Sales - Auto Components")],
    "COGS": [("Purchase Accounts", "Raw Material Purchase"), ("Direct Expenses", "Factory Power & Fuel")],
    "RD": [("Indirect Expenses", "R&D Lab Consumables"), ("Indirect Expenses", "Product Testing Charges")],
    "SM": [("Indirect Expenses", "Sales Team Salaries"), ("Indirect Expenses", "Dealer Commission")],
    "GA": [("Indirect Expenses", "Admin Office Salaries"), ("Indirect Expenses", "Office Rent & Utilities")],
    "OtherIncome": [("Indirect Income", "Scrap Sales Income")],
    "Interest": [("Indirect Expenses", "Bank Loan Interest")],
    "Tax": [("Indirect Expenses", "Provision for Income Tax")],
}
INCOME_CATS = {"Revenue", "OtherIncome"}

# Ground truth: which ledger line belongs to which P&L category — used both to
# generate the Tally export and, independently, as the evaluation label set
# for the LLM/fallback GL-rollup classifier (app.core.evaluation).
LEDGER_NAME_TO_CATEGORY: dict[str, str] = {
    ledger_name: category for category, entries in LEDGER_MAP.items() for _, ledger_name in entries
}

MONTH_FMTS = ["%b-%y", "%Y-%m", "%B %Y"]


@dataclass
class SourceBundle:
    """Everything generated for one run: the messy raw sources the pipeline
    will ingest, plus the ground truth used only for evaluation (never fed to
    the matching pipeline itself)."""

    sources: dict[str, pd.DataFrame]
    truth: pd.DataFrame
    seed: int
    written_paths: dict[str, str] = field(default_factory=dict)
    feeds: dict[str, pd.DataFrame] = field(default_factory=dict)


class SyntheticDataGenerator:
    """Seedable generator. Each call to `.generate()` with the same seed
    produces byte-identical sources, which matters for reproducible
    evaluation runs."""

    def __init__(self, seed: int = 42, months: int = DEFAULT_MONTHS):
        self.seed = seed
        self.months = months
        self.periods = make_periods(months)
        self._rng = np.random.default_rng(seed)
        random.seed(seed)
        np.random.seed(seed)

    def _base_economics(self) -> pd.DataFrame:
        rows = []
        for c in COMPANIES:
            base_rev = np.random.uniform(28000, 34000)
            for i, p in enumerate(self.periods):
                growth = 1 + np.random.uniform(-0.03, 0.06)
                base_rev = base_rev * growth
                cogs = base_rev * np.random.uniform(0.55, 0.65)
                rd = base_rev * np.random.uniform(0.02, 0.05)
                sm = base_rev * np.random.uniform(0.05, 0.09)
                ga = base_rev * np.random.uniform(0.04, 0.07)
                other_income = base_rev * np.random.uniform(0.002, 0.01)
                interest = base_rev * np.random.uniform(0.01, 0.02)
                tax = base_rev * np.random.uniform(0.015, 0.03)
                capex = base_rev * np.random.uniform(0.03, 0.06)
                ocf = (base_rev - cogs - rd - sm - ga) * np.random.uniform(0.85, 1.05)
                headcount = int(420 + i * np.random.uniform(0.8, 2.2))
                customers = int(95 + i * np.random.uniform(0.4, 1.4))
                nrr = np.random.uniform(88, 108)
                rows.append(
                    dict(
                        Company=c, Period=str(p), Revenue=base_rev, COGS=cogs, RD=rd, SM=sm, GA=ga,
                        OtherIncome=other_income, Interest=interest, Tax=tax, Capex=capex, OCF=ocf,
                        Headcount=headcount, Customers=customers, NRR_pct=nrr,
                    )
                )
        return pd.DataFrame(rows)

    @staticmethod
    def _indian_number(x: float) -> str:
        neg = x < 0
        x = abs(x)
        s = f"{x:,.2f}"
        intp, dec = s.split(".")
        intp = intp.replace(",", "")
        if len(intp) > 3:
            last3 = intp[-3:]
            rest = intp[:-3]
            parts = []
            while len(rest) > 2:
                parts.insert(0, rest[-2:])
                rest = rest[:-2]
            if rest:
                parts.insert(0, rest)
            intp = ",".join(parts) + "," + last3
        out = f"{intp}.{dec}"
        return f"-{out}" if neg else out

    def _gen_tally(self, truth: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for _, r in truth.iterrows():
            code = COMPANY_CODE[r.Company]
            p = pd.Period(r.Period)
            vch_date = p.end_time.strftime("%d-%m-%Y")
            for cat, ledgers in LEDGER_MAP.items():
                total = r[cat]
                n = len(ledgers)
                splits = np.random.dirichlet(np.ones(n)) * total
                for (grp, ledger_name), amt in zip(ledgers, splits):
                    pieces = [amt]
                    if random.random() < 0.15:
                        frac = random.uniform(0.3, 0.7)
                        pieces = [amt * frac, amt * (1 - frac)]
                    for piece in pieces:
                        is_income = cat in INCOME_CATS
                        debit = 0.0 if is_income else piece
                        credit = piece if is_income else 0.0
                        rows.append(
                            {
                                "Cmp Cd": code,
                                "Vch Date": vch_date,
                                "Ledger Name": ledger_name,
                                "Under Grp": grp,
                                "Debit Amt": self._indian_number(debit) if debit else "-",
                                "Credit Amt": self._indian_number(credit) if credit else "-",
                                "Narration": np.nan if random.random() < 0.8 else "Being amount recorded as per invoice",
                            }
                        )
        df = pd.DataFrame(rows)
        dup = df.sample(3, random_state=1)
        df = pd.concat([df, dup], ignore_index=True)
        return df.sample(frac=1.0, random_state=7).reset_index(drop=True)

    def _gen_zoho_contacts(self, truth: pd.DataFrame) -> pd.DataFrame:
        """Customer master. The active count tracks the ground-truth customer count month by month: the opening
        book is onboarded before the window and the rest as the count rises. A further small group onboard and
        churn inside the window, so Status/Churn Date are populated without the active count drifting from truth."""
        rows = []
        cid = 1000
        for c in COMPANIES:
            branch = BRANCH_ALIAS[c]
            n_p = len(self.periods)
            target = np.maximum.accumulate(truth[truth.Company == c].sort_values("Period").Customers.to_numpy())
            tracked = int(target[-1]) + 5
            plan: list[tuple[int, int | None]] = []
            for k in range(tracked):
                rises = np.nonzero(target > k)[0]
                plan.append((int(rises[0]) if len(rises) and rises[0] > 0 else -int(np.random.randint(1, 36)), None))
            for _ in range(max(3, int(0.08 * tracked))):
                start = int(np.random.randint(-12, n_p - 7))
                plan.append((start, start + random.randint(2, 6)))
            for start, churn_idx in plan:
                cid += 1
                rows.append(
                    {
                        "Contact ID": f"CN-{cid}",
                        "Contact Name": f"Customer {cid}",
                        "Branch": branch,
                        "Status": "Active" if churn_idx is None else "Churned",
                        "Onboard Date": str(self.periods[0] + start),
                        "Churn Date": str(self.periods[0] + churn_idx) if churn_idx is not None else None,
                    }
                )
        return pd.DataFrame(rows)

    def _gen_zoho_gl(self, truth: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for _, r in truth.iterrows():
            branch = BRANCH_ALIAS[r.Company]
            rows.append(
                {
                    "Txn Date": str(pd.Period(r.Period)),
                    "Branch": branch,
                    "Account": "Recurring Revenue - NRR Tracker",
                    "Amount": round(r.NRR_pct, 1),
                    "Type": "Info",
                }
            )
        return pd.DataFrame(rows)

    def _gen_postgres(self, truth: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        code = COMPANY_CODE[COMPANY]
        plants = pd.DataFrame([{"plant_id": pid, "plant_name": name, "company_code": code} for pid, name, _ in PLANTS])
        plant_ids = [pid for pid, _, _ in PLANTS]
        plant_weights = np.array([w for _, _, w in PLANTS])
        emp_rows = []
        eid = 5000
        for c in COMPANIES:
            n_p = len(self.periods)
            target = np.maximum.accumulate(truth[truth.Company == c].sort_values("Period").Headcount.to_numpy())
            n_hired = int(target[-1]) + random.randint(5, 15)
            for k in range(n_hired):
                eid += 1
                rises = np.nonzero(target > k)[0]  # the opening workforce joined before the window, the rest as headcount rose
                join_month = int(rises[0]) if len(rises) and rises[0] > 0 else (-int(np.random.randint(1, 60)) if len(rises) else int(np.random.randint(0, n_p)))
                join_date = (self.periods[0] + join_month).start_time + pd.Timedelta(days=random.randint(0, 27))
                exit_date = None
                if random.random() < 0.04 and join_month < n_p - 4:
                    exit_month = min(n_p - 1, join_month + random.randint(3, 10))
                    exit_date = (self.periods[0] + max(exit_month, 0)).start_time
                emp_rows.append(
                    {
                        "employee_id": eid,
                        "plant_id": int(np.random.choice(plant_ids, p=plant_weights)),
                        "join_date": join_date.date().isoformat(),
                        "exit_date": exit_date.date().isoformat() if exit_date is not None else None,
                    }
                )
        employees = pd.DataFrame(emp_rows)
        return plants, employees

    @staticmethod
    def _fmt_period_messy(p: pd.Period, idx: int) -> str:
        d = p.start_time
        fmt = MONTH_FMTS[idx % len(MONTH_FMTS)]
        return d.strftime(fmt)

    def _gen_excel_kpi(self, truth: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for _, r in truth.iterrows():
            p = pd.Period(r.Period)
            idx = list(self.periods).index(p)
            co_short = COMPANY_CODE[r.Company].lower() if random.random() < 0.5 else r.Company.split()[0]  # "mwl" or "Meridian"
            ocf_lacs = r.OCF / 100.0
            capex_lacs = r.Capex / 100.0
            stale = random.random() < 0.25
            hc_manual = r.Headcount - random.randint(3, 10) if stale else r.Headcount
            nrr_str = f"{r.NRR_pct:.1f}%" if random.random() > 0.1 else None
            rows.append(
                {
                    "Co": co_short,
                    "Mth": self._fmt_period_messy(p, idx),
                    "Op Cash Flw (Lacs)": round(ocf_lacs, 2) if random.random() > 0.05 else None,
                    "Capex (Lacs)": round(capex_lacs, 2),
                    "NRR %": nrr_str,
                    "HC": hc_manual if random.random() > 0.05 else None,
                    "Remarks": None,
                }
            )
        df = pd.DataFrame(rows)
        dup = df.sample(4, random_state=3)
        blanks = pd.DataFrame([{c: None for c in df.columns} for _ in range(2)])
        df = pd.concat([df, dup, blanks], ignore_index=True)
        return df.sample(frac=1.0, random_state=11).reset_index(drop=True)

    def generate(self, outdir: str | None = None) -> SourceBundle:
        truth = self._base_economics()
        tally = self._gen_tally(truth)
        zoho_contacts = self._gen_zoho_contacts(truth)
        zoho_gl = self._gen_zoho_gl(truth)
        plants, employees = self._gen_postgres(truth)
        excel_kpi = self._gen_excel_kpi(truth)
        coa_hint = pd.DataFrame(
            [
                {"Under Grp": "Sales Accounts", "hint_category": "Revenue"},
                {"Under Grp": "Purchase Accounts", "hint_category": "COGS"},
                {"Under Grp": "Direct Expenses", "hint_category": "COGS"},
                {"Under Grp": "Indirect Income", "hint_category": "OtherIncome"},
            ]
        )

        sources = {
            "tally": tally,
            "zoho_contacts": zoho_contacts,
            "zoho_gl": zoho_gl,
            "plants": plants,
            "employees": employees,
            "excel_kpi": excel_kpi,
            "coa_hint": coa_hint,
        }
        log_debug(
            logger,
            "synthetic sources generated",
            seed=self.seed,
            shapes={k: list(v.shape) for k, v in sources.items()},
        )

        written: dict[str, str] = {}
        if outdir:
            os.makedirs(outdir, exist_ok=True)
            written["tally"] = f"{outdir}/tally_ledger_export.csv"
            tally.to_csv(written["tally"], index=False)
            written["zoho_contacts"] = f"{outdir}/zoho_contacts_export.csv"
            zoho_contacts.to_csv(written["zoho_contacts"], index=False)
            written["zoho_gl"] = f"{outdir}/zoho_gl_export.csv"
            zoho_gl.to_csv(written["zoho_gl"], index=False)
            written["plants"] = f"{outdir}/pg_plants.csv"
            plants.to_csv(written["plants"], index=False)
            written["employees"] = f"{outdir}/pg_employees.csv"
            employees.to_csv(written["employees"], index=False)
            written["excel_kpi"] = f"{outdir}/manual_kpi_workbook.xlsx"
            excel_kpi.to_excel(written["excel_kpi"], index=False, sheet_name="Monthly KPIs")
            written["coa_hint"] = f"{outdir}/chart_of_accounts_hint.csv"
            coa_hint.to_csv(written["coa_hint"], index=False)
            log_debug(logger, "synthetic sources written to disk", outdir=outdir, files=list(written.values()))

        # Supplementary feeds come last, from their own random stream, so the core data above is unchanged.
        feeds = generate_feeds(truth, self.periods, self.seed)
        if outdir:
            for name, frame in feeds.items():
                written[name] = f"{outdir}/feed_{name}.csv"
                frame.to_csv(written[name], index=False)
        return SourceBundle(sources=sources, truth=truth, seed=self.seed, written_paths=written, feeds=feeds)


def generate_synthetic_sources(seed: int = 42, outdir: str | None = None, months: int = DEFAULT_MONTHS) -> SourceBundle:
    return SyntheticDataGenerator(seed=seed, months=months).generate(outdir=outdir)
