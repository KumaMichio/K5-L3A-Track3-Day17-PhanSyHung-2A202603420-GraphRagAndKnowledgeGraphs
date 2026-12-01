"""Part 6 — GraphRAG: answer by walking the knowledge graph, not by ranking chunks.

    seeds     entities/symbols named in the question  +  pages BM25 likes best
    expand    breadth-first walk up to `hops`, skipping structural edges and hub nodes
    textualize  typed facts  "head -[REL]-> tail  (source; evidence)"  + best chunk per reached page

Global/community summaries (Edge et al., 2024) are a stretch goal; this is the *local* variant.

    python -m kb.graph_rag "Can I use the 3D view together with map mode?"
    python -m kb.graph_rag --related "map mode"
"""
from __future__ import annotations

import argparse
import re
from collections import Counter, deque
from functools import lru_cache

from . import llm
from .flat_rag import generate
from .graph_build import canon, load
from .retriever import get_retriever, tokenize

SKIP_RELATIONS = {"IN_SECTION", "NEXT", "MEMBER_OF"}   # structural: they connect everything to everything
HUB_DEGREE = 40                                        # do not expand *through* nodes busier than this
MAX_FACTS = 40
MAX_PAGES = 6

NON_ENTITY_TYPES = {"Page", "Section"}
FACT_RELATIONS = {"RELATED", "LINKS_TO", "MENTIONS"}
PAGE_PREFIX = "page:"


@lru_cache(maxsize=1)
def graph():
    return load()


def _label(g, n: str) -> str:
    return g.nodes[n].get("label", n)


def _page_slug(n) -> str | None:
    n = str(n)
    return n[len(PAGE_PREFIX):] if n.startswith(PAGE_PREFIX) else None


# --------------------------------------------------------------------------- seeds
def seeds(question: str, g=None, k_pages: int = 3) -> list[str]:
    """Return seed node ids for the question, most specific first, no duplicates:
      1. every Symbol / Entity node whose canonical label occurs in the question
         (match whole words; for single-word labels require length >= 4 to avoid noise),
      2. the pages of the top-`k_pages` BM25 chunks for the question ("page:<slug>").
    """
    g = g or graph()

    # 1. label matches. Group nodes by canonical label (several nodes may share one).
    by_label: dict[str, list[str]] = {}
    for n, d in g.nodes(data=True):
        if d.get("type") in NON_ENTITY_TYPES or _page_slug(n) is not None:
            continue
        lbl = canon(d.get("label", ""))
        if not lbl or (" " not in lbl and len(lbl) < 4):
            continue
        by_label.setdefault(lbl, []).append(n)

    # Longest label first, so "map mode" wins; then blank the matched span so the
    # shorter "map" can no longer match inside it.
    q = canon(question)
    entity_seeds: list[str] = []
    for lbl in sorted(by_label, key=len, reverse=True):
        pat = re.compile(r"(?<![\w.])" + re.escape(lbl) + r"(?![\w.])")
        if pat.search(q):
            entity_seeds.extend(by_label[lbl])
            q = pat.sub(lambda m: " " * len(m.group(0)), q)

    # 2. BM25 page seeds: several chunks often share a page, so over-fetch.
    page_seeds: list[str] = []
    for c in get_retriever().search(question, max(4 * k_pages, 10)):
        p = PAGE_PREFIX + c["slug"]
        if p not in page_seeds:
            page_seeds.append(p)
            if len(page_seeds) >= k_pages:
                break

    return list(dict.fromkeys(entity_seeds + page_seeds))


# --------------------------------------------------------------------------- expand
def expand(g, start: list[str], hops: int = 2) -> tuple[set[str], list[tuple]]:
    """Breadth-first walk from the seeds over edges in BOTH directions (g.out_edges and
    g.in_edges), up to `hops` steps. Ignore edges whose relation is in SKIP_RELATIONS.
    A node with total degree > HUB_DEGREE may be reached but is not expanded further
    (seeds are always expanded). Returns (visited nodes, list of traversed edges as
    (u, v, data) tuples, each edge once)."""
    seed_set = {s for s in start if s in g}
    visited: set[str] = set(seed_set)
    queue = deque((s, 0) for s in dict.fromkeys(start) if s in g)
    edges: list[tuple] = []
    seen_edges: set[tuple] = set()

    while queue:
        node, depth = queue.popleft()
        if depth >= hops:
            continue
        # hub cut-off is checked when the node is popped, not when it is reached
        if node not in seed_set and g.degree(node) > HUB_DEGREE:
            continue

        out_e = ((u, v, k, d, v) for u, v, k, d in g.out_edges(node, keys=True, data=True))
        in_e = ((u, v, k, d, u) for u, v, k, d in g.in_edges(node, keys=True, data=True))
        for gen in (out_e, in_e):
            for u, v, k, d, nb in gen:
                if d.get("relation") in SKIP_RELATIONS:
                    continue
                if (u, v, k) not in seen_edges:
                    seen_edges.add((u, v, k))
                    edges.append((u, v, d))
                if nb not in visited:
                    visited.add(nb)
                    queue.append((nb, depth + 1))

    return visited, edges


# --------------------------------------------------------------------------- textualize
def _edge_score(d: dict, question_tokens: set[str], g, u, v) -> float:
    """Prefer semantic (llm) edges and edges whose endpoints share words with the question."""
    words = set(tokenize(_label(g, u) + " " + _label(g, v)))
    return {"llm": 3.0, "derived": 1.0}.get(d.get("layer"), 0.5) + len(words & question_tokens)


def textualize(g, question: str, nodes: set[str], edges: list[tuple]) -> tuple[str, list[str]]:
    """Turn the subgraph into LLM context. Returns (context text, page slugs used).

    * Facts: keep llm-layer and RELATED/LINKS_TO/MENTIONS edges, rank them with _edge_score,
      keep the top MAX_FACTS, one line each:
          Chart.layout -[REQUIRES]-> chart.load   [graph-nexus-api-chart-layout] "evidence..."
      (llm edges carry an evidence quote; other edges just the source slug).
    * Passages: for the reached pages (page:<slug> nodes), rank them by how many kept facts
      cite them, keep MAX_PAGES, and add the best BM25 chunk *from that page* for the question.
      Format passages as "[slug] text" so generate() can cite them.
    """
    # ---- facts
    qt = set(tokenize(question))
    kept = [(u, v, d) for u, v, d in edges
            if d.get("layer") == "llm" or d.get("relation") in FACT_RELATIONS]
    kept.sort(key=lambda e: _edge_score(e[2], qt, g, e[0], e[1]), reverse=True)
    kept = kept[:MAX_FACTS]

    fact_lines = []
    cites: Counter = Counter()
    for u, v, d in kept:
        src = d.get("source", "") or ""
        line = f"{_label(g, u)} -[{d.get('relation', '?')}]-> {_label(g, v)}"
        if src:
            line += f"   [{src}]"
        if d.get("evidence"):
            line += f' "{d["evidence"]}"'
        fact_lines.append(line)

        cited = {src} if src else set()
        cited |= {s for s in (_page_slug(u), _page_slug(v)) if s}
        cites.update(cited)

    # ---- pages: most-cited first, topped up with other reached page nodes
    slugs = [s for s, _ in cites.most_common(MAX_PAGES)]
    if len(slugs) < MAX_PAGES:
        for n in sorted(nodes, key=str):
            s = _page_slug(n)
            if s and s not in slugs:
                slugs.append(s)
                if len(slugs) >= MAX_PAGES:
                    break

    # ---- one passage per page: best-ranked BM25 chunk from that page
    retriever = get_retriever()
    best: dict[str, dict] = {}
    wanted = set(slugs)
    for c in retriever.search(question, 200):
        if c["slug"] in wanted and c["slug"] not in best:
            best[c["slug"]] = c
    for c in getattr(retriever, "chunks", []):
        if c["slug"] in wanted and c["slug"] not in best:
            best[c["slug"]] = c

    passages = [f"[{s}] {best[s]['text']}" for s in slugs if s in best]
    used = [s for s in slugs if s in best]

    context = "Facts:\n" + ("\n".join(fact_lines) or "(none)") + \
              "\n\nPassages:\n" + "\n\n".join(passages)
    return context, used


# --------------------------------------------------------------------------- answer
def answer(question: str, hops: int = 2, hybrid: bool = False) -> dict:
    """GraphRAG answer. hybrid=True also appends the flat-RAG top-4 chunks (graph + text)."""
    g = graph()
    start = seeds(question, g)
    nodes, edges = expand(g, start, hops)
    context, pages = textualize(g, question, nodes, edges)
    if hybrid:
        extra = [c for c in get_retriever().search(question, 4) if c["slug"] not in pages]
        context += "\n\n" + "\n\n".join(f"[{c['slug']}] {c['text']}" for c in extra)
        pages += list(dict.fromkeys(c["slug"] for c in extra))
    return {"answer": generate(question, context), "pages": pages, "seeds": start[:10],
            "subgraph": {"nodes": len(nodes), "edges": len(edges)},
            "context_tokens": llm.approx_tokens(context)}


def related(entity: str, g=None) -> list[str]:
    """Every semantic (llm-layer) edge touching an entity, for exploration in class."""
    g = g or graph()
    key = canon(entity)
    nodes = [n for n, d in g.nodes(data=True) if canon(d.get("label", "")) == key]
    out = []
    for n in nodes:
        for u, v, d in list(g.out_edges(n, data=True)) + list(g.in_edges(n, data=True)):
            if d.get("layer") == "llm":
                out.append(f"{_label(g, u)} -[{d['relation']}]-> {_label(g, v)}  [{d['source']}]")
    return sorted(set(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--related")
    ap.add_argument("--hybrid", action="store_true")
    args = ap.parse_args()
    if args.related:
        print("\n".join(related(args.related)) or "(no semantic edges: did you build with the LLM layer?)")
    else:
        q = " ".join(args.question) or "Can I use the 3D view together with map mode?"
        out = answer(q, hybrid=args.hybrid)
        print(out["answer"], "\n\npages:", ", ".join(out["pages"]))
        print("seeds:", out["seeds"], "| subgraph:", out["subgraph"])
