"""Canonical schema representation + schema profiler + schema graph + two-phase
candidate retrieval (lexical BM25 + semantic embedding), following the
retrieval-then-rerank design used by Magneto (Liu et al., VLDB'25) and the
value-enriched column serialization used by Magneto / Schemora, rather than
handing raw column lists to the LLM.
"""
from __future__ import annotations

import re

import networkx as nx
import numpy as np
import polars as pl
from pydantic import BaseModel, Field

from app.logging_config import get_logger, log_info

logger = get_logger("pipeline.schema_profiler")

# Try a real sentence embedding model; fall back to TF-IDF cosine similarity
# if it (or its weights from HuggingFace) is not reachable in this environment.
_EMBED_BACKEND: str | None = None
_st_model = None
try:
    from sentence_transformers import SentenceTransformer

    _st_model = SentenceTransformer("BAAI/bge-small-en-v1.5")
    _EMBED_BACKEND = "sentence-transformers"
except Exception as exc:  # noqa: BLE001
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity

    _EMBED_BACKEND = "tfidf-fallback"
    log_info(
        logger,
        "sentence-transformers unavailable, using TF-IDF cosine similarity as the semantic-retrieval stand-in",
        reason=str(exc),
    )


class ColumnProfile(BaseModel):
    source: str
    table: str
    name: str
    dtype: str
    nullable: bool
    null_pct: float
    n_unique: int
    sample_values: list[str] = Field(default_factory=list)

    def serialize(self) -> str:
        """Magneto/Schemora-style enriched serialization: name + type + context + sample values,
        not just the bare column name, so lexical/semantic retrieval has real signal to work with."""
        samples = ", ".join(self.sample_values[:5])
        return (
            f"table={self.table} column={self.name} dtype={self.dtype} "
            f"null_pct={self.null_pct:.0%} samples=[{samples}]"
        )


class TargetField(BaseModel):
    name: str
    description: str
    dtype: str

    def serialize(self) -> str:
        return f"target_field={self.name} dtype={self.dtype} meaning={self.description}"


TARGET_FIELDS = [
    TargetField(name="Company", description="Legal entity / plant / business unit name", dtype="string"),
    TargetField(name="Period", description="Reporting month, e.g. 2024-01", dtype="string"),
    TargetField(name="Revenue_000s", description="Total net sales revenue in thousands of rupees", dtype="float"),
    TargetField(name="CostOfRevenue_000s", description="Cost of goods sold / direct cost of revenue in thousands", dtype="float"),
    TargetField(name="GrossProfit_000s", description="Revenue minus cost of revenue, in thousands", dtype="float"),
    TargetField(name="RD_000s", description="Research and development spend in thousands", dtype="float"),
    TargetField(name="SM_000s", description="Sales and marketing spend in thousands", dtype="float"),
    TargetField(name="GA_000s", description="General and administrative spend in thousands", dtype="float"),
    TargetField(name="OperatingIncome_000s", description="Operating income / EBIT in thousands", dtype="float"),
    TargetField(name="NetIncome_000s", description="Net income after tax and interest, in thousands", dtype="float"),
    TargetField(name="OCF_000s", description="Operating cash flow in thousands", dtype="float"),
    TargetField(name="FCF_000s", description="Free cash flow (OCF minus capex) in thousands", dtype="float"),
    TargetField(name="NRR_pct", description="Net revenue retention percentage", dtype="float"),
    TargetField(name="Customers", description="Count of active customers", dtype="int"),
    TargetField(name="Headcount", description="Count of active employees", dtype="int"),
]


def profile_polars_df(df: pl.DataFrame, source: str, table: str) -> list[ColumnProfile]:
    profiles = []
    n = df.height
    for col in df.columns:
        s = df[col]
        null_ct = s.null_count()
        try:
            n_unique = s.n_unique()
        except Exception:
            n_unique = -1
        try:
            samples = [str(v) for v in s.drop_nulls().head(5).to_list()]
        except Exception:
            samples = []
        profiles.append(
            ColumnProfile(
                source=source, table=table, name=col, dtype=str(s.dtype),
                nullable=null_ct > 0, null_pct=(null_ct / n) if n else 0.0,
                n_unique=n_unique, sample_values=samples,
            )
        )
    return profiles


def build_schema_graph(all_profiles: list[ColumnProfile]) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    for p in all_profiles:
        tbl_node = f"{p.source}:{p.table}"
        col_node = f"{p.source}:{p.table}:{p.name}"
        g.add_node(tbl_node, kind="table")
        g.add_node(col_node, kind="column", profile=p)
        g.add_edge(tbl_node, col_node, relation="contains")
    return g


_token_re = re.compile(r"[A-Za-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _token_re.findall(text)]


class RetrievalIndex:
    """Two-phase (lexical + semantic) candidate retrieval over serialized column
    representations, fused into a single score. Mirrors Magneto's retrieval phase,
    which precedes an LLM reranking phase (done separately in the matcher)."""

    def __init__(self, target_fields: list[TargetField]):
        from rank_bm25 import BM25Okapi

        self.target_fields = target_fields
        self.corpus_text = [tf.serialize() for tf in target_fields]
        self.bm25 = BM25Okapi([_tokenize(t) for t in self.corpus_text])
        self.embed_backend = _EMBED_BACKEND
        if _EMBED_BACKEND == "sentence-transformers":
            self.target_emb = _st_model.encode(self.corpus_text, normalize_embeddings=True)
        else:
            from sklearn.feature_extraction.text import TfidfVectorizer

            self.vectorizer = TfidfVectorizer()
            self.target_tfidf = self.vectorizer.fit_transform(self.corpus_text)

    def _semantic_scores(self, query_text: str) -> np.ndarray:
        if self.embed_backend == "sentence-transformers":
            q = _st_model.encode([query_text], normalize_embeddings=True)
            return (q @ self.target_emb.T)[0]
        from sklearn.metrics.pairwise import cosine_similarity

        q = self.vectorizer.transform([query_text])
        return cosine_similarity(q, self.target_tfidf)[0]

    def retrieve(self, col: ColumnProfile, top_k: int = 5) -> list[dict]:
        query_text = col.serialize()
        lexical = np.array(self.bm25.get_scores(_tokenize(query_text)))
        if lexical.max() > 0:
            lexical = lexical / lexical.max()
        semantic = self._semantic_scores(query_text)
        semantic = np.clip(semantic, 0, None)

        structural = np.zeros(len(self.target_fields))
        for i, tf in enumerate(self.target_fields):
            numeric_target = tf.dtype in ("float", "int")
            numeric_col = "Int" in col.dtype or "Float" in col.dtype
            structural[i] = 1.0 if numeric_target == numeric_col else 0.0

        fused = 0.45 * lexical + 0.40 * semantic + 0.15 * structural
        order = np.argsort(-fused)[:top_k]
        return [
            {
                "target_field": self.target_fields[i].name,
                "lexical": float(lexical[i]),
                "semantic": float(semantic[i]),
                "structural": float(structural[i]),
                "fused": float(fused[i]),
            }
            for i in order
        ]


def get_embed_backend() -> str:
    return _EMBED_BACKEND or "unknown"
