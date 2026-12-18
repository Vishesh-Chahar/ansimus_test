"""
MAGMA-lite — a scoped implementation of the retrieval mechanism from:

  Jiang, Li, Li & Li. "MAGMA: A Multi-Graph based Agentic Memory Architecture
  for AI Agents." ACL 2026. https://aclanthology.org/2026.acl-long.1709/

Paper's core idea (Sec. 3): instead of one flat vector store, represent every
memory item across four ORTHOGONAL relation graphs — Temporal, Causal,
Semantic, Entity — and retrieve via a policy-guided traversal that weights
edge types by query intent, rather than pure similarity search. Their
ablation (Table 4) shows removing the intent-adaptive policy costs more
accuracy than removing any single graph, and the causal/temporal graphs
matter most for "why"/"when" questions — which is exactly the shape of
question this RevOps agent gets asked ("why did revenue move", "what did
we decide last time", "what happened when we raised SM spend").

This module implements, faithfully to the paper's structure:
  - Sec 3.2  Unified node representation + 4 relation graphs
  - Sec 3.3  Adaptive Hierarchical Retrieval: intent classification ->
             multi-signal RRF anchor fusion -> intent-weighted beam-search
             traversal (Algorithm 1) -> provenance-tagged linearized context
  - Sec 3.4  Dual-stream memory evolution: synchronous Fast Path (event
             segmentation + indexing + temporal edge, no LLM) and an
             asynchronous Slow Path (LLM-inferred causal/entity links)

Two deliberate departures from the paper, both because this app already has
something the paper's target domain (chat logs) doesn't:
  1. Embeddings: a stateless HashingVectorizer (sklearn, already a
     dependency here) instead of all-MiniLM-L6-v2 — no model download, no
     corpus-fitting step, good enough for short business-decision text.
     Swap in a real sentence embedder via `encoder=` if you want closer
     parity with the paper's numbers.
  2. Causal edges from *applied decisions* are GROUND TRUTH, taken straight
     from the actual simulation engine's before/after metrics — not
     LLM-inferred. The paper has to infer causal links because chat logs
     have no ground truth; we do, for anything that went through
     push_decision(). The LLM (Slow Path) is reserved for inferring
     causal/entity links between free-text chat turns, where no ground
     truth exists — matching the paper's actual use case.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import networkx as nx
from sklearn.feature_extraction.text import HashingVectorizer

# ── Config (paper's Table 6, adapted) ───────────────────────────────────────
EMBED_DIM = 256
SEMANTIC_WINDOW = 200        # only compare a new node against this many recent
                              # nodes when building semantic edges — bounds
                              # write cost to O(window) instead of O(n^2).
SEMANTIC_THRESHOLD = 0.20    # cos(vi, vj) > theta_sim  (paper: 0.10-0.30)
RRF_K = 60                   # paper: 60
ANCHOR_TOP_K = 8
MAX_DEPTH = 4                # paper: up to 5 hops
BEAM_WIDTH = 6
NODE_BUDGET = 16             # paper: up to 200 for their scale; we're chat-scoped
DECAY = 0.85                 # gamma in Algorithm 1
LAMBDA1, LAMBDA2 = 1.0, 0.5  # Eq. 5 structural vs. semantic coefficients

# Eq. 6: w_Tq — per-intent edge-type weights ("steering wheel" in the paper).
# WHY biases toward Causal, WHEN toward Temporal, ENTITY toward Entity edges;
# WHAT (default/open) leans Semantic. Values are relative, not normalized.
EDGE_INTENT_WEIGHTS: Dict[str, Dict[str, float]] = {
    "WHY":    {"causal": 5.0, "temporal": 1.0, "semantic": 1.0, "entity": 2.0},
    "WHEN":   {"causal": 1.0, "temporal": 4.0, "semantic": 0.5, "entity": 1.0},
    "ENTITY": {"causal": 2.0, "temporal": 0.5, "semantic": 1.0, "entity": 5.0},
    "WHAT":   {"causal": 2.0, "temporal": 1.0, "semantic": 3.0, "entity": 1.5},
}

_INTENT_PATTERNS = [
    ("WHY", re.compile(r"\bwhy\b|\bbecause\b|\breason(s)?\b|\bcause[sd]?\b|\bled to\b|\bresult(ed)?\s+in\b", re.I)),
    ("WHEN", re.compile(r"\bwhen\b|\blast (week|month|quarter|year)\b|\bhistory\b|\btimeline\b|\bso far\b", re.I)),
    ("ENTITY", re.compile(r"\bwho\b|\bwhich (decision|engine|company)\b|\bwhat did we (decide|apply)\b", re.I)),
]


def classify_intent(query: str) -> str:
    """Stage 1 (Sec 3.3): lightweight intent classifier, Tq in {WHY, WHEN, ENTITY, WHAT}."""
    for intent, pat in _INTENT_PATTERNS:
        if pat.search(query or ""):
            return intent
    return "WHAT"


@dataclass
class EventNode:
    """Eq. 3: n_i = <c_i, tau_i, v_i, A_i> — content, timestamp, embedding, attributes."""
    id: str
    workspace_id: str
    node_type: str          # "chat_user" | "chat_assistant" | "decision" | "outcome" | "tool_result"
    content: str
    created_at: str         # ISO timestamp
    attributes: Dict[str, Any] = field(default_factory=dict)
    embedding: Optional[np.ndarray] = None


def _new_id() -> str:
    return "ev_" + uuid.uuid4().hex[:12]


def _cosine(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> float:
    if a is None or b is None:
        return 0.0
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _rrf_fuse(rank_lists: List[List[str]], k: int = RRF_K, top_k: int = ANCHOR_TOP_K) -> List[str]:
    """Eq. 4: Reciprocal Rank Fusion across {vector, keyword, temporal} rankings."""
    scores: Dict[str, float] = defaultdict(float)
    for ranks in rank_lists:
        for i, node_id in enumerate(ranks):
            scores[node_id] += 1.0 / (k + i + 1)
    return [nid for nid, _ in sorted(scores.items(), key=lambda kv: -kv[1])[:top_k]]


class WorkspaceMemory:
    """The multi-graph memory substrate (Sec 3.2) for a single workspace.

    Four orthogonal graphs share the same node ids:
      temporal: nx.DiGraph, strictly ordered chain (immutable once written)
      causal:   nx.DiGraph, directed cause -> effect
      semantic: nx.Graph,   undirected, edge iff cos(vi,vj) > theta_sim
      entity:   nx.Graph,   bipartite-ish: event_id <-> "entity:<name>" string node
    """

    def __init__(self, workspace_id: str, db_path: Path, encoder: Optional[Callable[[str], np.ndarray]] = None):
        self.workspace_id = workspace_id
        self.db_path = db_path
        self.nodes: Dict[str, EventNode] = {}
        self.order: List[str] = []  # insertion order == temporal order
        self.graphs: Dict[str, "nx.Graph"] = {
            "temporal": nx.DiGraph(),
            "causal": nx.DiGraph(),
            "semantic": nx.Graph(),
            "entity": nx.Graph(),
        }
        self._encoder = encoder or self._default_encoder
        self._init_db()
        self._load()

    # ── storage ──────────────────────────────────────────────────────────
    def _db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._db() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS magma_nodes(
                id TEXT PRIMARY KEY, workspace_id TEXT, node_type TEXT, content TEXT,
                created_at TEXT, attributes TEXT, embedding TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_magma_nodes_ws ON magma_nodes(workspace_id);
            CREATE TABLE IF NOT EXISTS magma_edges(
                id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT,
                graph TEXT, src TEXT, dst TEXT, weight REAL, source TEXT, created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_magma_edges_ws ON magma_edges(workspace_id);
            """)

    def _load(self):
        with self._db() as conn:
            for row in conn.execute(
                "SELECT * FROM magma_nodes WHERE workspace_id=? ORDER BY created_at ASC", (self.workspace_id,)
            ):
                emb = np.array(json.loads(row["embedding"]), dtype=np.float32) if row["embedding"] else None
                node = EventNode(row["id"], row["workspace_id"], row["node_type"], row["content"],
                                  row["created_at"], json.loads(row["attributes"] or "{}"), emb)
                self.nodes[node.id] = node
                self.order.append(node.id)
                for g in self.graphs.values():
                    g.add_node(node.id)
            for row in conn.execute(
                "SELECT * FROM magma_edges WHERE workspace_id=?", (self.workspace_id,)
            ):
                g = self.graphs.get(row["graph"])
                if g is not None:
                    g.add_node(row["src"]); g.add_node(row["dst"])
                    g.add_edge(row["src"], row["dst"], weight=row["weight"], source=row["source"])

    def _persist_node(self, node: EventNode):
        with self._db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO magma_nodes(id,workspace_id,node_type,content,created_at,attributes,embedding) "
                "VALUES(?,?,?,?,?,?,?)",
                (node.id, node.workspace_id, node.node_type, node.content, node.created_at,
                 json.dumps(node.attributes), json.dumps(node.embedding.tolist()) if node.embedding is not None else None))

    def _persist_edge(self, graph: str, src: str, dst: str, weight: float, source: str):
        with self._db() as conn:
            conn.execute(
                "INSERT INTO magma_edges(workspace_id,graph,src,dst,weight,source,created_at) VALUES(?,?,?,?,?,?,?)",
                (self.workspace_id, graph, src, dst, weight, source, datetime.now().isoformat()))

    def _add_edge(self, graph: str, src: str, dst: str, weight: float = 1.0, source: str = "ground_truth"):
        g = self.graphs[graph]
        if g.has_edge(src, dst):
            return
        g.add_node(src); g.add_node(dst)
        g.add_edge(src, dst, weight=weight, source=source)
        self._persist_edge(graph, src, dst, weight, source)

    # ── embedding ────────────────────────────────────────────────────────
    @staticmethod
    def _default_encoder(text: str) -> np.ndarray:
        vec = HashingVectorizer(n_features=EMBED_DIM, alternate_sign=False, norm="l2").transform([text or ""])
        return vec.toarray()[0].astype(np.float32)

    def _embed(self, text: str) -> np.ndarray:
        return self._encoder(text)

    # ── Fast Path (Sec 3.4, Algorithm 2): synchronous, no LLM ──────────────
    def add_event(self, node_type: str, content: str, attributes: Optional[dict] = None,
                  entities: Optional[List[str]] = None) -> str:
        node_id = _new_id()
        now = datetime.now().isoformat()
        vec = self._embed(content)
        node = EventNode(node_id, self.workspace_id, node_type, content, now, attributes or {}, vec)
        self.nodes[node_id] = node
        for g in self.graphs.values():
            g.add_node(node_id)
        self._persist_node(node)

        # Temporal backbone (immutable chain, ground truth by construction).
        if self.order:
            self._add_edge("temporal", self.order[-1], node_id, weight=1.0, source="ground_truth")
        self.order.append(node_id)

        # Semantic edges vs. a bounded recent window — avoids O(n^2) growth.
        for other_id in self.order[-SEMANTIC_WINDOW - 1:-1]:
            sim = _cosine(vec, self.nodes[other_id].embedding)
            if sim > SEMANTIC_THRESHOLD:
                self._add_edge("semantic", node_id, other_id, weight=sim, source="ground_truth")

        # Entity edges — explicit vocab passed by the caller (decision_type,
        # engine, company, treatment/target vars). No LLM/NER needed: this
        # app's entity vocabulary is small and known ahead of time.
        for entity in (entities or []):
            self._add_edge("entity", node_id, f"entity:{entity}", weight=1.0, source="ground_truth")

        return node_id

    def add_causal_edge(self, from_id: str, to_id: str, weight: float = 1.0, source: str = "ground_truth"):
        """Direct hook for GROUND-TRUTH causal edges — e.g. decision -> observed
        engine outcome, computed from the real simulation, not inferred."""
        if from_id in self.nodes and to_id in self.nodes:
            self._add_edge("causal", from_id, to_id, weight, source)

    # ── Slow Path (Sec 3.4, Algorithm 3): async, LLM-inferred ──────────────
    def consolidate_node(self, node_id: str, llm_infer_fn: Callable[[str, List[dict]], List[dict]]):
        """Runs off the critical path (schedule via FastAPI BackgroundTasks).
        Only free-text chat nodes go through this — decision/outcome nodes
        already carry ground-truth causal edges from add_causal_edge()."""
        node = self.nodes.get(node_id)
        if node is None or node.node_type not in ("chat_user", "chat_assistant"):
            return
        neighborhood = self._neighborhood(node_id, hops=2)
        neighborhood.discard(node_id)
        if len(neighborhood) < 2:
            return
        ctx = [{"ref": n, "t": self.nodes[n].created_at, "content": self.nodes[n].content}
               for n in neighborhood if n in self.nodes]
        try:
            inferred = llm_infer_fn(node.content, ctx) or []
        except Exception:
            return
        for edge in inferred:
            target = edge.get("target")
            relation = edge.get("relation")
            if target not in self.nodes:
                continue
            if relation == "causal":
                self._add_edge("causal", target, node_id, weight=0.7, source="llm")
            elif relation == "entity" and edge.get("entity"):
                self._add_edge("entity", node_id, f"entity:{edge['entity']}", weight=0.6, source="llm")

    def _neighborhood(self, node_id: str, hops: int = 2) -> set:
        seen = {node_id}
        frontier = {node_id}
        for _ in range(hops):
            nxt = set()
            for g in self.graphs.values():
                for u in frontier:
                    if u in g:
                        nxt.update(g.neighbors(u))
            nxt -= seen
            seen |= nxt
            frontier = nxt
        return seen

    # ── Query Process (Sec 3.3): Adaptive Hierarchical Retrieval ───────────
    def _rank_by_similarity(self, qvec: np.ndarray) -> List[str]:
        scored = [(nid, _cosine(qvec, n.embedding)) for nid, n in self.nodes.items()]
        scored.sort(key=lambda x: -x[1])
        return [nid for nid, s in scored if s > 0][:50]

    def _rank_by_keyword(self, query: str) -> List[str]:
        terms = set(re.findall(r"[a-zA-Z0-9_]+", (query or "").lower()))
        scored = []
        for nid, n in self.nodes.items():
            content_terms = set(re.findall(r"[a-zA-Z0-9_]+", n.content.lower()))
            overlap = len(terms & content_terms)
            if overlap:
                scored.append((nid, overlap))
        scored.sort(key=lambda x: -x[1])
        return [nid for nid, _ in scored][:50]

    def _rank_by_recency(self) -> List[str]:
        return list(reversed(self.order))[:50]

    def _traverse(self, anchors: List[str], qvec: np.ndarray, intent: str) -> Dict[str, float]:
        """Algorithm 1: heuristic beam search, Eq. 5 transition score."""
        weights = EDGE_INTENT_WEIGHTS.get(intent, EDGE_INTENT_WEIGHTS["WHAT"])
        max_w = max(weights.values())
        visited: Dict[str, float] = {a: 1.0 for a in anchors}
        frontier = list(anchors)
        for _ in range(MAX_DEPTH):
            if not frontier or len(visited) >= NODE_BUDGET:
                break
            candidates: List[Tuple[str, float]] = []
            for u in frontier:
                u_score = visited.get(u, 1.0)
                for graph_name, g in self.graphs.items():
                    if u not in g:
                        continue
                    for v in g.neighbors(u):
                        if v in visited:
                            continue
                        struct = weights.get(graph_name, 1.0) / max_w  # normalize to [~0,1]
                        sim = _cosine(self.nodes[v].embedding if v in self.nodes else None, qvec)
                        s_uv = math.exp(LAMBDA1 * struct + LAMBDA2 * sim)
                        candidates.append((v, u_score * DECAY + s_uv))
            if not candidates:
                break
            candidates.sort(key=lambda x: -x[1])
            next_frontier = []
            for v, score in candidates[:BEAM_WIDTH]:
                if v not in visited:
                    visited[v] = score
                    next_frontier.append(v)
            frontier = next_frontier
        return visited

    def _causal_topo_order(self, node_ids: List[str]) -> List[str]:
        sub = self.graphs["causal"].subgraph(node_ids)
        try:
            return list(nx.topological_sort(sub)) + [n for n in node_ids if n not in sub]
        except nx.NetworkXUnfeasible:
            return node_ids

    def retrieve(self, query: str) -> Tuple[str, List[str], str]:
        """Returns (linearized_context, retrieved_node_ids, intent).
        Context format follows Eq. 7: <t:timestamp> content <ref:id>, so the
        LLM has explicit provenance for every fact — 'act as an interpreter
        of evidence rather than a creative writer' (Sec 3.3, Stage 4)."""
        if not self.nodes:
            return "", [], "WHAT"
        intent = classify_intent(query)
        qvec = self._embed(query)
        anchors = _rrf_fuse([self._rank_by_similarity(qvec), self._rank_by_keyword(query), self._rank_by_recency()])
        if not anchors:
            return "", [], intent
        visited = self._traverse(anchors, qvec, intent)
        event_ids = [nid for nid in visited if nid in self.nodes]
        if not event_ids:
            return "", [], intent
        ranked = sorted(event_ids, key=lambda n: -visited[n])[:NODE_BUDGET]
        if intent == "WHY":
            ordered = self._causal_topo_order(ranked)
        elif intent == "WHEN":
            ordered = sorted(ranked, key=lambda n: self.nodes[n].created_at)
        else:
            ordered = sorted(ranked, key=lambda n: -visited[n])
        lines = [f"<t:{self.nodes[n].created_at}> {self.nodes[n].content} <ref:{n}>" for n in ordered]
        return "\n".join(lines), ordered, intent


# ── Per-workspace instance cache ────────────────────────────────────────────
_MEMORY_CACHE: Dict[str, WorkspaceMemory] = {}


def get_workspace_memory(workspace_id: str, db_path: Path,
                          encoder: Optional[Callable[[str], np.ndarray]] = None) -> WorkspaceMemory:
    if workspace_id not in _MEMORY_CACHE:
        _MEMORY_CACHE[workspace_id] = WorkspaceMemory(workspace_id, db_path, encoder)
    return _MEMORY_CACHE[workspace_id]
