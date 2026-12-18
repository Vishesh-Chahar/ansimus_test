"""The 21 extra columns in the final output are NOT matched from any source --
they are predefined derived metrics computed purely from the base 14-column
table. Every operation here is deterministic and auditable.
"""
from __future__ import annotations

import polars as pl

from app.logging_config import get_logger, log_debug

logger = get_logger("pipeline.derived_metrics")

FINAL_COLUMNS = [
    "Company", "Period", "Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s",
    "RD_000s", "SM_000s", "GA_000s", "OperatingIncome_000s", "NetIncome_000s",
    "OCF_000s", "FCF_000s", "NRR_pct", "Customers", "Headcount",
    "GrossMargin_pct", "RD_pct_Rev", "SM_pct_Rev", "GA_pct_Rev", "OpMargin_pct",
    "FCF_Margin_pct", "Revenue", "GrossProfit", "RD_Spend", "SM_Spend", "GA_Spend",
    "OperatingIncome", "NetIncome", "FCF", "YoY_Rev_Growth", "Rev_per_HC",
    "Total_OpEx", "Rule_of_40", "SM_Efficiency",
    "MoM_Rev_Growth", "SM_Incremental_Efficiency",
]

DERIVED_OPERATIONS = {
    "GrossMargin_pct": "GrossProfit_000s / Revenue_000s * 100",
    "RD_pct_Rev": "RD_000s / Revenue_000s * 100",
    "SM_pct_Rev": "SM_000s / Revenue_000s * 100",
    "GA_pct_Rev": "GA_000s / Revenue_000s * 100",
    "OpMargin_pct": "OperatingIncome_000s / Revenue_000s * 100",
    "FCF_Margin_pct": "FCF_000s / Revenue_000s * 100",
    "Revenue": "Revenue_000s * 1000",
    "GrossProfit": "GrossProfit_000s * 1000",
    "RD_Spend": "RD_000s * 1000",
    "SM_Spend": "SM_000s * 1000",
    "GA_Spend": "GA_000s * 1000",
    "OperatingIncome": "OperatingIncome_000s * 1000",
    "NetIncome": "NetIncome_000s * 1000",
    "FCF": "FCF_000s * 1000",
    "YoY_Rev_Growth": "(Revenue_000s - Revenue_000s[t-12 same Company]) / Revenue_000s[t-12 same Company] * 100",
    "MoM_Rev_Growth": "(Revenue_000s - Revenue_000s[t-1 same Company]) / Revenue_000s[t-1 same Company] * 100",
    "Rev_per_HC": "(Revenue_000s * 1000) / Headcount",
    "Total_OpEx": "RD_000s + SM_000s + GA_000s",
    "Rule_of_40": "YoY_Rev_Growth + OpMargin_pct",
    "SM_Efficiency": "Revenue_000s / SM_000s",
    "SM_Incremental_Efficiency": "(Revenue_000s - Revenue_000s[t-1 same Company]) / SM_000s",
}


def apply_derived_metrics(base: pl.DataFrame) -> pl.DataFrame:
    df = base.sort(["Company", "Period"])
    df = df.with_columns(
        [
            (pl.col("GrossProfit_000s") / pl.col("Revenue_000s") * 100).alias("GrossMargin_pct"),
            (pl.col("RD_000s") / pl.col("Revenue_000s") * 100).alias("RD_pct_Rev"),
            (pl.col("SM_000s") / pl.col("Revenue_000s") * 100).alias("SM_pct_Rev"),
            (pl.col("GA_000s") / pl.col("Revenue_000s") * 100).alias("GA_pct_Rev"),
            (pl.col("OperatingIncome_000s") / pl.col("Revenue_000s") * 100).alias("OpMargin_pct"),
            (pl.col("FCF_000s") / pl.col("Revenue_000s") * 100).alias("FCF_Margin_pct"),
            (pl.col("Revenue_000s") * 1000).alias("Revenue"),
            (pl.col("GrossProfit_000s") * 1000).alias("GrossProfit"),
            (pl.col("RD_000s") * 1000).alias("RD_Spend"),
            (pl.col("SM_000s") * 1000).alias("SM_Spend"),
            (pl.col("GA_000s") * 1000).alias("GA_Spend"),
            (pl.col("OperatingIncome_000s") * 1000).alias("OperatingIncome"),
            (pl.col("NetIncome_000s") * 1000).alias("NetIncome"),
            (pl.col("FCF_000s") * 1000).alias("FCF"),
            (pl.col("RD_000s") + pl.col("SM_000s") + pl.col("GA_000s")).alias("Total_OpEx"),
        ]
    )
    # Names now mean what they say, and match the AnsimusAi.CxO advisor's definitions:
    #   YoY_Rev_Growth  : versus the same company 12 months earlier (empty for the first 12 months)
    #   MoM_Rev_Growth  : the previous behaviour of YoY_Rev_Growth, which was actually month on month
    #   SM_Efficiency   : revenue per unit of S&M spend (advisor definition)
    #   SM_Incremental_Efficiency : the previous SM_Efficiency (extra revenue per unit of S&M)
    #   Rule_of_40      : YoY growth + operating margin (advisor definition; was growth + FCF margin)
    df = df.with_columns(
        [
            pl.col("Revenue_000s").shift(1).over("Company").alias("_prev_rev_000s"),
            pl.col("Revenue_000s").shift(12).over("Company").alias("_rev_12m_ago_000s"),
        ]
    )
    df = df.with_columns(
        [
            ((pl.col("Revenue_000s") - pl.col("_rev_12m_ago_000s")) / pl.col("_rev_12m_ago_000s") * 100).alias("YoY_Rev_Growth"),
            ((pl.col("Revenue_000s") - pl.col("_prev_rev_000s")) / pl.col("_prev_rev_000s") * 100).alias("MoM_Rev_Growth"),
            ((pl.col("Revenue_000s") * 1000) / pl.col("Headcount")).alias("Rev_per_HC"),
            (pl.col("Revenue_000s") / pl.col("SM_000s")).alias("SM_Efficiency"),
            ((pl.col("Revenue_000s") - pl.col("_prev_rev_000s")) / pl.col("SM_000s")).alias("SM_Incremental_Efficiency"),
        ]
    )
    df = df.with_columns([(pl.col("YoY_Rev_Growth") + pl.col("OpMargin_pct")).alias("Rule_of_40")])
    df = df.drop(["_prev_rev_000s", "_rev_12m_ago_000s"])
    df = df.select(FINAL_COLUMNS)
    log_debug(logger, "derived metrics applied", rows=df.height, columns=len(FINAL_COLUMNS))
    return df
