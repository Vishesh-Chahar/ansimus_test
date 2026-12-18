"""
RevOps Causal Intelligence API
==============================
A single-file FastAPI port of the RevOps v6 notebook: real SEC quarterly data for
DDOG/SNOW/HUBS/ESTC, three levels of Pearl's Causal Hierarchy (Static SCM, DoubleML,
Temporal PCMCI+SVAR), four business-prediction engines wired into a cross-engine
causal cascade, SQL/PDF retrieval, and a Groq tool-calling agent that ties it together.

QUICK START
-----------
1.  python -m venv .venv && source .venv/bin/activate       (Windows: .venv\\Scripts\\activate)
2.  pip install -r requirements.txt
3.  cp .env.example .env   and fill in GROQ_API_KEY (get one free at console.groq.com)
4.  python main.py                       # runs on http://localhost:8000
        or: uvicorn main:app --reload
5.  Open http://localhost:8000/docs for interactive API docs.

Everything lives in this one file on purpose — there's nothing to wire up across
modules. Optional heavy dependencies (dowhy, econml, gcastle, tigramite, lingam,
faiss, sentence-transformers) degrade gracefully if not installed: the relevant
endpoints fall back to simpler methods and say so in their output rather than
crashing the server.

DATA / RUNTIME FILES
---------------------
Everything the app writes (csvs, uploaded pdfs, faiss indices, causal plots, chat
memory) goes under ./data/ next to this file. Delete that folder any time to reset
all state — nothing else on disk is touched.
"""

import os
import json
import uuid
import shutil
import sqlite3
import warnings
import traceback
from pathlib import Path
from itertools import combinations
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime
import inspect

warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import networkx as nx

import matplotlib
matplotlib.use("Agg")  # headless server — never call plt.show(), only savefig
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches

from scipy.stats import pearsonr
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
from sklearn.preprocessing import StandardScaler

from pydantic import BaseModel, Field, ValidationError

from magma_memory import get_workspace_memory, WorkspaceMemory
from agent_graph import build_agent_graph, AgentDeps
import hashlib
import meridian_data
import meridian_engine
MERIDIAN = None  # the Meridian runtime, set in PART 9 once the API is installed; tools check for None

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ── Optional heavy dependencies — degrade gracefully ────────────────────────
try:
    from dowhy import CausalModel
    DOWHY_OK = True
except ImportError:
    DOWHY_OK = False

try:
    from econml.dml import LinearDML, CausalForestDML
    ECONML_OK = True
except ImportError:
    ECONML_OK = False

try:
    from castle.algorithms import PC as gcastlePC
    GCASTLE_OK = True
except ImportError:
    GCASTLE_OK = False

try:
    from tigramite import data_processing as pp
    from tigramite.pcmci import PCMCI
    from tigramite.independence_tests.parcorr import ParCorr
    TIGRAMITE_OK = True
except ImportError:
    TIGRAMITE_OK = False

try:
    import groq
    GROQ_LIB_OK = True
except ImportError:
    GROQ_LIB_OK = False

try:
    from langchain_community.chat_message_histories import SQLChatMessageHistory
    LANGCHAIN_OK = True
except ImportError:
    LANGCHAIN_OK = False

try:
    from sentence_transformers import SentenceTransformer
    import faiss
    FAISS_OK = True
except ImportError:
    FAISS_OK = False

try:
    import PyPDF2
    PYPDF_OK = True
except ImportError:
    PYPDF_OK = False

try:
    from ddgs import DDGS
    DDGS_OK = True
except ImportError:
    DDGS_OK = False

print(f"[deps] dowhy={DOWHY_OK} econml={ECONML_OK} gcastle={GCASTLE_OK} "
      f"tigramite={TIGRAMITE_OK} groq={GROQ_LIB_OK} langchain={LANGCHAIN_OK} "
      f"faiss={FAISS_OK} pypdf={PYPDF_OK} ddgs={DDGS_OK}")

np.random.seed(42)
PALETTE = ['#00f5d4', '#f72585', '#7209b7', '#3a86ff', '#ffbe0b', '#fb5607']

# ── Runtime data directories ────────────────────────────────────────────────
BASE_DIR   = Path(os.environ.get("ANSIMUS_DATA_DIR") or Path(__file__).resolve().parent) / "data"  # ANSIMUS_DATA_DIR is set by the packaged launcher
CSV_DIR    = BASE_DIR / "csvs"
PDF_DIR    = BASE_DIR / "pdfs"
CAUSAL_DIR = BASE_DIR / "causal_results"
DB_PATH    = BASE_DIR / "memory.db"
MERIDIAN_DB = BASE_DIR / "meridian.db"
SEC_TICKERS = ["DDOG", "SNOW", "HUBS", "ESTC"]  # the reference data; Meridian entities are added beside it, never mixed into it
for d in [CSV_DIR, PDF_DIR, CAUSAL_DIR]:
    d.mkdir(parents=True, exist_ok=True)

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL   = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")


# ═══════════════════════════════════════════════════════════════════════════
# PART 0 — REAL QUARTERLY DATA (DDOG / SNOW / HUBS / ESTC, from SEC filings)
# ═══════════════════════════════════════════════════════════════════════════

def _load_real_data() -> Tuple[pd.DataFrame, pd.DataFrame]:
    NaN = float("nan")
    ddog_rows = [
        ("DDOG","2022-Q1",363040,74574,288466,183408,121280,32847,-49069,-29701,99500,85800,NaN,17000,15100),
        ("DDOG","2022-Q2",406138,83697,322441,196095,131048,34462,-39164,-33782,114300,98900,NaN,18800,16100),
        ("DDOG","2022-Q3",436527,91948,344579,188697,128818,35447,-8383,-6539,104600,89900,NaN,20400,17200),
        ("DDOG","2022-Q4",469395,100524,368871,184151,128142,36656,36011,14814,100000,79000,NaN,21200,17200),
        ("DDOG","2023-Q1",481714,101760,379954,239494,147455,42671,-50076,-23157,155200,133500,NaN,23200,17500),
        ("DDOG","2023-Q2",509460,101854,407606,239494,147455,42671,-22006,-3969,174800,155400,NaN,25500,17700),
        ("DDOG","2023-Q3",547536,103319,444217,240225,156870,51352,-4230,22630,175000,152900,NaN,26100,17900),
        ("DDOG","2023-Q4",589649,102975,486674,243234,163496,43498,27736,55264,155000,155600,115,27300,18000),
        ("DDOG","2024-Q1",611253,109098,502155,269588,173881,45290,12633,42631,215400,189000,NaN,28500,18500),
        ("DDOG","2024-Q2",645279,123499,521780,274599,187005,47558,12618,43824,234100,207700,NaN,29100,19100),
        ("DDOG","2024-Q3",690016,137756,552260,291802,187772,52408,20278,51697,250400,222600,NaN,29600,19700),
        ("DDOG","2024-Q4",737727,145178,592549,317714,208947,59996,8755,45594,170700,155800,117,30000,20000),
    ]
    snow_rows = [
        ("SNOW","FY23-Q1",422371,147930,274441,150798,243912,68497,-188766,-165794,NaN,NaN,174,6322,5900),
        ("SNOW","FY23-Q2",497248,173232,324016,183748,274645,73355,-207732,-222806,NaN,NaN,171,6808,6600),
        ("SNOW","FY23-Q3",557028,190721,366307,211387,284477,76462,-206019,-200936,NaN,NaN,165,7292,7100),
        ("SNOW","FY24-Q1",623599,209414,414185,277412,331558,78453,-273238,-225627,NaN,NaN,151,8167,7400),
        ("SNOW","FY24-Q2",674018,218392,455626,313996,343288,83749,-285407,-226867,NaN,NaN,142,8537,7700),
        ("SNOW","FY24-Q3",734173,231173,503000,277412,331558,78453,-225413,-200976,NaN,NaN,135,8907,7900),
        ("SNOW","FY25-Q1",828709,272517,556192,410794,400822,93148,-348572,-316988,NaN,NaN,128,9822,8100),
        ("SNOW","FY25-Q2",868823,288078,580745,437660,400625,97763,-355303,-316899,NaN,NaN,127,10249,8300),
        ("SNOW","FY25-Q3",942094,301571,640523,NaN,NaN,NaN,NaN,NaN,NaN,NaN,127,10618,8500),
    ]
    hubs_rows = [
        ("HUBS","2022-Q1",395599,72936,322663,92736,136895,42768,-11200,NaN,82200,62600,NaN,143689,6403),
        ("HUBS","2022-Q2",421755,78931,342824,98819,150430,46323,-52300,NaN,40900,22400,NaN,150865,7130),
        ("HUBS","2022-Q3",444931,85039,359892,100428,155310,45749,-12900,NaN,60100,35500,NaN,158905,7250),
        ("HUBS","2022-Q4",469440,90295,379145,103928,157230,45234,-13400,NaN,89100,68300,NaN,167386,7401),
        ("HUBS","2023-Q1",501627,80329,421298,101800,173600,48850,-44800,NaN,103600,85200,NaN,177298,7055),
        ("HUBS","2023-Q2",529109,84956,444153,106200,178600,51100,-118500,NaN,87000,59600,NaN,184924,7136),
        ("HUBS","2023-Q3",557556,85640,471916,111900,179300,51900,-18600,NaN,93300,64700,NaN,194098,7376),
        ("HUBS","2023-Q4",581917,87437,494480,112300,178642,51500,-24400,NaN,114900,94300,NaN,205091,7429),
        ("HUBS","2024-Q1",617427,95088,522339,114400,183600,55850,-44800,NaN,131300,103800,NaN,216840,7600),
        ("HUBS","2024-Q2",637228,95517,541711,116200,188200,56530,-66000,NaN,121700,92100,NaN,228054,7750),
        ("HUBS","2024-Q3",669721,99324,570397,120100,192300,57700,-37500,NaN,164000,129200,NaN,238128,7900),
        ("HUBS","2024-Q4",703872,103900,599972,125000,198000,59000,-30000,NaN,140000,110000,NaN,248000,8100),
    ]
    estc_rows = [
        ("ESTC","FY23-Q1",224918,61976,162942,75831,122776,37325,-73060,-48508,NaN,NaN,NaN,NaN,3700),
        ("ESTC","FY23-Q2",264401,74757,189644,75568,128179,34925,-49028,-47305,NaN,NaN,NaN,NaN,3800),
        ("ESTC","FY23-Q3",223944,61284,162660,71749,105069,31691,-45849,-56726,NaN,NaN,NaN,NaN,3600),
        ("ESTC","FY24-Q1",293543,79720,213823,80690,133169,37939,-36247,-48508,NaN,NaN,NaN,NaN,3900),
        ("ESTC","FY24-Q2",310612,80089,230523,80108,133230,38695,-21539,-24796,NaN,NaN,NaN,NaN,3950),
        ("ESTC","FY24-Q3",274566,75208,199358,77472,126717,34711,-69347,-72574,NaN,NaN,NaN,NaN,3850),
        ("ESTC","FY25-Q1",347118,91757,255361,89332,157357,42673,-33838,-49227,NaN,NaN,NaN,NaN,4100),
        ("ESTC","FY25-Q2",365361,93179,272182,88163,144274,44085,-4426,-25450,NaN,NaN,NaN,NaN,4150),
    ]
    cols = ["Company","Period","Revenue_000s","CostOfRevenue_000s","GrossProfit_000s",
            "RD_000s","SM_000s","GA_000s","OperatingIncome_000s","NetIncome_000s",
            "OCF_000s","FCF_000s","NRR_pct","Customers","Headcount"]
    df = pd.DataFrame(ddog_rows + snow_rows + hubs_rows + estc_rows, columns=cols)

    df["GrossMargin_pct"] = (df["GrossProfit_000s"] / df["Revenue_000s"]).round(4)
    df["RD_pct_Rev"]      = (df["RD_000s"] / df["Revenue_000s"]).round(4)
    df["SM_pct_Rev"]      = (df["SM_000s"] / df["Revenue_000s"]).round(4)
    df["GA_pct_Rev"]      = (df["GA_000s"] / df["Revenue_000s"]).round(4)
    df["OpMargin_pct"]    = (df["OperatingIncome_000s"] / df["Revenue_000s"]).round(4)
    df["FCF_Margin_pct"]  = (df["FCF_000s"] / df["Revenue_000s"]).round(4)
    for raw, col in [("Revenue_000s","Revenue"),("GrossProfit_000s","GrossProfit"),
                      ("RD_000s","RD_Spend"),("SM_000s","SM_Spend"),("GA_000s","GA_Spend"),
                      ("OperatingIncome_000s","OperatingIncome"),("NetIncome_000s","NetIncome"),
                      ("FCF_000s","FCF")]:
        df[col] = df[raw] * 1000

    df = df.sort_values(["Company","Period"]).reset_index(drop=True)
    df["YoY_Rev_Growth"] = df.groupby("Company")["Revenue"].pct_change(4).round(4)
    df["Rev_per_HC"]     = (df["Revenue"] / df["Headcount"].replace(0, np.nan)).round(0)
    df["Total_OpEx"]     = df[["RD_Spend","SM_Spend","GA_Spend"]].fillna(0).sum(axis=1)
    df["Rule_of_40"]     = (df["YoY_Rev_Growth"].fillna(0)*100 + df["OpMargin_pct"]*100).round(2)
    df["SM_Efficiency"]  = (df["Revenue"] / df["SM_Spend"].replace(0, np.nan)).round(4)

    df_ddog = df[df.Company == "DDOG"].copy().reset_index(drop=True)
    return df, df_ddog


df_real, df_ddog = _load_real_data()

# ── Quarterly timeseries — powers the frontend's temporal trend line charts ──
QUARTERLY_METRICS: Dict[str, dict] = {
    "Revenue":         {"label": "Revenue",                   "unit": "currency"},
    "GrossProfit":      {"label": "Gross Profit",              "unit": "currency"},
    "OperatingIncome":  {"label": "Operating Income",          "unit": "currency"},
    "FCF":              {"label": "Free Cash Flow",            "unit": "currency"},
    "GrossMargin_pct":  {"label": "Gross Margin",              "unit": "pct"},
    "OpMargin_pct":     {"label": "Operating Margin",          "unit": "pct"},
    "FCF_Margin_pct":   {"label": "FCF Margin",                "unit": "pct"},
    "YoY_Rev_Growth":   {"label": "YoY Revenue Growth",        "unit": "pct"},
    "Rule_of_40":       {"label": "Rule of 40",                "unit": "pct"},
    "NRR_pct":          {"label": "Net Revenue Retention",     "unit": "pct"},
    "SM_Efficiency":    {"label": "S&M Efficiency (Rev/$S&M)", "unit": "ratio"},
    "Headcount":        {"label": "Headcount",                 "unit": "count"},
}

def get_quarterly_timeseries(company: str = "DDOG", metric_keys: Optional[List[str]] = None) -> dict:
    """Real quarter-by-quarter actuals for one company, for the dashboard's
    temporal trend charts. Distinct from the engine simulation metrics —
    this is ground truth from the SEC filings loaded in PART 0."""
    company = (company or "DDOG").upper()
    sub = df_real[df_real.Company == company].copy()
    if sub.empty:
        return {"error": f"Unknown company '{company}'. Valid: {sorted(df_real.Company.unique().tolist())}"}
    keys = [k for k in (metric_keys or list(QUARTERLY_METRICS)) if k in QUARTERLY_METRICS and k in sub.columns]
    if not keys:
        keys = [k for k in QUARTERLY_METRICS if k in sub.columns]
    sub = sub.sort_values("Period")
    points = []
    for _, row in sub.iterrows():
        pt = {"period": row["Period"]}
        for k in keys:
            v = row[k]
            pt[k] = None if pd.isna(v) else float(v)
        points.append(pt)
    return {
        "company": company,
        "metrics": {k: QUARTERLY_METRICS[k] for k in keys},
        "points": points,
    }

NUMERIC_COLS_L1 = ['SM_Spend','RD_Spend','GA_Spend','Headcount','GrossMargin_pct',
                    'Revenue','OperatingIncome','OpMargin_pct','YoY_Rev_Growth',
                    'FCF','Rule_of_40','SM_Efficiency']
DML_FEATURES = ['GrossMargin_pct','RD_pct_Rev','GA_pct_Rev','Headcount',
                 'YoY_Rev_Growth','SM_Efficiency','OpMargin_pct']
L3_FEATURES = ['SM_Spend','RD_Spend','Revenue','GrossMargin_pct',
               'OperatingIncome','Headcount','SM_Efficiency']


# ═══════════════════════════════════════════════════════════════════════════
# PART 1 — LEVEL 1: STATIC SCM  (PC Algorithm + DoWhy ATE + Refutation)
# ═══════════════════════════════════════════════════════════════════════════

class StaticSCMPipeline:
    """Pearl Level 1 — Associational: 'what drives Revenue?'"""

    def __init__(self, df: pd.DataFrame, treatment_col: str, target_col: str, company: str = None):
        self.df_raw = df.copy()
        self.treatment = treatment_col
        self.target = target_col
        self.company = company
        self.discovered_edges: List[Tuple[str, str]] = []
        self.dag_dot = None
        self.dowhy_model = None
        self.ate_result = None
        self.refute_result = None
        self.df_proc = None
        self.cols: List[str] = []

    def _prepare_data(self):
        df = self.df_raw.select_dtypes(include="number").copy()
        df = df[df.notna().mean()[df.notna().mean() > 0.60].index]
        df = df.fillna(df.median())
        df = df.loc[:, df.std() > 1e-6]
        for col in [self.treatment, self.target]:
            if col not in df.columns:
                raise ValueError(f"Column '{col}' missing after preprocessing.")
        self.df_proc = df
        self.cols = df.columns.tolist()
        return df

    def discover_dag(self):
        df = self._prepare_data()
        data_np = df.values.astype(float)
        if GCASTLE_OK:
            try:
                pc = gcastlePC(variant="stable")
                pc.learn(data_np)
                adj = pc.causal_matrix
                for i in range(len(self.cols)):
                    for j in range(len(self.cols)):
                        if adj[i, j] == 1:
                            self.discovered_edges.append((self.cols[i], self.cols[j]))
            except Exception as e:
                print(f"[PC/gCastle] {e} — falling back to partial correlation.")
                self._correlation_dag(df)
        else:
            self._correlation_dag(df)
        self.dag_dot = self._edges_to_dot()
        return self

    def _correlation_dag(self, df: pd.DataFrame):
        domain_order = {
            'SM_Spend':0,'RD_Spend':0,'GA_Spend':0,'Headcount':0,
            'GrossMargin_pct':1,'SM_Efficiency':1,'RD_pct_Rev':1,
            'Revenue':2,'GrossProfit':2,'YoY_Rev_Growth':2,
            'OperatingIncome':3,'OpMargin_pct':3,'Rule_of_40':3,
            'FCF':4,'NetIncome':4,'NRR_pct':4,
        }
        cols = df.columns.tolist()
        n = len(cols)
        for i, j in combinations(range(n), 2):
            covs = [cols[k] for k in range(n) if k != i and k != j][:4]
            Z = df[covs].values if covs else None
            x = df[cols[i]].values.reshape(-1, 1)
            y = df[cols[j]].values.reshape(-1, 1)
            if Z is not None and Z.shape[0] > Z.shape[1] + 2:
                rx = x - LinearRegression().fit(Z, x).predict(Z)
                ry = y - LinearRegression().fit(Z, y).predict(Z)
            else:
                rx, ry = x.ravel(), y.ravel()
            try:
                r, p = pearsonr(rx.ravel(), ry.ravel())
            except Exception:
                continue
            if abs(r) > 0.25 and p < 0.05:
                li, lj = domain_order.get(cols[i], 2), domain_order.get(cols[j], 2)
                if li < lj:
                    self.discovered_edges.append((cols[i], cols[j]))
                elif lj < li:
                    self.discovered_edges.append((cols[j], cols[i]))

    def _edges_to_dot(self) -> str:
        lines = ["digraph {"]
        for src, dst in self.discovered_edges:
            lines.append(f'  "{src}" -> "{dst}";')
        lines.append("}")
        return "\n".join(lines)

    def estimate_ate(self):
        if not DOWHY_OK:
            print("[DoWhy] not installed — ATE unavailable.")
            return self
        df = self.df_proc
        if self.treatment not in df.columns or self.target not in df.columns:
            return self
        try:
            model = CausalModel(data=df, treatment=self.treatment, outcome=self.target, graph=self.dag_dot)
            self.dowhy_model = model
            identified = model.identify_effect(proceed_when_unidentifiable=True)
            self.ate_result = model.estimate_effect(
                identified, method_name="backdoor.linear_regression",
                control_value=0, treatment_value=1, confidence_intervals=True)
        except Exception as e:
            print(f"[DoWhy] {e}")
        return self

    def refute(self):
        if self.dowhy_model is None or self.ate_result is None:
            return self
        try:
            self.refute_result = self.dowhy_model.refute_estimate(
                self.ate_result, method_name="placebo_treatment_refuter",
                placebo_type="permute", num_simulations=50)
        except Exception as e:
            print(f"[REFUTE] {e}")
        return self

    def get_evaluation_dict(self) -> dict:
        ate = float(self.ate_result.value) if self.ate_result and hasattr(self.ate_result, "value") else np.nan
        p = np.nan
        if self.refute_result:
            rr = getattr(self.refute_result, "refutation_result", {})
            p = rr.get("p_value", np.nan) if isinstance(rr, dict) else np.nan
        return {
            "pipeline": "Static SCM (PC + DoWhy)", "level": "L1 — Associational",
            "treatment": self.treatment, "target": self.target,
            "ate": round(float(ate), 4) if not np.isnan(ate) else None,
            "refute_p_value": round(float(p), 4) if not np.isnan(p) else None,
            "n_edges_discovered": len(self.discovered_edges),
            "dag_dot": self.dag_dot,
        }

    def save_dag_plot(self, path: Path):
        if not self.discovered_edges:
            return None
        G = nx.DiGraph(self.discovered_edges)
        fig, ax = plt.subplots(figsize=(14, 8))
        fig.patch.set_facecolor("#0d0d0d"); ax.set_facecolor("#111")
        pos = nx.spring_layout(G, seed=42, k=2.2)
        nc = ["#f72585" if n == self.target else "#3a86ff" if n == self.treatment else "#00f5d4"
              for n in G.nodes()]
        nx.draw_networkx(G, pos, ax=ax, node_color=nc, node_size=800, font_size=7,
                          font_color="white", edge_color="#888", arrows=True, arrowsize=14,
                          connectionstyle="arc3,rad=0.05")
        ax.set_title(f"L1 Static DAG — {self.company or 'All'} | {self.treatment}→{self.target}",
                     color="white", fontsize=11)
        ax.legend(handles=[mpatches.Patch(color="#f72585", label="Target"),
                            mpatches.Patch(color="#3a86ff", label="Treatment"),
                            mpatches.Patch(color="#00f5d4", label="Other")],
                  facecolor="#1a1a1a", labelcolor="white", fontsize=8)
        ax.axis("off"); plt.tight_layout()
        plt.savefig(path, dpi=150, bbox_inches="tight", facecolor="#0d0d0d")
        plt.close(fig)
        return path


# ═══════════════════════════════════════════════════════════════════════════
# PART 2 — LEVEL 2: DOUBLEML / CAUSAL FOREST  (heterogeneous treatment effects)
# ═══════════════════════════════════════════════════════════════════════════

class DoubleMLPipeline:
    """Pearl Level 2 — Interventional: 'if we set X, what changes, and for whom?'"""

    def __init__(self, df: pd.DataFrame, treatment_col: str, target_col: str, feature_cols: List[str]):
        self.df = df.dropna(subset=[treatment_col, target_col]).copy()
        self.treatment = treatment_col
        self.target = target_col
        self.features = [c for c in feature_cols if c in self.df.columns]
        self.linear_dml = self.forest_dml = None
        self.cate_linear = self.cate_forest = None
        self.ate_linear = self.ate_forest = None
        self.feature_importance = None
        self._X = self._T = self._Y = None

    def _prepare(self):
        cols = self.features + [self.treatment, self.target]
        df = self.df[cols].fillna(self.df[cols].median())
        Y, T, X = df[self.target].values, df[self.treatment].values, df[self.features].values
        X = StandardScaler().fit_transform(X)
        self._X, self._T, self._Y = X, T, Y
        return X, T, Y

    def fit_linear_dml(self):
        if not ECONML_OK:
            return self
        X, T, Y = self._prepare()
        if len(Y) < 10:
            return self
        try:
            self.linear_dml = LinearDML(
                model_y=RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=-1),
                model_t=RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=-1),
                discrete_treatment=False, cv=3)
            self.linear_dml.fit(Y=Y, T=T, X=X)
            self.ate_linear = float(self.linear_dml.ate(X))
            self.cate_linear = self.linear_dml.effect(X)
        except Exception as e:
            print(f"[LinearDML] {e}")
        return self

    def fit_causal_forest(self):
        if not ECONML_OK:
            return self
        X, T, Y = (self._X, self._T, self._Y) if self._X is not None else self._prepare()
        if len(Y) < 10:
            return self
        try:
            self.forest_dml = CausalForestDML(
                model_y=GradientBoostingRegressor(n_estimators=100, random_state=42),
                model_t=GradientBoostingRegressor(n_estimators=100, random_state=42),
                n_estimators=200, random_state=42, cv=3)
            self.forest_dml.fit(Y=Y, T=T, X=X)
            self.ate_forest = float(self.forest_dml.ate(X))
            self.cate_forest = self.forest_dml.effect(X)
            try:
                fi = self.forest_dml.feature_importances_
                self.feature_importance = pd.Series(fi, index=self.features).sort_values(ascending=False)
            except Exception:
                pass
        except Exception as e:
            print(f"[CausalForest] {e}")
        return self

    def simulate_intervention(self, treatment_delta: float) -> dict:
        results = {"treatment_delta": treatment_delta,
                   "avg_baseline_outcome": round(float(self._Y.mean()), 2) if self._Y is not None else None}
        if self.linear_dml is not None:
            results["linear_dml_effect"] = round(float(self.linear_dml.effect(self._X).mean() * treatment_delta), 4)
        if self.forest_dml is not None:
            results["forest_dml_effect"] = round(float(self.forest_dml.effect(self._X).mean() * treatment_delta), 4)
        return results

    def get_evaluation_dict(self) -> dict:
        return {
            "pipeline": "DoubleML/CausalForest", "level": "L2 — Interventional",
            "treatment": self.treatment, "target": self.target,
            "ate_linear_dml": round(self.ate_linear, 4) if self.ate_linear is not None else None,
            "ate_causal_forest": round(self.ate_forest, 4) if self.ate_forest is not None else None,
            "n_samples": len(self._Y) if self._Y is not None else 0,
            "feature_importance": self.feature_importance.head(5).to_dict() if self.feature_importance is not None else {},
        }


# ═══════════════════════════════════════════════════════════════════════════
# PART 3 — LEVEL 3: TEMPORAL PCMCI + SVAR  (counterfactual multi-quarter forecast)
# ═══════════════════════════════════════════════════════════════════════════

class RidgeVAR:
    """
    Small-sample-safe VAR via per-equation Ridge regression.
    Classical OLS VAR (statsmodels) needs T >> N*lag or it's rank-deficient —
    exactly the case with a handful of quarters and several variables. Ridge
    tolerates p >= n gracefully, and lag order is chosen from the actual data
    size instead of blindly using the requested max_lag. Exposes the same
    k_ar / coefs / intercept surface as statsmodels' VARResults, plus a
    forecast(y, steps) method, so the rest of the pipeline needs no changes.
    """

    def __init__(self, alpha: float = 1.0):
        self.alpha = alpha
        self.k_ar: Optional[int] = None
        self.coefs: Optional[np.ndarray] = None       # shape (k_ar, N, N)
        self.intercept: Optional[np.ndarray] = None   # shape (N,)

    @staticmethod
    def select_lag_order(T: int, N: int, max_lag_requested: int) -> int:
        cap_by_vars = max(1, (T - 3) // max(1, N))
        return max(1, min(max_lag_requested, cap_by_vars, T - 3))

    def fit(self, X: np.ndarray, maxlags: int):
        T, N = X.shape
        lag = self.select_lag_order(T, N, maxlags)
        rows = T - lag
        Z = np.zeros((rows, N * lag))
        Y = X[lag:T]
        for r, t in enumerate(range(lag, T)):
            Z[r] = np.concatenate([X[t - l - 1] for l in range(lag)])

        coefs = np.zeros((lag, N, N))
        intercept = np.zeros(N)
        for j in range(N):
            reg = Ridge(alpha=self.alpha, fit_intercept=True)
            reg.fit(Z, Y[:, j])
            intercept[j] = reg.intercept_
            for l in range(lag):
                coefs[l, j, :] = reg.coef_[l * N:(l + 1) * N]

        self.k_ar, self.coefs, self.intercept = lag, coefs, intercept
        return self

    def forecast(self, y: np.ndarray, steps: int) -> np.ndarray:
        history = y.copy()
        preds = []
        for _ in range(steps):
            pred = self.intercept.copy()
            for l in range(self.k_ar):
                pred += self.coefs[l] @ history[-(l + 1)]
            preds.append(pred)
            history = np.vstack([history, pred.reshape(1, -1)])
        return np.array(preds)


class TemporalCausalPipeline:
    """Pearl Level 3 — Counterfactual: 'what would Revenue have been if...' multi-quarter forecasts."""

    def __init__(self, df: pd.DataFrame, feature_cols: List[str] = None, max_lag: int = 3):
        self.df_raw = df.copy()
        self.feature_cols = feature_cols or []
        self.max_lag = max_lag
        self.pcmci_links: Dict[str, dict] = {}
        self.var_model: Optional[RidgeVAR] = None
        self.fitted = False
        self.col_order: List[str] = []
        self._scaler: Optional[StandardScaler] = None
        self._df_proc: Optional[pd.DataFrame] = None

    def _prepare_timeseries(self) -> np.ndarray:
        avail = [c for c in self.feature_cols if c in self.df_raw.columns]
        df = self.df_raw[avail].copy()
        df = df.ffill().fillna(df.median())
        df = df.loc[:, df.std() > 1e-6]
        scaler = StandardScaler()
        arr = scaler.fit_transform(df.values)
        self.col_order, self._scaler, self._df_proc = df.columns.tolist(), scaler, df
        return arr

    def discover_temporal_links(self):
        arr = self._prepare_timeseries()
        T, N = arr.shape
        if TIGRAMITE_OK and T >= 20:
            try:
                dataframe = pp.DataFrame(arr, var_names=self.col_order, datatime=np.arange(T))
                pcmci_runner = PCMCI(dataframe=dataframe, cond_ind_test=ParCorr(significance="analytic"))
                results = pcmci_runner.run_pcmci(tau_min=1, tau_max=self.max_lag, pc_alpha=0.05)
                for j, var_j in enumerate(self.col_order):
                    parents = {}
                    for i, var_i in enumerate(self.col_order):
                        for tau in range(1, self.max_lag + 1):
                            p_val, effect = results["p_matrix"][i, j, tau], results["val_matrix"][i, j, tau]
                            if p_val < 0.05 and abs(effect) > 0.1:
                                parents[(var_i, -tau)] = round(float(effect), 4)
                    if parents:
                        self.pcmci_links[var_j] = parents
            except Exception as e:
                print(f"[PCMCI] {e} — using RidgeVAR fallback.")
                self._var_fallback(arr)
        else:
            self._var_fallback(arr)
        return self

    def _var_fallback(self, arr: np.ndarray):
        """Ridge-regularised VAR — safe even when T is small relative to N (see RidgeVAR docstring)."""
        try:
            res = RidgeVAR(alpha=1.0).fit(arr, maxlags=self.max_lag)
            for j, var_j in enumerate(self.col_order):
                parents = {}
                for tau in range(res.k_ar):
                    for i, var_i in enumerate(self.col_order):
                        coef = res.coefs[tau, j, i]
                        if abs(coef) > 0.05:
                            parents[(var_i, -(tau + 1))] = round(float(coef), 4)
                if parents:
                    self.pcmci_links[var_j] = parents
            self.var_model = res
        except Exception as e:
            print(f"[VAR fallback] {e}")

    def fit_svar(self):
        arr = self._df_proc.values
        try:
            self.var_model = RidgeVAR(alpha=1.0).fit(arr, maxlags=self.max_lag)
            self.fitted = True
        except Exception as e:
            print(f"[SVAR] {e}")
        return self

    def forecast_baseline(self, horizon: int = 12) -> pd.DataFrame:
        if not self.fitted or self.var_model is None:
            self.fit_svar()
        if self.var_model is None:
            return pd.DataFrame()
        try:
            k_ar = self.var_model.k_ar
            y_last = self._scaler.transform(self._df_proc.values[-k_ar:])
            fcast = self._scaler.inverse_transform(self.var_model.forecast(y_last, steps=horizon))
            return pd.DataFrame(fcast, columns=self.col_order, index=[f"t+{i}" for i in range(1, horizon + 1)])
        except Exception as e:
            print(f"[FORECAST] {e}")
            return pd.DataFrame()

    def forecast_intervention(self, horizon: int, interventions: Dict[str, float], treatment_col: str) -> pd.DataFrame:
        if not self.fitted or self.var_model is None:
            self.fit_svar()
        if self.var_model is None:
            return pd.DataFrame()
        try:
            k_ar = self.var_model.k_ar
            seed = self._scaler.transform(self._df_proc.values[-k_ar:].copy())
            iv_std = {}
            for col, val in interventions.items():
                if col in self.col_order:
                    idx = self.col_order.index(col)
                    iv_std[idx] = (val - self._scaler.mean_[idx]) / (self._scaler.scale_[idx] + 1e-9)
            steps = []
            for _ in range(horizon):
                pred = self.var_model.intercept.copy()
                for lag in range(k_ar):
                    pred += self.var_model.coefs[lag] @ seed[-(lag + 1)]
                for idx, val_std in iv_std.items():
                    pred[idx] = val_std
                steps.append(pred.copy())
                seed = np.vstack([seed, pred.reshape(1, -1)])
            fcast = self._scaler.inverse_transform(np.vstack(steps))
            return pd.DataFrame(fcast, columns=self.col_order, index=[f"t+{i}" for i in range(1, horizon + 1)])
        except Exception as e:
            print(f"[INTERVENTION] {e}")
            return pd.DataFrame()

    def get_evaluation_dict(self, horizon=8, treatment_col=None, intervention_val=None) -> dict:
        base = self.forecast_baseline(horizon)
        iv = pd.DataFrame()
        if treatment_col and intervention_val is not None:
            iv = self.forecast_intervention(horizon, {treatment_col: intervention_val}, treatment_col)
        result = {
            "pipeline": "Temporal PCMCI+SVAR", "level": "L3 — Counterfactual",
            "n_temporal_links": sum(len(v) for v in self.pcmci_links.values()),
            "var_lag_order": self.var_model.k_ar if self.var_model else None,
            "forecast_horizon": horizon,
            "baseline_forecast": base.to_dict() if not base.empty else {},
        }
        if not iv.empty and not base.empty:
            shared = [c for c in base.columns if c in iv.columns]
            result["intervention_delta_mean"] = (iv[shared] - base[shared]).mean().to_dict()
        return result


# ═══════════════════════════════════════════════════════════════════════════
# PART 4 — BUSINESS ENGINES  (Pydantic-validated, guardrailed)
# ═══════════════════════════════════════════════════════════════════════════

class CommercialInputs(BaseModel):
    marketing_budget: Optional[float] = Field(None, ge=0)
    marketing_team_size: Optional[int] = Field(None, ge=0, le=500)
    win_rate: Optional[float] = Field(None, ge=0.01, le=0.80)
    discount_rate: Optional[float] = Field(None, ge=0.0, le=0.40)
    sales_reps_ramped: Optional[int] = Field(None, ge=0, le=1000)
    quota_per_rep: Optional[float] = Field(None, ge=0)
    avg_deal_size: Optional[float] = Field(None, ge=0)

class PersistenceInputs(BaseModel):
    customer_score: Optional[float] = Field(None, ge=-100, le=100)
    support_load: Optional[float] = Field(None, ge=0, le=200)
    price_change: Optional[float] = Field(None, ge=0.0, le=0.20)
    feature_usage: Optional[float] = Field(None, ge=0.0, le=1.0)
    product_utilization: Optional[float] = Field(None, ge=0.0, le=1.0)
    existing_revenue: Optional[float] = Field(None, ge=0)
    resolution_time: Optional[float] = Field(None, ge=0)
    avg_contract_months: Optional[int] = Field(None, ge=1, le=60)

class OperatingInputs(BaseModel):
    total_revenue: Optional[float] = Field(None, ge=0)
    headcount: Optional[int] = Field(None, ge=1, le=50000)
    total_costs: Optional[float] = Field(None, ge=0)
    growth_rate: Optional[float] = Field(None, ge=-1.0, le=10.0)
    sales_marketing_spend: Optional[float] = Field(None, ge=0)
    rd_spend: Optional[float] = Field(None, ge=0)
    cost_of_revenue: Optional[float] = Field(None, ge=0)      # manufacturing: lets cost of revenue be moved on its own
    operating_expenses: Optional[float] = Field(None, ge=0)   # R&D + S&M + G&A

class MacroInputs(BaseModel):
    base_interest_rate: Optional[float] = Field(None, ge=0.0, le=0.20)
    credit_spread: Optional[float] = Field(None, ge=0.0, le=0.30)
    growth_rate: Optional[float] = Field(None, ge=-0.5, le=5.0)
    competition_level: Optional[float] = Field(None, ge=0.0, le=1.0)
    market_size_bn: Optional[float] = Field(None, ge=0)
    market_share: Optional[float] = Field(None, ge=0, le=1.0)

VALID_ENGINE_INPUTS = {
    "commercial": set(CommercialInputs.model_fields.keys()),
    "persistence": set(PersistenceInputs.model_fields.keys()),
    "operating": set(OperatingInputs.model_fields.keys()),
    "macro": set(MacroInputs.model_fields.keys()),
}

# (test, message, severity). "hard" rules protect the arithmetic and can NEVER be forced; "soft" rules are
# judgement calls that a person may override with a stated reason (see /engine override_reason).
GUARDRAIL_RULES = [
    (lambda i: i.get("customer_score", 50) > 70 and i.get("support_load", 0) > 20,
     "High satisfaction with very high support load is contradictory", "soft"),
    (lambda i: i.get("win_rate", 0.25) > 0.60, "Win rate above 60% is unusual for a B2B sale", "soft"),
    (lambda i: i.get("discount_rate", 0) > 0.35, "Discount above 35% erodes margin", "soft"),
    (lambda i: i.get("price_change", 0) > 0.12, "A price rise above 12% usually needs evidence of customer tolerance", "soft"),
    (lambda i: i.get("growth_rate", 0) > 3.0, "Growth rate above 300% is outside calibration range", "hard"),
    (lambda i: bool(i.get("total_revenue")) and i.get("cost_of_revenue") is not None
               and not 0.05 <= i["cost_of_revenue"] / i["total_revenue"] <= 1.2,
     "Cost of revenue outside 5%-120% of revenue is not a plausible cost structure", "hard"),
]

def _coerce_numeric(v):
    """Coerce stringified numbers (as tool-calling LLMs sometimes send) into real numbers."""
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            f = float(v.strip().replace(",", "").replace("$", "").replace("%", ""))
            return int(f) if f.is_integer() else f
        except ValueError:
            return v
    return v

def check_guardrails(inputs: dict, force: bool = False):
    """Returns (ok, messages). Soft rules can be overridden with force; hard rules never can."""
    hard = [m for fn, m, sev in GUARDRAIL_RULES if sev == "hard" and fn(inputs)]
    soft = [m for fn, m, sev in GUARDRAIL_RULES if sev == "soft" and fn(inputs)]
    if hard:
        return False, hard + soft
    return (not soft or force), soft

def guardrails_forceable(inputs: dict) -> bool:
    return not any(sev == "hard" and fn(inputs) for fn, _, sev in GUARDRAIL_RULES)

def _sanitise_engine_inputs(engine: str, raw_inputs: dict):
    coerced = {k: _coerce_numeric(v) for k, v in raw_inputs.items()}
    valid = VALID_ENGINE_INPUTS.get(engine, set())
    clean = {k: v for k, v in coerced.items() if k in valid}
    dropped = [k for k in coerced if k not in valid]
    return clean, dropped

def _run_commercial(inp: dict) -> dict:
    budget, mkt_hc = inp.get("marketing_budget", 250_000), inp.get("marketing_team_size", 8)
    win, disc = inp.get("win_rate", 0.22), inp.get("discount_rate", 0.10)
    reps, quota, deal = inp.get("sales_reps_ramped", 10), inp.get("quota_per_rep", 500_000), inp.get("avg_deal_size", 30_000)
    mql = max(1, int(0.04 * np.sqrt(max(budget, 1)) + 15 * mkt_hc))
    opps = max(1, int(mql * 0.18))
    eff = deal * (1 - disc)
    new_cust = max(0, int(opps * win))
    new_arr = min(new_cust * eff, reps * quota * 0.8)
    return {"method": "manual_dag",
            "outputs": {"new_customers": new_cust, "new_recurring_revenue": round(new_arr),
                        "pipeline_value": round(opps * eff), "qualified_leads": mql},
            "explanation": (f"${budget/1e3:.0f}K marketing budget → {mql} qualified leads → "
                             f"{new_cust} new customers at {win:.0%} win rate → ${new_arr/1e3:.0f}K new ARR."),
            "causal_chain": "budget→leads→opps→customers→ARR"}

def _run_persistence(inp: dict) -> dict:
    nps, tick = inp.get("customer_score", 35), inp.get("support_load", 5)
    pi, far = inp.get("price_change", 0.03), inp.get("feature_usage", 0.55)
    cu, base = inp.get("product_utilization", 0.70), inp.get("existing_revenue", 1e6)
    trt, acd = inp.get("resolution_time", 3), inp.get("avg_contract_months", 18)
    churn = max(0.01, 0.18 - 0.001*nps + 0.008*tick + 0.40*pi - 0.002*acd - 0.12*cu - 0.10*far + 0.005*trt)
    grr = max(0.40, 1 - churn)
    upsell = max(0, 0.02 + 0.002*max(nps, 0) + 0.15*far - 0.05*pi)
    nrr = grr + (base * grr * upsell) / (base + 1e-6)
    return {"method": "manual_dag",
            "outputs": {"net_revenue_retained_pct": round(nrr, 4), "gross_retention_rate": round(grr, 4),
                        "churn_rate": round(churn, 4), "retained_revenue": round(base * nrr)},
            "explanation": f"NPS {nps:.0f} → churn {churn*100:.1f}% → NRR {nrr*100:.1f}%.",
            "causal_chain": "satisfaction→churn→GRR→NRR"}

def _run_operating(inp: dict) -> dict:
    rev = inp.get("total_revenue", 5e6)
    cogs, opx = inp.get("cost_of_revenue"), inp.get("operating_expenses")
    if cogs is not None or opx is not None:
        opex = (cogs or 0) + (opx or 0)          # v2: cost of revenue and operating expenses are separate levers
    else:
        opex = inp.get("total_costs")
        opex = opex if opex is not None else rev * 0.85
    growth = inp.get("growth_rate", 0.30)
    ebitda = rev - opex
    margin = ebitda / rev if rev else 0
    fcf = ebitda * 0.79 + rev * 0.03 - rev * 0.04
    outputs = {"operating_profit": round(ebitda), "operating_margin": round(margin, 4),
               "free_cash_flow": round(fcf), "rule_of_40_score": round(growth*100 + margin*100, 1)}
    if cogs is not None and rev:
        outputs["gross_margin"] = round((rev - cogs) / rev, 4)
        outputs["cost_of_revenue_pct"] = round(cogs / rev, 4)
    return {"method": "manual_dag", "outputs": outputs,
            "explanation": (f"Rev {rev/1e6:.1f}M − Costs {opex/1e6:.1f}M → margin {margin:.1%} → "
                             f"Rule-of-40 {growth*100+margin*100:.0f}."),
            "causal_chain": "revenue−costs→operating profit→margin→FCF"}

def _run_macro(inp: dict) -> dict:
    rfr, spread = inp.get("base_interest_rate", 0.045), inp.get("credit_spread", 0.025)
    growth, comp = inp.get("growth_rate", 0.30), inp.get("competition_level", 0.50)
    coc = rfr + spread + 0.04
    ev_arr = max(1, 12*growth - 80*coc + 3*(1-comp))
    irr = max(0.05, growth*0.6 - coc*0.8 + 0.12)
    return {"method": "manual_dag",
            "outputs": {"cost_of_capital": round(coc, 4), "implied_valuation_multiple": round(ev_arr, 2),
                        "projected_5yr_return": round(irr, 4)},
            "explanation": f"WACC {coc:.1%} + {growth:.0%} growth → EV/ARR {ev_arr:.1f}x, 5yr IRR {irr:.1%}.",
            "causal_chain": "rates→WACC→multiple→IRR"}

ENGINE_MAP = {
    "commercial": (CommercialInputs, _run_commercial),
    "persistence": (PersistenceInputs, _run_persistence),
    "operating": (OperatingInputs, _run_operating),
    "macro": (MacroInputs, _run_macro),
}

def run_engine(engine: str, raw_inputs: dict, force: bool = False) -> dict:
    eng = engine.lower().strip()
    if eng not in ENGINE_MAP:
        return {"error": f"Unknown engine '{engine}'. Valid: {list(ENGINE_MAP.keys())}"}
    schema, runner = ENGINE_MAP[eng]
    clean, dropped = _sanitise_engine_inputs(eng, raw_inputs)
    try:
        validated = schema(**{k: v for k, v in clean.items() if v is not None})
        inp = validated.dict(exclude_none=True)
    except ValidationError as e:
        return {"error": str(e), "method": "rejected_by_validation"}
    ok, warnings_list = check_guardrails(inp, force=force)
    if not ok:
        return {"method": "rejected_by_guardrail", "warnings": warnings_list, "forceable": guardrails_forceable(inp),
                "explanation": f"Inputs failed guardrails: {'; '.join(warnings_list)}"}
    try:
        result = runner(inp)
        result["warnings"] = warnings_list
        if dropped:
            result["dropped_inputs"] = dropped
        return result
    except Exception as e:
        return {"error": str(e), "method": "engine_error", "trace": traceback.format_exc()}


# ═══════════════════════════════════════════════════════════════════════════
# PART 5 — CROSS-ENGINE STATE GRAPH  (causal cascade across engines)
# ═══════════════════════════════════════════════════════════════════════════

class CrossEngineStateGraph:
    PROPAGATION_EDGES = [
        ("commercial", "new_recurring_revenue", "persistence", "existing_revenue",
         lambda x: x, "New ARR becomes retention base"),
        ("persistence", "net_revenue_retained_pct", "operating", "growth_rate",
         lambda x: x - 1, "NRR implies organic growth for operating plan"),
        ("operating", "operating_margin", "macro", "growth_rate",
         lambda x: x, "Operating margin signals business quality for valuation"),
        ("operating", "free_cash_flow", "macro", "market_size_bn",
         lambda x: abs(x) * 4 / 1e9, "FCF run-rate feeds EV/ARR calc"),
    ]

    def __init__(self):
        self.G = nx.DiGraph()
        for s_e, s_k, d_e, d_k, _, desc in self.PROPAGATION_EDGES:
            self.G.add_edge(s_e, d_e, src_key=s_k, dst_key=d_k, desc=desc)
        self.engine_states: Dict[str, dict] = {}

    def run_cascade(self, entry_engine: str, entry_inputs: dict) -> Dict[str, dict]:
        results, queue, visited = {}, [(entry_engine, entry_inputs)], set()
        while queue:
            eng, inp = queue.pop(0)
            if eng in visited:
                continue
            visited.add(eng)
            result = run_engine(eng, inp)
            results[eng] = result
            outputs = result.get("outputs", {})
            self.engine_states[eng] = outputs
            for s_e, s_k, d_e, d_k, xfm, _ in self.PROPAGATION_EDGES:
                if s_e == eng and d_e not in visited:
                    val = outputs.get(s_k)
                    if val is not None:
                        try:
                            queue.append((d_e, {d_k: xfm(float(val))}))
                        except Exception:
                            pass
        return results

    def explain_cascade(self, results: Dict[str, dict]) -> str:
        lines = ["CROSS-ENGINE CAUSAL CASCADE", "=" * 40]
        for eng in ["commercial", "persistence", "operating", "macro"]:
            if eng not in results:
                continue
            r = results[eng]
            if "outputs" in r:
                lines.append(f"\n[{eng.upper()}]")
                lines.append(f"  {r.get('explanation', '')[:160]}")
                for s_e, s_k, d_e, d_k, _, desc in self.PROPAGATION_EDGES:
                    if s_e == eng and d_e in results:
                        val = r["outputs"].get(s_k)
                        if val is not None:
                            lines.append(f"  ↓ {desc} → {val:.4g}")
        return "\n".join(lines)


state_graph = CrossEngineStateGraph()


# ═══════════════════════════════════════════════════════════════════════════
# PART 6 — SQL (real data) + PDF/FAISS RETRIEVAL + WEB GUIDELINE FALLBACK
# ═══════════════════════════════════════════════════════════════════════════

for _name, _df in [("real_all", df_real), ("ddog", df_ddog)]:
    _df.to_csv(CSV_DIR / f"{_name}.csv", index=False)

_SQL_CONN: Optional[sqlite3.Connection] = None

def reset_sql_conn() -> None:
    """Drop the cached in-memory SQL database so newly written CSVs (an ingest) become queryable."""
    global _SQL_CONN
    if _SQL_CONN is not None:
        try:
            _SQL_CONN.close()
        except Exception:
            pass
    _SQL_CONN = None

def get_sql_conn() -> sqlite3.Connection:
    global _SQL_CONN
    if _SQL_CONN is None:
        _SQL_CONN = sqlite3.connect(":memory:", check_same_thread=False)
        for p in CSV_DIR.glob("*.csv"):
            pd.read_csv(p).to_sql(p.stem, _SQL_CONN, if_exists="replace", index=False)
    return _SQL_CONN


def _create_sql_history(session_id: str):
    if not LANGCHAIN_OK:
        return None
    try:
        sig = inspect.signature(SQLChatMessageHistory)
        kwargs = {"session_id": session_id}
        if "connection_string" in sig.parameters:
            kwargs["connection_string"] = f"sqlite:///{DB_PATH}"
        elif "connection" in sig.parameters:
            from sqlalchemy import create_engine
            kwargs["connection"] = create_engine(f"sqlite:///{DB_PATH}")
        else:
            return SQLChatMessageHistory(session_id=session_id)
        return SQLChatMessageHistory(**kwargs)
    except Exception:
        try:
            return SQLChatMessageHistory(session_id=session_id, connection_string=f"sqlite:///{DB_PATH}")
        except TypeError:
            from sqlalchemy import create_engine
            return SQLChatMessageHistory(session_id=session_id, connection=create_engine(f"sqlite:///{DB_PATH}"))


def run_sql_query(sql: str, max_rows: int = 50) -> str:
    try:
        conn = get_sql_conn()
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchmany(max_rows)
        return json.dumps({"columns": cols, "rows": [dict(zip(cols, r)) for r in rows],
                            "truncated": len(rows) == max_rows}, default=str)
    except Exception as e:
        return json.dumps({"error": str(e)})

def generate_csv_metadata() -> dict:
    return {fn.name: {"table_name": fn.stem, "columns": pd.read_csv(fn, nrows=0).columns.tolist(),
                       "num_rows": sum(1 for _ in open(fn)) - 1}
            for fn in CSV_DIR.glob("*.csv")}

get_sql_conn()

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
_embedder = None
_faiss_index, _faiss_chunks = None, []
_guide_index, _guide_chunks = None, []

def get_embedder():
    global _embedder
    if _embedder is None:
        _embedder = SentenceTransformer(EMBED_MODEL)
    return _embedder

def ingest_pdf(path: Path, is_guideline: bool = False) -> int:
    global _faiss_index, _faiss_chunks, _guide_index, _guide_chunks
    if not (FAISS_OK and PYPDF_OK):
        print("[PDF] faiss/sentence-transformers/PyPDF2 not installed — skipping ingestion.")
        return 0
    text = ""
    with path.open("rb") as f:
        for pg in PyPDF2.PdfReader(f).pages:
            text += (pg.extract_text() or "") + "\n"
    words = text.split()
    chunks, i = [], 0
    while i < len(words):
        chunks.append(" ".join(words[i:i + 400])); i += 320
    if not chunks:
        return 0
    emb = get_embedder()
    vecs = emb.encode(chunks, convert_to_numpy=True, show_progress_bar=False)
    vecs = vecs / (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)
    if is_guideline:
        if _guide_index is None:
            _guide_index = faiss.IndexFlatIP(vecs.shape[1])
        start = len(_guide_chunks)
        _guide_index.add(vecs.astype(np.float32))
        for i, c in enumerate(chunks):
            _guide_chunks.append({"text": c, "source": path.name, "id": start + i})
    else:
        if _faiss_index is None:
            _faiss_index = faiss.IndexFlatIP(vecs.shape[1])
        start = len(_faiss_chunks)
        _faiss_index.add(vecs.astype(np.float32))
        for i, c in enumerate(chunks):
            _faiss_chunks.append({"text": c, "source": path.name, "id": start + i})
    return len(chunks)

def search_pdf(query: str, k: int = 4) -> str:
    if _faiss_index is None or _faiss_index.ntotal == 0:
        return json.dumps({"error": "No PDFs ingested."})
    q = get_embedder().encode([query], convert_to_numpy=True)
    q = q / (np.linalg.norm(q, keepdims=True) + 1e-9)
    D, I = _faiss_index.search(q.astype(np.float32), min(k, _faiss_index.ntotal))
    return json.dumps([{"text": _faiss_chunks[i]["text"][:400], "source": _faiss_chunks[i]["source"],
                         "score": float(D[0][r])} for r, i in enumerate(I[0]) if 0 <= i < len(_faiss_chunks)])

def get_rule_context(query: str, k: int = 6) -> str:
    if _guide_index is None or _guide_index.ntotal == 0:
        return ""
    q = get_embedder().encode([query], convert_to_numpy=True)
    q = q / (np.linalg.norm(q, keepdims=True) + 1e-9)
    D, I = _guide_index.search(q.astype(np.float32), min(k, _guide_index.ntotal))
    blocks = []
    for score, idx in zip(D[0], I[0]):
        if idx < 0 or idx >= len(_guide_chunks):
            continue
        ch = _guide_chunks[idx]
        blocks.append(f"[{ch['source']} | score:{score:.3f}]\n{ch['text'].strip()}")
    if not blocks:
        return ""
    return "=== AUTHORITATIVE GUIDELINES ===\n" + "\n\n".join(blocks) + "\n=== END GUIDELINES ===\n"

def get_guideline_context_with_web_fallback(query: str, k: int = 6) -> dict:
    local = get_rule_context(query, k=k)
    if local:
        return {"text": local, "source": "guideline"}
    if not DDGS_OK:
        return {"text": "", "source": "none"}
    try:
        with DDGS(timeout=8) as ddgs:
            results = list(ddgs.text(f"SaaS B2B benchmark {query}", max_results=4))
        blocks = [f"[Web: {r.get('title','')} | {r.get('href','')}]\n{r.get('body','')}"
                  for r in results if r.get("body")]
        if blocks:
            return {"text": ("=== WEB SEARCH RESULTS (informative — not binding) ===\n" + "\n\n".join(blocks)
                              + "\n=== END WEB SEARCH RESULTS ===\n"), "source": "web"}
    except Exception as e:
        print(f"[DDGS] {e}")
    return {"text": "", "source": "none"}


# ═══════════════════════════════════════════════════════════════════════════
# PART 6.5 — ECLAIR: AMBIGUITY DETECTION & CLARIFICATION PIPELINE
# ═══════════════════════════════════════════════════════════════════════════
"""
Implements the ECLAIR pattern (Murzaku et al., "ECLAIR: Enhanced Clarification
for Interactive Responses", AAAI-25): a set of modular, swappable "ambiguity
agents" independently inspect the user's query for (a) missing/insufficient
data, (b) contradictory or inconsistent data, (c) unknown/incorrect data
references, and (d) generic lexical/contextual confusion. Every agent's
verdict (fired or not, plus a description and detail) is folded into a single
prompt that is handed to ONE LLM call, which decides in a single pass whether
clarification is needed and, if so, generates the clarification question and
a short list of selectable options — mirroring ECLAIR's unified prompt-based
architecture rather than a brittle "detect-then-ask" two-stage pipeline.
"""

import re

VALID_COMPANIES = ["DDOG", "SNOW", "HUBS", "ESTC"]      # extended in place when a business is ingested
TOOL_COMPANY_ENUM = ["DDOG", "SNOW", "HUBS", "ESTC", "ALL"]
COMPANY_ALIASES: Dict[str, str] = {}              # lower-case alias -> canonical entity name
VALID_ENGINES   = ["commercial", "persistence", "operating", "macro"]

# Loose/colloquial terms users type -> the set of real columns they could mean.
COLUMN_ALIASES: Dict[str, List[str]] = {
    "spend":      ["SM_Spend", "RD_Spend", "GA_Spend", "Total_OpEx"],
    "margin":     ["GrossMargin_pct", "OpMargin_pct", "FCF_Margin_pct"],
    "growth":     ["YoY_Rev_Growth"],
    "cost of revenue": ["CostOfRevenue_000s", "GrossMargin_pct"],
    "cogs":       ["CostOfRevenue_000s", "GrossMargin_pct"],
    "price":      ["Avg_Price_Index"],
    "satisfaction": ["NPS"],
    "efficiency": ["SM_Efficiency", "Rule_of_40"],
    "retention":  ["NRR_pct"],
    "headcount":  ["Headcount", "Rev_per_HC"],
    "profit":     ["GrossProfit", "OperatingIncome", "NetIncome", "FCF"],
}

# Common finance shorthand that ISN'T actually a column in this dataset.
UNSUPPORTED_METRICS = ["cac", "ltv", "arr", "mrr", "churn", "tam", "burn multiple",
                       "oee", "downtime", "scrap rate", "yield", "takt time", "throughput"]   # manufacturing measures nobody feeds in yet

_PERIOD_RE        = re.compile(r'\b(?:(FY)?\s?(\d{2,4})[\s-]?Q([1-4])|(\d{4})-(0[1-9]|1[0-2]))\b', re.IGNORECASE)
_MONTH_NAME_RE    = re.compile(r'\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(20\d\d)\b', re.IGNORECASE)
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_VAGUE_PRONOUN_RE = re.compile(r'\b(this|that|it|the company|the deal|the metric|these)\b', re.IGNORECASE)

# session_id -> {"original_message": str, "reason": str}  (persisted in SQLite so a restart does not lose a pending question)
_PENDING_CLARIFICATIONS = meridian_data.SqliteDict(MERIDIAN_DB, "pending_clarifications")


def _mentioned_companies(text: str) -> List[str]:
    found = [c for c in VALID_COMPANIES if re.search(rf'\b{re.escape(c)}\b', text, re.IGNORECASE)]
    low = (text or "").lower()
    for alias, canon in COMPANY_ALIASES.items():
        if canon not in found and re.search(rf'\b{re.escape(alias)}\b', low):
            found.append(canon)
    return found

def _mentioned_periods(text: str) -> List[str]:
    """Quarters come back as 'FY23-Q1'/'2024-Q4', months as 'YYYY-MM' (also from 'Dec 2024')."""
    out = []
    for m in _PERIOD_RE.finditer(text):
        out.append(f"{m.group(4)}-{m.group(5)}" if m.group(4) else f"{(m.group(1) or '').upper()}{m.group(2)}-Q{m.group(3)}")
    for m in _MONTH_NAME_RE.finditer(text):
        out.append(f"{m.group(2)}-{_MONTHS.index(m.group(1).lower()[:3]) + 1:02d}")
    return out


# ── Agent 1: Entity (company) ambiguity — mirrors ECLAIR's entity-linking agent
def agent_entity_company(message: str, hist_text: str) -> dict:
    desc = f"Resolves which company or companies the query refers to among {', '.join(VALID_COMPANIES)}."
    if _mentioned_companies(message):
        return {"name": "entity_company", "description": desc, "ambiguity_detected": False}
    if _VAGUE_PRONOUN_RE.search(message) and not _mentioned_companies(hist_text):
        return {"name": "entity_company", "description": desc, "ambiguity_detected": True,
                "detail": ("Query refers to 'this/it/the company' but no company ticker has been "
                           "established earlier in the conversation and none is named here."),
                "options": VALID_COMPANIES}
    return {"name": "entity_company", "description": desc, "ambiguity_detected": False}


# ── Agent 2: Column/metric-alias ambiguity — mirrors ECLAIR's concept-graph agent
def agent_column_alias(message: str) -> dict:
    desc = "Detects loose financial terms (e.g. 'spend', 'margin') that map to several real data columns."
    low = message.lower()
    for alias, cols in COLUMN_ALIASES.items():
        if re.search(rf'\b{alias}\b', low) and not any(c.lower() in low for c in cols):
            return {"name": "column_alias", "description": desc, "ambiguity_detected": True,
                    "detail": f"'{alias}' could refer to any of: {', '.join(cols)}.",
                    "options": cols}
    return {"name": "column_alias", "description": desc, "ambiguity_detected": False}


# ── Agent 3: Unknown/incorrect metric — flags requests for data we don't have
def agent_unknown_metric(message: str) -> dict:
    desc = "Flags common finance shorthand (CAC, ARR, churn, etc.) that is not present in this dataset."
    low = message.lower()
    hit = next((m for m in UNSUPPORTED_METRICS if re.search(rf'\b{re.escape(m)}\b', low)), None)
    if hit:
        closest = ["Revenue", "GrossMargin_pct", "NRR_pct", "SM_Efficiency", "Rule_of_40"]
        return {"name": "unknown_metric", "description": desc, "ambiguity_detected": True,
                "detail": f"'{hit.upper()}' is not a tracked column in this dataset.",
                "options": closest}
    return {"name": "unknown_metric", "description": desc, "ambiguity_detected": False}


# ── Agent 4: Data-gap agent — checks the requested company/period actually has data
def agent_data_gap(message: str) -> dict:
    desc = "Checks whether the specific company/period combination requested actually has data."
    companies, periods = _mentioned_companies(message), _mentioned_periods(message)
    if not companies or not periods:
        return {"name": "data_gap", "description": desc, "ambiguity_detected": False}
    gaps = []
    for co in companies:
        df_co = df_real[df_real.Company == co]
        for per in periods:
            if re.fullmatch(r"\d{4}-\d{2}", per):      # a month: checked against the monthly Meridian data
                if MERIDIAN is None or not MERIDIAN.has_period(co, per):
                    gaps.append(f"{co} has no monthly records for {per}")
                continue
            norm = per.replace(" ", "").upper()
            row = df_co[df_co.Period.str.replace(" ", "").str.upper() == norm]
            if row.empty:
                gaps.append(f"{co} has no records for {per}")
            elif all(c in row.columns for c in NUMERIC_COLS_L1):
                nan_cols = [c for c in NUMERIC_COLS_L1 if pd.isna(row[c]).all()]
                if nan_cols:
                    gaps.append(f"{co} {per} is missing: {', '.join(nan_cols[:5])}")
    if gaps:
        return {"name": "data_gap", "description": desc, "ambiguity_detected": True,
                "detail": "; ".join(gaps),
                "options": ["Use nearest available quarter", "Use a different company",
                            "Proceed anyway with available fields"]}
    return {"name": "data_gap", "description": desc, "ambiguity_detected": False}


# ── Agent 5: Contradiction agent — catches internally-inconsistent requests
def agent_contradiction(message: str) -> dict:
    desc = "Flags internally contradictory requests (e.g. treatment == target, conflicting engines)."
    low = message.lower()
    engines_hit = [e for e in VALID_ENGINES if e in low]
    if len(engines_hit) > 1 and "cascade" not in low and "all" not in low:
        return {"name": "contradiction", "description": desc, "ambiguity_detected": True,
                "detail": f"Query mentions multiple engines ({', '.join(engines_hit)}) without asking for a cascade.",
                "options": engines_hit + ["Run as a cross-engine cascade"]}
    m = re.search(r'effect of (\w+) on (\w+)', low)
    if m and m.group(1) == m.group(2):
        return {"name": "contradiction", "description": desc, "ambiguity_detected": True,
                "detail": f"Treatment and target are both '{m.group(1)}' — a variable can't cause itself.",
                "options": []}
    return {"name": "contradiction", "description": desc, "ambiguity_detected": False}


# ── Agent 6: Generic sentence-level ambiguity — domain-agnostic lexical check
def agent_generic_sentence(message: str) -> dict:
    desc = "Domain-agnostic detector for very short, vague, keyword-only queries (ECLAIR's generic agent)."
    stripped = message.strip()
    words = stripped.split()
    if 0 < len(words) <= 2 and not _mentioned_companies(stripped) and not any(ch.isdigit() for ch in stripped):
        return {"name": "generic_sentence", "description": desc, "ambiguity_detected": True,
                "detail": f"Query '{stripped}' is a bare keyword with no clear intent (metric? company? engine?).",
                "options": []}
    return {"name": "generic_sentence", "description": desc, "ambiguity_detected": False}


def run_ambiguity_agents(message: str, hist_text: str) -> List[dict]:
    """Runs every registered ambiguity agent and returns all outputs (fired or not)."""
    return [
        agent_entity_company(message, hist_text),
        agent_column_alias(message),
        agent_unknown_metric(message),
        agent_data_gap(message),
        agent_contradiction(message),
        agent_generic_sentence(message),
    ]


def _build_ambiguity_prompt(message: str, agent_outputs: List[dict]) -> str:
    lines = [f'User query: "{message}"', "", "Downstream agent findings:"]
    for a in agent_outputs:
        lines.append(f"- Agent: {a['name']}")
        lines.append(f"  Description: {a['description']}")
        lines.append(f"  Ambiguity Detected: {a['ambiguity_detected']}")
        if a.get("ambiguity_detected"):
            lines.append(f"  Detail: {a.get('detail', '')}")
            if a.get("options"):
                lines.append(f"  Candidate options: {a['options']}")
    return "\n".join(lines)


ECLAIR_SYSTEM_PROMPT = """You are ECLAIR, the ambiguity-resolution module in front of a RevOps causal
analysis assistant. You receive a user query plus the outputs of several downstream ambiguity-detection
agents (entity linking, metric/column resolution, data-availability checks, contradiction checks, and a
generic lexical check). In a SINGLE pass, decide:

1. Whether the query needs a clarification question before the main assistant can safely act on it.
   Ask for clarification ONLY when genuinely needed: missing/insufficient data, a truly ambiguous entity
   or metric reference, contradictory instructions, or a reference to data that doesn't exist or is
   incorrect. Do NOT ask for clarification just because the query is short but has one obvious reading —
   maximize precision, minimize unnecessary clarification (an unnecessary clarification question hurts the
   user experience more than a wrong assumption on a genuinely clear query).
2. If clarification IS needed, write ONE concise clarification question that references the specific
   ambiguity found (e.g. "Do you mean SM_Spend, RD_Spend, or GA_Spend?" rather than "What do you mean?"),
   and propose 2-5 short selectable options the user could click, drawn from (or close to) the agents'
   candidate options.

Respond with STRICT JSON only, no markdown fences and no prose outside the JSON, matching exactly:
{"ambiguous": true|false, "reason": "<short agent-grounded reason, or empty string>",
 "clarification_question": "<question, or empty string>", "options": ["opt1", "opt2", ...]}
"""


def run_eclair_ambiguity_check(message: str, hist_text: str) -> dict:
    """Runs all ambiguity agents; if any fire, makes ONE unified LLM call to decide + phrase clarification."""
    agent_outputs = run_ambiguity_agents(message, hist_text)
    if not any(a.get("ambiguity_detected") for a in agent_outputs):
        return {"ambiguous": False}

    first = next(a for a in agent_outputs if a.get("ambiguity_detected"))
    fallback = {"ambiguous": True, "reason": first.get("detail", ""),
                "clarification_question": f"Could you clarify — {first.get('detail', 'this query is ambiguous')}?",
                "options": first.get("options") or []}

    if _groq_client is None:
        return fallback  # no LLM available; surface the first agent finding directly

    prompt = _build_ambiguity_prompt(message, agent_outputs)
    try:
        resp = _groq_client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "system", "content": ECLAIR_SYSTEM_PROMPT},
                      {"role": "user", "content": prompt}],
            temperature=0.0, max_tokens=400)
        raw = (resp.choices[0].message.content or "").strip()
        raw = re.sub(r'^```(json)?|```$', '', raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)
        data.setdefault("options", [])
        data.setdefault("reason", first.get("detail", ""))
        if data.get("ambiguous") and not data.get("clarification_question"):
            data["clarification_question"] = fallback["clarification_question"]
        return data
    except Exception as e:
        fallback["reason"] += f" (LLM disambiguation call failed, used raw agent output: {e})"
        return fallback


# ═══════════════════════════════════════════════════════════════════════════
# PART 7 — GROQ TOOL-CALLING AGENT
# ═══════════════════════════════════════════════════════════════════════════

TOOLS = [
    {"type": "function", "function": {
        "name": "run_engine",
        "description": ("Run a RevOps prediction engine. Engines: commercial (new revenue), "
            "persistence (NRR/retention), operating (EBITDA/FCF), macro (valuation/IRR). "
            "Use ONLY friendly input names. Never use internal variable names. "
            "All numeric inputs must be plain numbers, not quoted strings."),
        "parameters": {"type": "object", "properties": {
            "engine": {"type": "string", "enum": ["commercial", "persistence", "operating", "macro"]},
            "inputs": {"type": "object", "description": "Friendly input key-value pairs.",
                       "additionalProperties": {"type": ["number", "string"]}},
            "force_engine": {"type": "boolean", "default": False},
        }, "required": ["engine", "inputs"]}}},
    {"type": "function", "function": {
        "name": "run_causal_pipeline",
        "description": ("Run a Pearl Hierarchy causal analysis. level_1=Static SCM (ATE+refutation). "
            "level_2=DoubleML CATE (interventional effects). "
            "level_3=PCMCI+SVAR temporal counterfactual forecast — use this whenever the user asks for "
            "a QUARTERLY PROJECTION / forecast over a time horizon (e.g. 'next two years', 'next 8 "
            "quarters'). forecast_horizon is in QUARTERS: 2 years=8, 3 years=12, 1 year=4. This "
            "automatically renders a baseline-vs-projection line chart in the UI — you don't need to "
            "describe every quarter's number in your reply, just summarize the trend."),
        "parameters": {"type": "object", "properties": {
            "level": {"type": "string", "enum": ["level_1", "level_2", "level_3"]},
            "company": {"type": "string", "enum": TOOL_COMPANY_ENUM, "default": "DDOG"},
            "treatment": {"type": "string", "default": "SM_Spend"},
            "target": {"type": "string", "default": "Revenue"},
            "intervention_pct": {"type": "number", "default": 20},
            "forecast_horizon": {"type": "integer", "default": 8, "description": "Number of QUARTERS to project forward."},
        }, "required": ["level"]}}},
    {"type": "function", "function": {
        "name": "run_cross_engine_cascade",
        "description": "Run causal cascade across all four engines simultaneously, propagating outputs downstream.",
        "parameters": {"type": "object", "properties": {
            "entry_engine": {"type": "string", "enum": ["commercial", "persistence", "operating", "macro"]},
            "inputs": {"type": "object", "additionalProperties": {"type": ["number", "string"]}},
        }, "required": ["entry_engine", "inputs"]}}},
    {"type": "function", "function": {
        "name": "get_guidelines",
        "description": ("Retrieve relevant guideline rules or benchmark context for a topic. Always call this "
            "before run_engine when the user references specific benchmarks or norms. Falls back to web "
            "search if no local PDF covers the topic."),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "k": {"type": "integer", "default": 6},
        }, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "sql_query",
        "description": "Query data with SQL. real_all and ddog are SEC reference data (quarterly). After an ingest from AnsimusAi.data, meridian_monthly (monthly, one row per entity and month) and meridian_supplier_spend are also available.",
        "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {
        "name": "pdf_search",
        "description": "Semantic search over uploaded PDF documents.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "k": {"type": "integer", "default": 4}}, "required": ["query"]}}},
]


def _next_quarter_labels(last_period: str, n: int) -> List[str]:
    """'2024-Q4' -> ['2025-Q1', '2025-Q2', ...]; handles the 'FYxx-Qn' format too."""
    m = re.match(r"^(FY)?(\d+)-Q(\d)$", last_period or "")
    if not m:
        return [f"t+{i}" for i in range(1, n + 1)]
    prefix, year, q = m.group(1) or "", int(m.group(2)), int(m.group(3))
    labels = []
    for _ in range(n):
        q += 1
        if q > 4:
            q, year = 1, year + 1
        labels.append(f"{prefix}{year}-Q{q}")
    return labels


def _run_causal_pipeline_tool(args: dict, chart_sink: Optional[dict] = None) -> str:
    level = args.get("level", "level_1")
    company = args.get("company", "DDOG")
    treatment, target = args.get("treatment", "SM_Spend"), args.get("target", "Revenue")
    iv_pct = float(args.get("intervention_pct", 20)) / 100
    horizon = int(args.get("forecast_horizon", 8))
    df_co = df_real[df_real.Company == company].copy() if company != "ALL" else df_real[df_real.Company.isin(SEC_TICKERS)].copy()
    df_num = df_co.select_dtypes(include="number")
    df_num = df_num.fillna(df_num.median())

    if level == "level_1":
        pipe = StaticSCMPipeline(df_num, treatment, target, company)
        pipe.discover_dag().estimate_ate().refute()
        ev = pipe.get_evaluation_dict()
        return (f"L1 Static SCM ({company}): ATE({treatment}→{target})={ev.get('ate')} | "
                f"Edges={ev.get('n_edges_discovered')} | Placebo p={ev.get('refute_p_value')} "
                f"({'stable' if (ev.get('refute_p_value') or 0) > 0.05 else 'unstable'})")

    if level == "level_2":
        feats = [c for c in df_num.columns if c not in [treatment, target]][:8]
        pipe = DoubleMLPipeline(df_num, treatment, target, feats)
        pipe.fit_linear_dml().fit_causal_forest()
        iv = pipe.simulate_intervention(df_num[treatment].mean() * iv_pct)
        ev = pipe.get_evaluation_dict()
        return (f"L2 DoubleML ({company}): LinearDML ATE={ev.get('ate_linear_dml')} | "
                f"Forest ATE={ev.get('ate_causal_forest')} | "
                f"+{iv_pct:.0%} {treatment} effect={iv.get('linear_dml_effect')}")

    if level == "level_3":
        feats = [c for c in df_num.columns if c not in ["Customers", "Headcount"]][:8]
        pipe = TemporalCausalPipeline(df_num, feature_cols=feats, max_lag=3)
        pipe.discover_temporal_links().fit_svar()
        baseline = pipe.forecast_baseline(horizon)
        iv_val = df_num[treatment].iloc[-1] * (1 + iv_pct) if treatment in df_num.columns else None
        iv_fcast = pipe.forecast_intervention(horizon, {treatment: iv_val}, treatment) if iv_val else pd.DataFrame()
        msg = (f"L3 PCMCI+SVAR ({company}): {sum(len(v) for v in pipe.pcmci_links.values())} temporal links | "
               f"VAR({pipe.var_model.k_ar if pipe.var_model else 'n/a'}) | {horizon}Q forecast")
        if not baseline.empty and target in baseline.columns:
            msg += f" | Baseline {target} t+{horizon}: ${baseline[target].iloc[-1]/1e6:.1f}M"
        if not iv_fcast.empty and not baseline.empty and target in iv_fcast.columns:
            delta = iv_fcast[target].sum() - baseline[target].sum()
            msg += f" | +{iv_pct:.0%} {treatment} cumulative uplift: ${delta/1e6:.1f}M"

        if chart_sink is not None and not baseline.empty and target in baseline.columns:
            last_period = df_co["Period"].iloc[-1] if "Period" in df_co.columns and len(df_co) else None
            future_labels = _next_quarter_labels(last_period, horizon)
            points = []
            for i, label in enumerate(future_labels):
                pt = {"period": label, "baseline": float(baseline[target].iloc[i])}
                if not iv_fcast.empty and target in iv_fcast.columns:
                    pt["projected"] = float(iv_fcast[target].iloc[i])
                points.append(pt)
            chart_sink["quarterly_projection"] = {
                "company": company, "target": target, "treatment": treatment,
                "intervention_pct": args.get("intervention_pct", 20), "horizon": horizon,
                "has_intervention": not iv_fcast.empty and target in (iv_fcast.columns if not iv_fcast.empty else []),
                "points": points,
            }
        return msg

    return f"Unknown level: {level}"


def dispatch_tool(name: str, args: dict, workspace_id: Optional[str] = None, chart_sink: Optional[dict] = None) -> str:
    if name == "run_engine":
        r = run_engine(args.get("engine", "commercial"), args.get("inputs", {}), False)   # the model can never force past a guardrail
        return json.dumps(r, default=str)[:2500]
    if name == "run_causal_pipeline":
        return _run_causal_pipeline_tool(args, chart_sink=chart_sink)
    if name == "run_cross_engine_cascade":
        cascade = state_graph.run_cascade(args.get("entry_engine", "commercial"), args.get("inputs", {}))
        return state_graph.explain_cascade(cascade)
    if name == "apply_decision":
        # This is the ONLY tool that actually writes to the decision stack —
        # run_engine / run_causal_pipeline / run_cross_engine_cascade are all
        # read-only "what-if" exploration and never touch workspace state.
        if not workspace_id:
            return json.dumps({"error": "No active workspace — can't apply a decision outside a workspace session."})
        dtype = args.get("decision_type", "")
        payload = args.get("payload", {}) or {}
        if dtype not in DECISION_LIBRARY:
            return json.dumps({"error": f"Unknown decision_type '{dtype}'. Valid: {list(DECISION_LIBRARY.keys())}"})
        tmpl = DECISION_LIBRARY[dtype]
        accepted = set(inspect.signature(tmpl["apply"]).parameters.keys()) - {"b"}
        bad_keys = sorted(k for k in payload if k not in accepted)
        if bad_keys:
            return json.dumps({
                "error": (f"payload field(s) {bad_keys} are not valid for decision_type '{dtype}'. "
                          f"'{dtype}' only accepts: {sorted(accepted)}. Call apply_decision again with "
                          f"a corrected payload — nothing was applied."),
            })
        result = push_decision(workspace_id, dtype, payload)
        if "error" in result:
            return json.dumps(result)
        return json.dumps({
            "status": "applied",
            "label": tmpl["label"](payload),
            "revision": result["revision"],
            "metrics": result["metrics"],
        }, default=str)[:2500]
    if name == "get_guidelines":
        query, k = args.get("query", ""), int(args.get("k", 6))
        result = get_guideline_context_with_web_fallback(query, k=k)
        if result["source"] == "none":
            return json.dumps({"status": "no_guidelines",
                                "message": "No local guidelines or web results found. Proceed with engine defaults."})
        instruction = ("These are BINDING constraints from ingested documents." if result["source"] == "guideline"
                       else "These are informative web results — NOT binding. Mention source if asked.")
        return json.dumps({"status": f"ok_{result['source']}", "rule_context": result["text"], "instruction": instruction})
    if name == "sql_query":
        return run_sql_query(args.get("sql", ""))
    if name == "pdf_search":
        return search_pdf(args.get("query", ""), args.get("k", 4))
    if name == "run_meridian_scenario":
        return MERIDIAN.tool_scenario(args) if MERIDIAN else json.dumps({"error": "No business data ingested yet (POST /cxo/ingest)."})
    if name == "explain_drivers":
        return MERIDIAN.tool_drivers(args) if MERIDIAN else json.dumps({"error": "No business data ingested yet (POST /cxo/ingest)."})
    return json.dumps({"error": f"Unknown tool: {name}"})


SYSTEM_PROMPT = """You are an expert financial analyst and decision advisor for a manufacturing business.
You have monthly company data ingested from AnsimusAi.data (tables meridian_monthly and meridian_supplier_spend),
SEC quarterly reference data from DDOG, SNOW, HUBS, ESTC (2022–2024) for benchmarking only,
four prediction engines (several calibrated on B2B SaaS, so treat them as direction-and-size tools),
and three levels of Pearl's Causal Hierarchy.

CAUSAL REASONING PROTOCOL:
- Level 1 (Associational): static SCM + DoWhy — use for 'what drives Revenue?'
- Level 2 (Interventional): DoubleML/CausalForest — use for 'if we set X, what changes?'
- Level 3 (Counterfactual): PCMCI+SVAR — use for 'what would have happened if...' multi-year projections

TOOL RULES:
1. NEVER output internal variable names (SM_Spend, NPS, etc.) — use business language.
2. ALWAYS call get_guidelines before run_engine when benchmarks or norms are mentioned.
3. For multi-engine ripple questions, use run_cross_engine_cascade.
4. For causal why-questions, use run_causal_pipeline at the appropriate level.
5. ALWAYS explain the causal mechanism — not just the output number.
6. All inputs to run_engine must be plain numbers, never quoted strings.
7. For factual questions about real company data, query sql_query first.
8. Always verify column names before querying SQL. List available tables/columns to understand if necessary.
9. run_engine / run_causal_pipeline / run_cross_engine_cascade are SANDBOXED — they never change what's
   on the dashboard. If the user wants to actually make a decision (increase/hire/reduce/enter/apply/set
   a change to the plan), you MUST call apply_decision or the change will not happen, even if you
   describe the numbers in your reply. Only skip apply_decision when the user is purely asking a
   question about a hypothetical, not asking you to commit to it.
10. NEVER hand-calculate a forecast, growth curve, or quarter-by-quarter projection yourself (e.g. by
    compounding a YoY growth rate). Numbers you compute in your head are not grounded in the actual
    model and will be wrong. For ANY projection/forecast request, you MUST call run_causal_pipeline
    with level="level_3" and read the real numbers back from the tool result.
11. When run_causal_pipeline(level_3) has been called, DO NOT reproduce a quarter-by-quarter markdown
    table in your reply — a line chart rendering those exact points is shown automatically in the UI.
    Just state the headline trend and the final-quarter figure in 1-2 sentences.

12. For ANY forward-looking question about the ingested business (what happens if we switch supplier, change
    price, cut cost, or simply "forecast the next months"), call run_meridian_scenario. An empty moves list gives the
    no-change forecast. Always quote its confidence level and say what limits it.
13. For "why did margin move" or "is this belief right" questions about the ingested business, call explain_drivers.
    State plainly when it says a belief cannot be tested with the data.
14. NEVER override a guardrail yourself. If a tool rejects an input, report the reason and suggest a realistic input.

RESPONSE FORMAT: concise → causal explanation → recommendation.
"""

_groq_client = groq.Groq(api_key=GROQ_API_KEY) if (GROQ_LIB_OK and GROQ_API_KEY) else None
if _groq_client is None:
    print("⚠️  GROQ_API_KEY is not set (or the groq package is missing): /chat and /cxo/ask are disabled. "
          "Engines, scenarios, drivers and workspaces still work.")
MAX_HISTORY, MAX_ROUNDS = 12, 8

_PROJECTION_INTENT_RE = re.compile(
    r"\bproject(ion)?s?\b|\bforecast(s|ed|ing)?\b|\bnext\s+\d+\s+(quarter|year)s?\b|"
    r"\bnext\s+(one|two|three|four|five|six|seven|eight)\s+(quarter|year)s?\b|"
    r"\btemporal\b|\bcounterfactual\b|\bwhat\s+would\s+.*\s+look\s+like\b",
    re.IGNORECASE)

def _wants_quarterly_projection(text: str) -> bool:
    return bool(_PROJECTION_INTENT_RE.search(text or ""))

def _forced_tool_for(text: str) -> Optional[str]:
    """Projection questions must use a real model, not the LLM's arithmetic. About an ingested business that is the
    Meridian scenario tool (empty moves = no-change forecast); otherwise the SEC quarterly model."""
    if not _wants_quarterly_projection(text):
        return None
    return "run_meridian_scenario" if _mentioned_companies(text) and any(c not in SEC_TICKERS for c in _mentioned_companies(text)) else "run_causal_pipeline"

MAGMA_DB = BASE_DIR / "magma_memory.db"

_KNOWN_COMPANIES = ["DDOG", "SNOW", "HUBS", "ESTC"]

def _set_df_real(new_df) -> None:
    global df_real
    df_real = new_df

def _refresh_company_vocab(names: List[str], aliases: Dict[str, str]) -> None:
    """Called after an ingest: every place that lists companies (ambiguity checks, tool enum, memory entities) is updated in place."""
    for lst in (VALID_COMPANIES, _KNOWN_COMPANIES):
        for n in names:
            if n not in lst:
                lst.append(n)
    TOOL_COMPANY_ENUM[:] = VALID_COMPANIES + ["ALL"]
    COMPANY_ALIASES.update(aliases)

def _extract_known_entities(text: str) -> List[str]:
    """Fast, LLM-free entity extraction against this app's small, known
    vocabulary (companies, decision types, engines) — the paper needs an LLM
    for open-domain NER; we don't, because our entity universe is fixed."""
    text_l = (text or "").lower()
    found = [c for c in _KNOWN_COMPANIES if c.lower() in text_l]
    found += [canon for alias, canon in COMPANY_ALIASES.items() if alias in text_l and canon not in found]
    found += [d for d in DECISION_LIBRARY if d.replace("_", " ") in text_l or d in text_l]
    found += [e for e in ENGINE_ORDER if e in text_l]
    return list(dict.fromkeys(found))  # de-dupe, keep order

def _get_ws_memory(workspace_id: str) -> WorkspaceMemory:
    return get_workspace_memory(workspace_id, MAGMA_DB)

def _consolidate_llm_infer(content: str, context_nodes: List[dict]) -> List[dict]:
    """Slow Path (Sec 3.4, Algorithm 3): ask the LLM to infer causal/entity
    links between a free-text chat node and its 2-hop neighborhood. Runs off
    the critical path via FastAPI BackgroundTasks. Uses a strict JSON schema
    and temperature 0 to keep spurious links down, per the paper's own
    mitigation approach (Sec 6, Limitations)."""
    if _groq_client is None or not context_nodes:
        return []
    numbered = "\n".join(f"[{n['ref']}] ({n['t']}) {n['content'][:200]}" for n in context_nodes)
    prompt = (
        "You are a memory-graph consolidator. Given a NEW note and a list of EXISTING notes "
        "(each tagged with a reference id in brackets), identify which existing notes the new "
        "note is CAUSALLY caused-by (the existing note is a cause, the new note is an effect), "
        "and which shared ENTITY (company ticker, decision type, or engine name) links them. "
        "Be conservative: only report a link you are confident about. "
        "Return ONLY a JSON array (no markdown), each item: "
        '{"target": "<ref id>", "relation": "causal"|"entity", "entity": "<name>" (only for entity)}.\n\n'
        f"NEW: {content[:300]}\n\nEXISTING:\n{numbered}"
    )
    try:
        resp = _groq_client.chat.completions.create(
            model=GROQ_MODEL, messages=[{"role": "user", "content": prompt}],
            temperature=0.0, max_tokens=400)
        raw = resp.choices[0].message.content or "[]"
        raw = raw.strip().strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []

_AGENT_GRAPH = None

def _get_agent_graph():
    """Lazily builds the compiled LangGraph agent — deferred so every
    dependency it closes over (dispatch_tool, DECISION_LIBRARY, TOOLS, the
    Groq client, etc.) is guaranteed to already be defined at build time,
    regardless of where in this file that happens to be."""
    global _AGENT_GRAPH
    if _AGENT_GRAPH is None:
        deps = AgentDeps(
            groq_client=_groq_client, model=GROQ_MODEL, tools=TOOLS, dispatch_tool=dispatch_tool,
            system_prompt=SYSTEM_PROMPT, ambiguity_check=run_eclair_ambiguity_check,
            get_history=_create_sql_history if LANGCHAIN_OK else None,
            csv_metadata=generate_csv_metadata, rule_context=get_rule_context,
            wants_projection=_wants_quarterly_projection, forced_tool=_forced_tool_for, pending_clarifications=_PENDING_CLARIFICATIONS,
            get_memory=_get_ws_memory, consolidate_llm_infer=_consolidate_llm_infer,
            entity_vocab_extractor=_extract_known_entities,
            max_history=MAX_HISTORY, max_rounds=MAX_ROUNDS,
        )
        _AGENT_GRAPH = build_agent_graph(deps)
    return _AGENT_GRAPH

def chat(message: str, session_id: str = "default", background_tasks: Optional[Any] = None) -> dict:
    """Returns a dict: {reply, clarification_needed, options, reason, committed, revision, chart}.
    reason/options are only populated when clarification_needed is True.
    committed is True iff apply_decision actually ran during this turn — the frontend
    should refetch the workspace when that happens, since the dashboard state changed.
    background_tasks, when provided (from FastAPI), is where MAGMA's async Slow-Path
    memory consolidation gets scheduled so it never adds latency to the response.

    NOTE: session_id doubles as the workspace_id (the frontend passes the active
    workspace's id as the chat session id) so tool calls can write to the right
    workspace's decision stack and the right workspace's memory graph.

    Orchestration lives in agent_graph.py as a compiled LangGraph StateGraph —
    see that module's docstring for why."""
    if _groq_client is None:
        return {"reply": "⚠️  Set GROQ_API_KEY in .env to enable agent chat.",
                "clarification_needed": False, "options": [], "reason": "",
                "committed": False, "revision": None, "chart": None, "trace": []}

    graph = _get_agent_graph()
    result = graph.invoke({
        "workspace_id": session_id, "session_id": session_id, "user_message": message,
        "background_tasks": background_tasks,
    })
    return {
        "reply": result.get("final_reply", ""),
        "clarification_needed": result.get("clarification_needed", False),
        "options": result.get("options", []),
        "reason": result.get("reason", ""),
        "committed": result.get("committed", False),
        "revision": result.get("revision"),
        "chart": result.get("chart"),
        "trace": result.get("tool_trace", []),
    }


# ═══════════════════════════════════════════════════════════════════════════
# PART 8 — FULL BENCHMARK  (runs L1+L2+L3+cascade on demand, saves plots+json)
# ═══════════════════════════════════════════════════════════════════════════

def run_full_benchmark(company: str = "DDOG", treatment: str = "SM_Spend", target: str = "Revenue") -> dict:
    df_co = df_real[df_real.Company == company].copy()

    l1 = StaticSCMPipeline(df_co[NUMERIC_COLS_L1], treatment, target, company)
    l1.discover_dag().estimate_ate().refute()
    l1_eval = l1.get_evaluation_dict()
    l1.save_dag_plot(CAUSAL_DIR / f"l1_dag_{company}.png")

    df_dml = df_real[df_real.Company.isin(SEC_TICKERS)][DML_FEATURES + [treatment, target]].dropna(subset=[treatment, target])
    l2 = DoubleMLPipeline(df_dml, treatment, target, DML_FEATURES)
    l2.fit_linear_dml().fit_causal_forest()
    l2_eval = l2.get_evaluation_dict()

    l3 = TemporalCausalPipeline(df_co[L3_FEATURES], feature_cols=L3_FEATURES, max_lag=3)
    l3.discover_temporal_links().fit_svar()
    l3_eval = l3.get_evaluation_dict(horizon=8, treatment_col=treatment,
                                      intervention_val=df_co[treatment].iloc[-1] * 1.20)

    result = {"company": company, "treatment": treatment, "target": target,
              "L1_StaticSCM": l1_eval, "L2_DoubleML": l2_eval, "L3_TemporalPCMCI": l3_eval,
              "timestamp": datetime.now().isoformat()}
    with open(CAUSAL_DIR / "benchmark.json", "w") as f:
        json.dump(result, f, indent=2, default=str)
    return result


# ═══════════════════════════════════════════════════════════════════════════
# PART 8B — DECISION WORKSPACES  (event-sourced decision stack, per spec)
# ═══════════════════════════════════════════════════════════════════════════
#
# A Workspace holds an ordered stack of decision-step IDs. Step *contents*
# live separately in step_cache (so editing a step never duplicates state).
# Every push/edit/pop fully replays the stack through the existing engines
# and CrossEngineStateGraph cascade, and writes a new immutable revision.
# Nothing here recalculates business logic itself — it only orchestrates
# calls into run_engine(), same as the rest of the app.

WORKSPACE_DB = BASE_DIR / "workspaces.db"

def _wdb() -> sqlite3.Connection:
    conn = sqlite3.connect(WORKSPACE_DB, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def _init_workspace_db():
    with _wdb() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS workspaces(
            id TEXT PRIMARY KEY, name TEXT, created_at TEXT,
            archived INTEGER DEFAULT 0, parent_id TEXT
        );
        CREATE TABLE IF NOT EXISTS step_cache(
            step_id TEXT PRIMARY KEY, type TEXT, payload TEXT, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS workspace_states(
            workspace_id TEXT, revision INTEGER, step_ids TEXT, metrics TEXT,
            changelog TEXT, hash TEXT, created_at TEXT,
            PRIMARY KEY(workspace_id, revision)
        );
        CREATE TABLE IF NOT EXISTS feedback_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, decision_type TEXT,
            features TEXT, action TEXT, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS preference_bandit(
            user_id TEXT, decision_type TEXT, alpha REAL DEFAULT 1.0, beta REAL DEFAULT 1.0,
            PRIMARY KEY(user_id, decision_type)
        );
        CREATE TABLE IF NOT EXISTS preference_weights(
            user_id TEXT PRIMARY KEY, weights TEXT, bias REAL DEFAULT 0.0, n_updates INTEGER DEFAULT 0
        );
        """)
_init_workspace_db()

def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# ── Decision Library — maps a human decision onto one engine's inputs ───────
# apply(base_inputs, **payload) -> new_inputs   (pure function, base unchanged)
DECISION_LIBRARY: Dict[str, dict] = {
    "increase_marketing_budget": {
        "engine": "commercial",
        "apply": lambda b, percent=15: {**b, "marketing_budget": b.get("marketing_budget", 250_000) * (1 + percent / 100)},
        "label": lambda p: f"Increase marketing budget by {p.get('percent', 15)}%",
    },
    "hire_sdrs": {
        "engine": "commercial",
        "apply": lambda b, count=10: {**b, "sales_reps_ramped": b.get("sales_reps_ramped", 10) + count},
        "label": lambda p: f"Hire {p.get('count', 10)} additional reps/SDRs",
    },
    "improve_win_rate": {
        "engine": "commercial",
        "apply": lambda b, delta=0.03: {**b, "win_rate": min(0.59, b.get("win_rate", 0.22) + delta)},
        "label": lambda p: f"Improve win rate by {p.get('delta', 0.03)*100:.0f}pp",
    },
    "reduce_discounting": {
        "engine": "commercial",
        "apply": lambda b, delta=0.05: {**b, "discount_rate": max(0.0, b.get("discount_rate", 0.10) - delta)},
        "label": lambda p: f"Reduce discounting by {p.get('delta', 0.05)*100:.0f}pp",
    },
    "reduce_churn": {
        "engine": "persistence",
        "apply": lambda b, nps_delta=10: {**b, "customer_score": b.get("customer_score", 35) + nps_delta},
        "label": lambda p: f"Improve customer health (NPS) by {p.get('nps_delta', 10)} pts",
    },
    "increase_pricing": {
        "engine": "persistence",
        "apply": lambda b, percent=5: {**b, "price_change": b.get("price_change", 0.03) + percent / 100},
        "label": lambda p: f"Increase pricing by {p.get('percent', 5)}%",
    },
    "reduce_headcount": {
        "engine": "operating",
        "apply": lambda b, count=5: {**b, "headcount": max(1, b.get("headcount", 200) - count)},
        "label": lambda p: f"Reduce headcount by {p.get('count', 5)}",
    },
    "enter_new_market": {
        "engine": "macro",
        "apply": lambda b, market_size_bn_delta=2: {**b, "market_size_bn": b.get("market_size_bn", 10) + market_size_bn_delta},
        "label": lambda p: f"Enter new market (+${p.get('market_size_bn_delta', 2)}B TAM)",
    },
}

ENGINE_ORDER = ["commercial", "persistence", "operating", "macro"]
DECISION_LIBRARY.update(meridian_engine.build_decisions())

# Registered here (rather than inline in TOOLS above) because its enum needs
# DECISION_LIBRARY, which isn't defined yet at that point in the file.
TOOLS.append({"type": "function", "function": {
    "name": "apply_decision",
    "description": (
        "Commit a decision to the CURRENT workspace's decision stack. This is the ONLY tool that "
        "permanently updates the simulation state shown on the dashboard — run_engine, "
        "run_causal_pipeline, and run_cross_engine_cascade are read-only exploration and are "
        "immediately discarded once you reply. Use apply_decision whenever the user is asking you "
        "to actually MAKE, APPLY, SET, or RUN a change (e.g. 'increase marketing budget by 20%', "
        "'hire 8 SDRs', 'reduce headcount by 5') rather than just asking a hypothetical or "
        "explanatory question ('what would happen if...', 'why did X change'). If in doubt about "
        "which decision_type or payload fields to use, call it with your best structured guess "
        "based on the decision types available — do not ask the user to phrase it differently."
    ),
    "parameters": {"type": "object", "properties": {
        "decision_type": {"type": "string", "enum": list(DECISION_LIBRARY.keys())},
        "payload": {
            "type": "object",
            "description": "Parameters for the decision (e.g. {'percent': 20} or {'count': 8}). Numbers only, never quoted strings.",
            "additionalProperties": {"type": ["number", "string"]},
        },
    }, "required": ["decision_type", "payload"]}}})

TOOLS.append({"type": "function", "function": {
    "name": "run_meridian_scenario",
    "description": ("Forward scenario for the ingested business: a no-change forecast plus the effect of moves, month by month, "
                    "with a range and a confidence level. moves is a list of {type, payload}; an empty list gives the no-change forecast. "
                    "Moves: " + ", ".join(meridian_engine.MOVE_CATALOG) + ". Read the numbers from the result; never compute them yourself."),
    "parameters": {"type": "object", "properties": {
        "company": {"type": "string", "description": "Entity name, e.g. the consolidated business. Optional when only one is ingested."},
        "horizon_months": {"type": "integer", "default": 3},
        "moves": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": list(meridian_engine.MOVE_CATALOG)},
            "payload": {"type": "object"}}, "required": ["type"]}}}}}})
TOOLS.append({"type": "function", "function": {
    "name": "explain_drivers",
    "description": ("Exact split of a margin change over recent months by cost category, and a check of a stated belief against the data. "
                    "Beliefs: " + ", ".join(meridian_engine.BELIEFS) + ". Says so when the data cannot test a belief."),
    "parameters": {"type": "object", "properties": {
        "company": {"type": "string"}, "metric": {"type": "string", "enum": ["GrossMargin_pct", "OpMargin_pct"], "default": "GrossMargin_pct"},
        "months_back": {"type": "integer", "default": 5}, "belief": {"type": "string", "enum": list(meridian_engine.BELIEFS)}}}}})


def _replay_core(steps: List[Tuple[str, str, dict]], force: bool = False) -> dict:
    """Pure replay of (step_id, decision_type, payload) tuples through the engines and cascade edges.
    A "baseline" step seeds engine inputs from a company's real numbers (otherwise every replay starts from
    SaaS defaults). Decisions may also carry side effects on a second engine. The state hash covers the
    CONTENT of the steps, so the same inputs always give the same hash."""
    engine_inputs = {e: {} for e in ENGINE_ORDER}
    changelog = []
    for step_id, dtype, payload in steps:
        if dtype == "baseline":
            for eng, vals in (payload.get("engine_inputs") or {}).items():
                if eng in engine_inputs:
                    engine_inputs[eng] = {**engine_inputs[eng], **vals}
            changelog.append(f"{step_id}: baseline set from {payload.get('meta', {}).get('basis', 'company data')}")
            continue
        tmpl = DECISION_LIBRARY.get(dtype)
        if not tmpl:
            changelog.append(f"{step_id}: unknown decision type '{dtype}', skipped")
            continue
        eng = tmpl["engine"]
        accepted = set(inspect.signature(tmpl["apply"]).parameters.keys()) - {"b"}
        clean_payload = {k: v for k, v in payload.items() if k in accepted}
        extra_ok = set()
        for se in tmpl.get("side_effects", []):
            extra_ok |= set(inspect.signature(se["apply"]).parameters.keys()) - {"b"}
        dropped = sorted(k for k in payload if k not in accepted and k not in extra_ok)
        try:
            engine_inputs[eng] = tmpl["apply"](engine_inputs[eng], **clean_payload)
            for se in tmpl.get("side_effects", []):
                se_ok = set(inspect.signature(se["apply"]).parameters.keys()) - {"b"}
                engine_inputs[se["engine"]] = se["apply"](engine_inputs[se["engine"]], **{k: v for k, v in payload.items() if k in se_ok})
        except Exception as e:
            changelog.append(f"{step_id}: failed to apply '{dtype}' ({e}); step skipped")
            continue
        note = tmpl["label"](clean_payload)
        if dropped:
            note += f"  [ignored invalid field(s): {', '.join(dropped)}]"
        changelog.append(f"{step_id}: {note}")

    outputs = {}
    for eng in ENGINE_ORDER:
        for s_e, s_k, d_e, d_k, xfm, _ in CrossEngineStateGraph.PROPAGATION_EDGES:
            if d_e == eng and s_e in outputs:
                val = outputs[s_e].get("outputs", {}).get(s_k)
                if val is not None:
                    try:
                        engine_inputs[eng][d_k] = xfm(float(val))
                    except Exception:
                        pass
        outputs[eng] = run_engine(eng, engine_inputs[eng], force)

    metrics = {eng: outputs[eng].get("outputs", {}) for eng in ENGINE_ORDER}
    canon = json.dumps([[t, pl] for _, t, pl in steps] + [meridian_engine.ENGINE_VERSION], sort_keys=True, default=str)
    state_hash = hashlib.sha256(canon.encode()).hexdigest()[:12]
    return {"metrics": metrics, "engine_results": outputs, "changelog": changelog, "hash": state_hash,
            "engine_inputs": {e: dict(v) for e, v in engine_inputs.items()}}


def replay_workspace(step_ids: List[str]) -> dict:
    """Rebuilds final state by replaying every decision in order. Nothing is memoized, so an edit anywhere
    in the stack is automatically consistent."""
    steps, missing = [], []
    with _wdb() as conn:
        for step_id in step_ids:
            row = conn.execute("SELECT type, payload FROM step_cache WHERE step_id=?", (step_id,)).fetchone()
            if not row:
                missing.append(f"{step_id}: <missing from step_cache>")
                continue
            steps.append((step_id, row["type"], json.loads(row["payload"])))
    result = _replay_core(steps)
    result["changelog"] = missing + result["changelog"]
    return result


def _step_type(step_id: str) -> Optional[str]:
    with _wdb() as conn:
        row = conn.execute("SELECT type FROM step_cache WHERE step_id=?", (step_id,)).fetchone()
    return row["type"] if row else None


def get_latest_state(workspace_id: str) -> Optional[sqlite3.Row]:
    with _wdb() as conn:
        return conn.execute(
            "SELECT * FROM workspace_states WHERE workspace_id=? ORDER BY revision DESC LIMIT 1",
            (workspace_id,)).fetchone()

def save_state(workspace_id: str, step_ids: List[str], result: dict) -> int:
    with _wdb() as conn:
        row = conn.execute("SELECT MAX(revision) as r FROM workspace_states WHERE workspace_id=?", (workspace_id,)).fetchone()
        rev = (row["r"] or 0) + 1
        conn.execute(
            "INSERT INTO workspace_states(workspace_id,revision,step_ids,metrics,changelog,hash,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace_id, rev, json.dumps(step_ids), json.dumps(result["metrics"]),
             json.dumps(result["changelog"]), result["hash"], datetime.now().isoformat()))
        return rev

def create_workspace(name: str, based_on: Optional[str] = None) -> dict:
    wid, now = _new_id("ws"), datetime.now().isoformat()
    step_ids = []
    if based_on:
        base_state = get_latest_state(based_on)
        if base_state:
            step_ids = json.loads(base_state["step_ids"])
    with _wdb() as conn:
        conn.execute("INSERT INTO workspaces(id,name,created_at,archived,parent_id) VALUES(?,?,?,0,?)",
                     (wid, name, now, based_on))
    save_state(wid, step_ids, replay_workspace(step_ids))
    return get_workspace(wid)

def get_workspace(workspace_id: str) -> Optional[dict]:
    with _wdb() as conn:
        w = conn.execute("SELECT * FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        if not w:
            return None
        state = get_latest_state(workspace_id)
        step_ids = json.loads(state["step_ids"]) if state else []
        steps = []
        for sid in step_ids:
            row = conn.execute("SELECT * FROM step_cache WHERE step_id=?", (sid,)).fetchone()
            if row:
                steps.append({"step_id": sid, "type": row["type"], "payload": json.loads(row["payload"])})
        return {
            "id": w["id"], "name": w["name"], "created_at": w["created_at"],
            "archived": bool(w["archived"]), "parent_id": w["parent_id"],
            "revision": state["revision"] if state else 0,
            "decision_stack": steps,
            "metrics": json.loads(state["metrics"]) if state else {},
            "changelog": json.loads(state["changelog"]) if state else [],
            "hash": state["hash"] if state else None,
        }

def list_workspaces() -> List[dict]:
    with _wdb() as conn:
        rows = conn.execute("SELECT id FROM workspaces ORDER BY created_at").fetchall()
    return [get_workspace(r["id"]) for r in rows]

def push_decision(workspace_id: str, decision_type: str, payload: dict) -> dict:
    if decision_type not in DECISION_LIBRARY:
        return {"error": f"Unknown decision type '{decision_type}'. Valid: {list(DECISION_LIBRARY.keys())}"}
    state = get_latest_state(workspace_id)
    if state is None:
        return {"error": f"Workspace '{workspace_id}' not found"}
    step_ids = json.loads(state["step_ids"])
    step_id = _new_id("dec")
    with _wdb() as conn:
        conn.execute("INSERT INTO step_cache(step_id,type,payload,created_at) VALUES(?,?,?,?)",
                     (step_id, decision_type, json.dumps(payload), datetime.now().isoformat()))
    step_ids = step_ids + [step_id]
    result = replay_workspace(step_ids)
    failed = [c for c in result["changelog"] if c.startswith(f"{step_id}:") and ("failed to apply" in c or "skipped" in c)]
    if failed:  # do not record a decision that changed nothing and then report it as applied
        with _wdb() as conn:
            conn.execute("DELETE FROM step_cache WHERE step_id=?", (step_id,))
        return {"error": failed[0].split(": ", 1)[1]}
    rev = save_state(workspace_id, step_ids, result)
    _record_decision_in_memory(workspace_id, decision_type, payload, result, rev)
    return {"step_id": step_id, "revision": rev, **result}


def _record_decision_in_memory(workspace_id: str, decision_type: str, payload: dict, result: dict, revision: int):
    """Ground-truth causal edge into MAGMA memory: decision -> its actual
    observed effect, straight from the real simulation engine's own output.
    Runs for EVERY decision, regardless of entry point (chat's apply_decision
    tool, the /workspace/{wid}/decision REST endpoint, or the frontend's
    regex-parsed decision path in ChatPanel) — this is the one place all of
    them converge, so it's the right place for this. No LLM inference needed:
    this is strictly more reliable than an LLM-inferred causal link, for the
    one edge type where we actually have ground truth."""
    try:
        tmpl = DECISION_LIBRARY.get(decision_type)
        label = tmpl["label"](payload) if tmpl else decision_type
        memory = _get_ws_memory(workspace_id)
        entities = _extract_known_entities(label) + [decision_type]
        decision_node = memory.add_event("decision", label, attributes={"revision": revision, "type": decision_type},
                                          entities=entities)
        metrics = result.get("metrics") or {}
        flat = [f"{engine}.{k}={v}" for engine, outputs in metrics.items() for k, v in list(outputs.items())[:3]]
        # This outcome is what the ENGINES SIMULATED, not something that happened. It is labelled and edged as
        # "simulated" so the memory never mistakes a model's output for an observed result. Observed results are
        # written later by _record_observed_outcome, when the next data run is compared with the decision.
        outcome_content = f"Simulated result of '{label}': " + ", ".join(flat) if flat else f"Simulated result of '{label}' applied."
        outcome_node = memory.add_event("outcome", outcome_content, attributes={"revision": revision, "origin": "simulated"})
        memory.add_causal_edge(decision_node, outcome_node, weight=0.6, source="simulated")
    except Exception:
        # Memory is best-effort — never let a memory-write failure break the
        # actual decision that was already committed to the workspace.
        traceback.print_exc()

def _record_observed_outcome(workspace_id: str, label: str, text: str, revision: Optional[int] = None) -> None:
    """What actually happened after a decision: the one place a ground-truth causal edge is honest."""
    memory = _get_ws_memory(workspace_id)
    node = memory.add_event("outcome", f"Observed result of '{label}': {text}", attributes={"origin": "observed", "revision": revision},
                            entities=_extract_known_entities(label))
    decisions = [n for n in memory.nodes.values() if n.node_type == "decision" and label in n.content]
    if decisions:
        memory.add_causal_edge(decisions[-1].id, node, weight=1.0, source="ground_truth")

def edit_decision(workspace_id: str, step_id: str, new_payload: dict) -> dict:
    """Pop-to / replay per the spec: the edited step keeps its position in the
    stack, but every downstream step is recomputed against the new upstream
    state since replay_workspace() rebuilds everything from scratch."""
    state = get_latest_state(workspace_id)
    if state is None:
        return {"error": f"Workspace '{workspace_id}' not found"}
    step_ids = json.loads(state["step_ids"])
    if step_id not in step_ids:
        return {"error": f"Step '{step_id}' is not in the current stack"}
    if _step_type(step_id) == "baseline":
        return {"error": "The baseline step cannot be edited; ingest new data and create a new workspace instead"}
    with _wdb() as conn:
        conn.execute("UPDATE step_cache SET payload=? WHERE step_id=?", (json.dumps(new_payload), step_id))
    result = replay_workspace(step_ids)
    rev = save_state(workspace_id, step_ids, result)
    return {"step_id": step_id, "revision": rev, **result}

def pop_decision(workspace_id: str, step_id: str) -> dict:
    """Removes step_id and everything after it (stack pop), then replays."""
    state = get_latest_state(workspace_id)
    if state is None:
        return {"error": f"Workspace '{workspace_id}' not found"}
    step_ids = json.loads(state["step_ids"])
    if step_id not in step_ids:
        return {"error": f"Step '{step_id}' is not in the current stack"}
    if _step_type(step_id) == "baseline":
        return {"error": "The baseline step cannot be removed; it is what anchors the workspace to the business"}
    step_ids = step_ids[:step_ids.index(step_id)]
    result = replay_workspace(step_ids)
    rev = save_state(workspace_id, step_ids, result)
    return {"removed_from": step_id, "revision": rev, **result}

def get_timeline(workspace_id: str) -> List[dict]:
    with _wdb() as conn:
        rows = conn.execute(
            "SELECT revision,step_ids,metrics,changelog,hash,created_at FROM workspace_states "
            "WHERE workspace_id=? ORDER BY revision", (workspace_id,)).fetchall()
    return [{"revision": r["revision"], "step_ids": json.loads(r["step_ids"]),
             "metrics": json.loads(r["metrics"]), "changelog": json.loads(r["changelog"]),
             "hash": r["hash"], "created_at": r["created_at"]} for r in rows]


# ═══════════════════════════════════════════════════════════════════════════
# PART 8C — PREFERENCE LEARNING  ("lightweight RLHF" over decision suggestions)
# ═══════════════════════════════════════════════════════════════════════════
#
# Every decision the user accepts / edits / rejects is a reward signal. Two
# models learn from it independently, then get blended:
#
#   1. Bandit  — Beta-Bernoulli counts per (user, decision_type). Needs no
#      features, converges fast for a *specific* decision, doesn't generalize.
#   2. Logistic — a tiny online logistic regression per user over decision
#      *features* (which engine, how big a change, current business health).
#      Generalizes across decision types but needs more data to be reliable.
#
# score() blends them, weighted by how much feedback exists for that user/type
# — this is "confidence-weighted hybrid," recommended default. Swap the blend
# weight formula below if you'd rather run bandit-only or logistic-only.

FEATURE_NAMES = ["magnitude_norm", "is_commercial", "is_persistence", "is_operating", "is_macro", "rule_of40_norm"]

def _sigmoid(x: float) -> float:
    return float(1.0 / (1.0 + np.exp(-np.clip(x, -30, 30))))

def build_features(decision_type: str, payload: dict, workspace_metrics: Optional[dict] = None) -> List[float]:
    tmpl = DECISION_LIBRARY.get(decision_type, {})
    engine = tmpl.get("engine", "commercial")
    magnitude = 0.0
    for v in payload.values():
        try:
            magnitude = max(magnitude, abs(float(v)))
        except (TypeError, ValueError):
            pass
    # payload units vary (percent vs fractional pp vs headcount) — crude but
    # workable normalization for a demo-scale feature; tighten per-type if needed.
    magnitude_norm = min(1.0, magnitude / 50.0) if magnitude > 1 else min(1.0, magnitude / 0.10)
    rule_of40 = (workspace_metrics or {}).get("operating", {}).get("rule_of_40_score", 40) or 40
    rule_of40_norm = max(-1.0, min(2.0, rule_of40 / 40.0))
    return [magnitude_norm,
            1.0 if engine == "commercial" else 0.0, 1.0 if engine == "persistence" else 0.0,
            1.0 if engine == "operating" else 0.0, 1.0 if engine == "macro" else 0.0,
            rule_of40_norm]

def get_bandit(user_id: str, decision_type: str) -> Tuple[float, float]:
    with _wdb() as conn:
        row = conn.execute("SELECT alpha,beta FROM preference_bandit WHERE user_id=? AND decision_type=?",
                            (user_id, decision_type)).fetchone()
    return (row["alpha"], row["beta"]) if row else (1.0, 1.0)

def update_bandit(user_id: str, decision_type: str, action: str):
    alpha, beta = get_bandit(user_id, decision_type)
    if action == "accepted":
        alpha += 1.0
    elif action == "rejected":
        beta += 1.0
    elif action == "edited":
        alpha += 0.5; beta += 0.5
    with _wdb() as conn:
        conn.execute("""INSERT INTO preference_bandit(user_id,decision_type,alpha,beta) VALUES(?,?,?,?)
                         ON CONFLICT(user_id,decision_type) DO UPDATE SET alpha=excluded.alpha, beta=excluded.beta""",
                     (user_id, decision_type, alpha, beta))

def get_preference_weights(user_id: str) -> Tuple[List[float], float, int]:
    with _wdb() as conn:
        row = conn.execute("SELECT weights,bias,n_updates FROM preference_weights WHERE user_id=?",
                            (user_id,)).fetchone()
    if row:
        return json.loads(row["weights"]), row["bias"], row["n_updates"]
    return [0.0] * len(FEATURE_NAMES), 0.0, 0

def save_preference_weights(user_id: str, weights: List[float], bias: float, n_updates: int):
    with _wdb() as conn:
        conn.execute("""INSERT INTO preference_weights(user_id,weights,bias,n_updates) VALUES(?,?,?,?)
                         ON CONFLICT(user_id) DO UPDATE SET weights=excluded.weights, bias=excluded.bias,
                                                             n_updates=excluded.n_updates""",
                     (user_id, json.dumps(weights), bias, n_updates))

def update_logistic(user_id: str, features: List[float], label: float, lr: float = 0.15):
    w, b, n = get_preference_weights(user_id)
    w_arr, x_arr = np.array(w), np.array(features)
    pred = _sigmoid(float(np.dot(w_arr, x_arr)) + b)
    grad = pred - label
    w_arr = w_arr - lr * grad * x_arr
    b = b - lr * grad
    save_preference_weights(user_id, w_arr.tolist(), float(b), n + 1)

def record_feedback(user_id: str, decision_type: str, payload: dict, action: str,
                     workspace_metrics: Optional[dict] = None) -> dict:
    if action not in ("accepted", "rejected", "edited"):
        return {"error": "action must be one of: accepted, rejected, edited"}
    features = build_features(decision_type, payload, workspace_metrics)
    label = {"accepted": 1.0, "edited": 0.5, "rejected": 0.0}[action]
    update_bandit(user_id, decision_type, action)
    update_logistic(user_id, features, label)
    with _wdb() as conn:
        conn.execute("INSERT INTO feedback_events(user_id,decision_type,features,action,created_at) VALUES(?,?,?,?,?)",
                     (user_id, decision_type, json.dumps(features), action, datetime.now().isoformat()))
    return {"recorded": True, "user_id": user_id, "decision_type": decision_type, "action": action}

def score_decision(user_id: str, decision_type: str, payload: dict,
                    workspace_metrics: Optional[dict] = None) -> dict:
    alpha, beta = get_bandit(user_id, decision_type)
    bandit_mean = alpha / (alpha + beta)
    n = alpha + beta - 2.0  # feedback events observed for this exact (user, type)
    confidence = n / (n + 5.0)  # ramps 0→1 as feedback accumulates; tune the "5" to taste
    features = build_features(decision_type, payload, workspace_metrics)
    w, b, _ = get_preference_weights(user_id)
    logistic_score = _sigmoid(float(np.dot(np.array(w), np.array(features))) + b)
    final = confidence * logistic_score + (1 - confidence) * bandit_mean
    return {"score": round(final, 4), "bandit_mean": round(bandit_mean, 4),
            "logistic_score": round(logistic_score, 4), "confidence": round(confidence, 4),
            "samples": int(n)}

DEFAULT_SUGGESTION_PAYLOADS = {
    "increase_marketing_budget": {"percent": 15}, "hire_sdrs": {"count": 10},
    "improve_win_rate": {"delta": 0.03}, "reduce_discounting": {"delta": 0.05},
    "reduce_churn": {"nps_delta": 10}, "increase_pricing": {"percent": 5},
    "reduce_headcount": {"count": 5}, "enter_new_market": {"market_size_bn_delta": 2},
}

def suggest_decisions(workspace_id: str, user_id: str = "default", top_k: int = 5) -> List[dict]:
    state = get_latest_state(workspace_id)
    metrics = json.loads(state["metrics"]) if state else {}
    candidates = []
    for dtype, payload in DEFAULT_SUGGESTION_PAYLOADS.items():
        tmpl = DECISION_LIBRARY[dtype]
        s = score_decision(user_id, dtype, payload, metrics)
        candidates.append({"type": dtype, "payload": payload, "label": tmpl["label"](payload),
                            "engine": tmpl["engine"], **s})
    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates[:top_k]


# ═══════════════════════════════════════════════════════════════════════════
# PART 9 — FASTAPI APPLICATION
# ═══════════════════════════════════════════════════════════════════════════

from fastapi import FastAPI, File, UploadFile, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse


class ChatReq(BaseModel):
    message: str
    session_id: str = "default"

class EngineReq(BaseModel):
    engine: str
    inputs: dict
    force: bool = False
    override_reason: Optional[str] = None   # required when force is true; hard guardrails can never be forced

class CausalReq(BaseModel):
    level: str = "level_1"
    company: str = "DDOG"
    treatment: str = "SM_Spend"
    target: str = "Revenue"
    intervention_pct: float = 20.0
    forecast_horizon: int = 8

class CascadeReq(BaseModel):
    entry_engine: str = "commercial"
    inputs: dict = {}

class SqlReq(BaseModel):
    sql: str
    max_rows: int = 50

class BenchmarkReq(BaseModel):
    company: str = "DDOG"
    treatment: str = "SM_Spend"
    target: str = "Revenue"

class WorkspaceCreateReq(BaseModel):
    name: str
    based_on: Optional[str] = None  # workspace_id to branch/duplicate from

class WorkspaceRenameReq(BaseModel):
    name: Optional[str] = None
    archived: Optional[bool] = None

class DecisionPushReq(BaseModel):
    type: str
    payload: dict = {}

class DecisionEditReq(BaseModel):
    payload: dict = {}

class CompareReq(BaseModel):
    workspace_ids: List[str]

class FeedbackReq(BaseModel):
    user_id: str = "default"
    decision_type: str
    payload: dict = {}
    action: str  # accepted | rejected | edited
    workspace_id: Optional[str] = None  # optional, gives the model business-health context


app = FastAPI(
    title="RevOps Causal Intelligence API",
    description="Pearl-hierarchy causal analysis + business engines for B2B SaaS RevOps, backed by real SEC data.",
    version="6.0.0",
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                    allow_methods=["*"], allow_headers=["*"])
app.mount("/static/causal", StaticFiles(directory=str(CAUSAL_DIR)), name="causal_plots")

import meridian_api
MERIDIAN = meridian_api.install(app, meridian_api.Context(
    db_path=MERIDIAN_DB, csv_dir=CSV_DIR, get_df_real=lambda: df_real, set_df_real=_set_df_real,
    refresh_companies=_refresh_company_vocab, reset_sql=reset_sql_conn, replay_core=_replay_core,
    create_workspace=create_workspace, wdb=_wdb, chat=chat, record_observed=_record_observed_outcome,
    groq_ready=lambda: _groq_client is not None, decision_library=DECISION_LIBRARY))


@app.get("/")
def root():
    return {
        "status": "ok", "version": "6.0.0",
        "endpoints": ["/chat", "/engine", "/causal", "/cascade", "/sql", "/benchmark/run",
                      "/causal/benchmark", "/pdf/upload", "/pdf/search", "/csv/list",
                      "/timeseries", "/timeseries/metrics", "/memory/{workspace_id}/inspect",
                      "/health", "/static/causal/<file>.png",
                      "/workspace [GET/POST]", "/workspace/{id} [GET/PATCH/DELETE]",
                      "/workspace/{id}/duplicate", "/workspace/{id}/decision [POST]",
                      "/workspace/{id}/decision/{step_id} [PUT/DELETE]",
                      "/workspace/{id}/timeline", "/workspace/compare",
                      "/decisions/library", "/decisions/suggest", "/feedback",
                      "/preferences/{user_id}"],
    }

@app.get("/health")
def health():
    return {
        "status": "ok",
        "sql_tables": [v["table_name"] for v in generate_csv_metadata().values()],
        "faiss_chunks": len(_faiss_chunks), "guide_chunks": len(_guide_chunks),
        "groq_configured": _groq_client is not None,
        "warnings": ([] if _groq_client is not None else ["GROQ_API_KEY is not set: /chat and /cxo/ask are disabled; engines, scenarios and workspaces still work"]),
        "meridian": MERIDIAN.status() if MERIDIAN is not None else None,
        "optional_deps": {"dowhy": DOWHY_OK, "econml": ECONML_OK, "gcastle": GCASTLE_OK,
                           "tigramite": TIGRAMITE_OK, "faiss": FAISS_OK, "ddgs": DDGS_OK},
    }

@app.post("/chat")
def chat_ep(req: ChatReq, background_tasks: BackgroundTasks):
    return chat(req.message, req.session_id, background_tasks)

@app.post("/engine")
def engine_ep(req: EngineReq):
    if req.force and not (req.override_reason or "").strip():
        raise HTTPException(status_code=400, detail="force requires an override_reason, which is logged")
    if req.force and MERIDIAN is not None:
        MERIDIAN.log_override("engine", req.override_reason, {"engine": req.engine, "inputs": req.inputs})
    return run_engine(req.engine, req.inputs, req.force)

@app.post("/causal")
def causal_ep(req: CausalReq):
    chart_sink: Dict[str, Any] = {}
    result = _run_causal_pipeline_tool({
        "level": req.level, "company": req.company, "treatment": req.treatment,
        "target": req.target, "intervention_pct": req.intervention_pct,
        "forecast_horizon": req.forecast_horizon}, chart_sink=chart_sink)
    return {"result": result, "chart": chart_sink.get("quarterly_projection")}

@app.post("/cascade")
def cascade_ep(req: CascadeReq):
    cascade = state_graph.run_cascade(req.entry_engine, req.inputs)
    return {"explanation": state_graph.explain_cascade(cascade),
            "results": {k: v.get("outputs", {}) for k, v in cascade.items()}}

@app.post("/sql")
def sql_ep(req: SqlReq):
    return {"result": json.loads(run_sql_query(req.sql, req.max_rows))}

@app.post("/benchmark/run")
def benchmark_run_ep(req: BenchmarkReq):
    """Runs the full L1+L2+L3 pipeline and saves the L1 DAG plot + benchmark.json — can take a few seconds."""
    try:
        return run_full_benchmark(req.company, req.treatment, req.target)
    except Exception as e:
        raise HTTPException(500, f"Benchmark failed: {e}")

@app.get("/causal/benchmark")
def get_benchmark():
    p = CAUSAL_DIR / "benchmark.json"
    if not p.exists():
        return JSONResponse({"error": "No benchmark saved yet. POST /benchmark/run first."}, status_code=404)
    return json.loads(p.read_text())

@app.post("/pdf/upload")
async def upload_pdf(file: UploadFile = File(...), is_guideline: bool = False):
    if not file.filename.endswith(".pdf"):
        raise HTTPException(400, "Only PDFs accepted.")
    dest = PDF_DIR / file.filename
    with dest.open("wb") as b:
        shutil.copyfileobj(file.file, b)
    n = ingest_pdf(dest, is_guideline=is_guideline)
    return {"filename": file.filename, "chunks_added": n, "is_guideline": is_guideline}

@app.get("/pdf/search")
def pdf_search_ep(q: str, k: int = 4):
    return {"results": json.loads(search_pdf(q, k))}

@app.get("/timeseries")
def timeseries_ep(company: str = "DDOG", metrics: str = ""):
    keys = [m.strip() for m in metrics.split(",") if m.strip()] if metrics else None
    return get_quarterly_timeseries(company, keys)

@app.get("/timeseries/metrics")
def timeseries_metrics_ep():
    return {"companies": sorted(df_real["Company"].unique().tolist()), "metrics": QUARTERLY_METRICS}

@app.get("/memory/{workspace_id}/inspect")
def memory_inspect_ep(workspace_id: str, limit: int = 20):
    """Debug view into a workspace's MAGMA memory graph: node/edge counts per
    relation type and the most recent events. Not used by the frontend —
    useful for verifying the memory system is actually populating and
    linking things, since a silently-empty memory graph would otherwise look
    identical to a working one from the chat reply alone."""
    memory = _get_ws_memory(workspace_id)
    recent = [
        {"id": nid, "type": memory.nodes[nid].node_type, "content": memory.nodes[nid].content[:160],
         "created_at": memory.nodes[nid].created_at}
        for nid in list(reversed(memory.order))[:limit]
    ]
    return {
        "workspace_id": workspace_id,
        "node_count": len(memory.nodes),
        "edge_counts": {name: g.number_of_edges() for name, g in memory.graphs.items()},
        "recent_events": recent,
    }

@app.get("/csv/list")
def csv_list():
    return generate_csv_metadata()

@app.delete("/session/{sid}")
def clear_session(sid: str):
    history = _create_sql_history(sid)
    if history is not None:
        history.clear()
    _PENDING_CLARIFICATIONS.pop(sid, None)
    return {"cleared": sid}


# ── Decision Workspaces ──────────────────────────────────────────────────────

@app.post("/workspace")
def workspace_create_ep(req: WorkspaceCreateReq):
    return create_workspace(req.name, req.based_on)

@app.get("/workspace")
def workspace_list_ep():
    return {"workspaces": list_workspaces()}

@app.get("/workspace/{wid}")
def workspace_get_ep(wid: str):
    w = get_workspace(wid)
    if w is None:
        raise HTTPException(404, f"Workspace '{wid}' not found")
    return w

@app.post("/workspace/{wid}/duplicate")
def workspace_duplicate_ep(wid: str, req: WorkspaceCreateReq):
    if get_workspace(wid) is None:
        raise HTTPException(404, f"Workspace '{wid}' not found")
    return create_workspace(req.name, based_on=wid)

@app.patch("/workspace/{wid}")
def workspace_rename_ep(wid: str, req: WorkspaceRenameReq):
    if get_workspace(wid) is None:
        raise HTTPException(404, f"Workspace '{wid}' not found")
    with _wdb() as conn:
        if req.name is not None:
            conn.execute("UPDATE workspaces SET name=? WHERE id=?", (req.name, wid))
        if req.archived is not None:
            conn.execute("UPDATE workspaces SET archived=? WHERE id=?", (int(req.archived), wid))
    return get_workspace(wid)

@app.delete("/workspace/{wid}")
def workspace_delete_ep(wid: str):
    if get_workspace(wid) is None:
        raise HTTPException(404, f"Workspace '{wid}' not found")
    with _wdb() as conn:
        conn.execute("DELETE FROM workspaces WHERE id=?", (wid,))
        conn.execute("DELETE FROM workspace_states WHERE workspace_id=?", (wid,))
    return {"deleted": wid}

@app.post("/workspace/{wid}/decision")
def decision_push_ep(wid: str, req: DecisionPushReq):
    result = push_decision(wid, req.type, req.payload)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result

@app.put("/workspace/{wid}/decision/{step_id}")
def decision_edit_ep(wid: str, step_id: str, req: DecisionEditReq):
    result = edit_decision(wid, step_id, req.payload)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result

@app.delete("/workspace/{wid}/decision/{step_id}")
def decision_pop_ep(wid: str, step_id: str):
    result = pop_decision(wid, step_id)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result

@app.get("/workspace/{wid}/timeline")
def workspace_timeline_ep(wid: str):
    if get_workspace(wid) is None:
        raise HTTPException(404, f"Workspace '{wid}' not found")
    return {"workspace_id": wid, "revisions": get_timeline(wid)}

@app.post("/workspace/compare")
def workspace_compare_ep(req: CompareReq):
    out = {}
    for wid in req.workspace_ids:
        w = get_workspace(wid)
        if w is None:
            raise HTTPException(404, f"Workspace '{wid}' not found")
        out[wid] = {"name": w["name"], "metrics": w["metrics"], "revision": w["revision"]}
    return {"comparison": out}


# ── Decision Library + Preference Learning ("lightweight RLHF") ─────────────

@app.get("/decisions/library")
def decisions_library_ep():
    return {dtype: {"engine": t["engine"], "example_payload": DEFAULT_SUGGESTION_PAYLOADS[dtype]}
            for dtype, t in DECISION_LIBRARY.items()}

@app.get("/decisions/suggest")
def decisions_suggest_ep(workspace_id: str, user_id: str = "default", top_k: int = 5):
    if get_workspace(workspace_id) is None:
        raise HTTPException(404, f"Workspace '{workspace_id}' not found")
    return {"suggestions": suggest_decisions(workspace_id, user_id, top_k)}

@app.post("/feedback")
def feedback_ep(req: FeedbackReq):
    if req.decision_type not in DECISION_LIBRARY:
        raise HTTPException(400, f"Unknown decision type '{req.decision_type}'. Valid: {list(DECISION_LIBRARY.keys())}")
    metrics = None
    if req.workspace_id:
        w = get_workspace(req.workspace_id)
        if w is None:
            raise HTTPException(404, f"Workspace '{req.workspace_id}' not found")
        metrics = w["metrics"]
    result = record_feedback(req.user_id, req.decision_type, req.payload, req.action, metrics)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result

@app.get("/preferences/{user_id}")
def preferences_get_ep(user_id: str):
    weights, bias, n_updates = get_preference_weights(user_id)
    with _wdb() as conn:
        bandit_rows = conn.execute(
            "SELECT decision_type, alpha, beta FROM preference_bandit WHERE user_id=?", (user_id,)).fetchall()
    return {
        "user_id": user_id,
        "logistic_model": {"feature_names": FEATURE_NAMES, "weights": weights, "bias": bias, "n_updates": n_updates},
        "bandit_model": {r["decision_type"]: {"alpha": r["alpha"], "beta": r["beta"],
                                               "mean": r["alpha"] / (r["alpha"] + r["beta"])}
                          for r in bandit_rows},
    }


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8001))   # 8001 so this can run beside AnsimusAi.data on 8000
    print(f"\n🚀 RevOps Causal Intelligence API starting on http://localhost:{port}")
    print(f"📖 Docs: http://localhost:{port}/docs\n")
    uvicorn.run(app, host="0.0.0.0", port=port)