"""Part 5 — Build a knowledge graph in three layers.

  (a) deterministic  free, exact, from crawl metadata (no LLM):
        Page -IN_SECTION-> Section        Page -NEXT-> Page        Page -LINKS_TO-> Page
        Page -MENTIONS-> Symbol           Symbol -MEMBER_OF-> Object (Chart.load -> Chart)
  (b) llm            ontology-constrained triple extraction, one call per page (strong model):
        only ENTITY_TYPES and RELATIONS below are accepted; every triple must carry an evidence
        quote that really occurs in the page (cheap anti-hallucination check)
  (c) derived        computed from (a)+(b): Entity -MENTIONED_IN-> Page, Page -RELATED-> Page
  (stretch) similar  Entity -SIMILAR_TO-> Entity of the same type that co-occur on the same pages

    python -m kb.graph_build --no-llm      # layer (a) only, instant
    python -m kb.graph_build               # all layers (~110 strong calls, cached)

Outputs: out/graph.json (node-link), out/graph.graphml (Gephi/yEd), out/triples.jsonl.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict

import networkx as nx

from . import config, llm
from .crawl import load_pages

ENTITY_TYPES = ["Feature", "Method", "Option", "Event", "Library", "Mode", "Component", "Value"]
RELATIONS = {
    "REQUIRES": "X needs Y to work (dependency, prerequisite, call order)",
    "CONFIGURED_BY": "X is controlled or enabled by option/method Y",
    "DEFAULT_IS": "the default value or behaviour of X is Y",
    "ALTERNATIVE_TO": "Y can be used instead of X",
    "REPLACED_BY": "X was removed or deprecated and Y replaces it",
    "INCOMPATIBLE_WITH": "X does not work together with Y, or is ignored while Y is active",
    "IGNORES": "X does not take Y into account",
    "PART_OF": "X is a sub-feature or component of Y",
}
TRIPLE_FILE = config.OUT / "triples.jsonl"
EXTRACTION_STATS = Counter()
EXTRACT_SYSTEM = f"""You extract a knowledge graph from one page of the Graph Nexus JavaScript SDK docs.
Allowed entity types: {", ".join(ENTITY_TYPES)}.
Allowed relations (use ONLY these):
{chr(10).join(f"- {r}: {d}" for r, d in RELATIONS.items())}
Reply with a JSON array and nothing else. Each item:
{{"head": "...", "head_type": "...", "relation": "...", "tail": "...", "tail_type": "...",
  "evidence": "<verbatim quote from the page, at most 25 words>"}}
Rules: at most 12 triples, most important first. Use canonical names: API calls as written in the
docs without parentheses (chart.layout, GraphNexus.mode), options by name (selfLinks), features by
their page name (map mode, 3D view, PDF export). Skip anything not stated on the page."""


# -------------------------------------------------------------------- helpers
def canon(name: str) -> str:
    """Normalise an entity name to a node id: 'Chart.layout()' -> 'chart.layout'."""
    name = re.sub(r"[`'\"]", "", name).strip()
    name = re.sub(r"\(.*?\)$", "", name).strip()
    return re.sub(r"\s+", " ", name).lower()


def evidence_ok(evidence: str, page_text: str, min_overlap: float = 0.7) -> bool:
    """True if the quote really comes from the page: exact substring (whitespace/case-insensitive)
    or at least `min_overlap` of its words appear in the page."""
    norm = lambda s: re.sub(r"\s+", " ", s.lower()).strip()
    ev, page = norm(evidence), norm(page_text)
    if len(ev) < 8:
        return False
    if ev in page:
        return True
    words = re.findall(r"[a-z0-9.]+", ev)
    page_words = set(re.findall(r"[a-z0-9.]+", page))
    return bool(words) and sum(w in page_words for w in words) / len(words) >= min_overlap


# ------------------------------------------------------------------ (a) layer
def deterministic_layer(g: nx.MultiDiGraph, pages: list[dict]) -> None:
    """Add Page, Section, Symbol and Object nodes and the five deterministic edge types.

    Node ids: "page:<slug>", "section:<name>", "sym:<Chart.load>", "obj:<Chart>".
    Node attributes: type (Page/Section/Symbol/Object), label; pages also get title and section.
    Edge attributes: relation, layer="deterministic", source=<page slug or "api">.
    Only add NEXT / LINKS_TO edges to pages that exist in `pages`.
    """
    page_slugs = {page["slug"] for page in pages}
    added_memberships = set()

    for page in pages:
        slug = page["slug"]
        page_id = f"page:{slug}"

        title = page.get("title", slug)
        section = page.get("section", "")

        # Page node.
        g.add_node(
            page_id,
            type="Page",
            label=title,
            title=title,
            section=section
        )

        # Section node and IN_SECTION edge.
        section_id = f"section:{section}"

        g.add_node(
            section_id,
            type="Section",
            label=section
        )

        g.add_edge(
            page_id,
            section_id,
            relation="IN_SECTION",
            layer="deterministic",
            source=slug
        )

        # NEXT edge: only if the target page exists.
        next_slug = page.get("next")

        if next_slug and next_slug in page_slugs:
            g.add_edge(
                page_id,
                f"page:{next_slug}",
                relation="NEXT",
                layer="deterministic",
                source=slug
            )

        # LINKS_TO edges: ignore links to pages that do not exist.
        for linked_slug in page.get("links", []):
            if linked_slug in page_slugs:
                g.add_edge(
                    page_id,
                    f"page:{linked_slug}",
                    relation="LINKS_TO",
                    layer="deterministic",
                    source=slug
                )

        # Symbol nodes and MENTIONS edges.
        for symbol in page.get("symbols", []):
            if not isinstance(symbol, str) or not symbol.strip():
                continue

            symbol = symbol.strip()
            symbol_id = f"sym:{symbol}"

            g.add_node(
                symbol_id,
                type="Symbol",
                label=symbol
            )

            g.add_edge(
                page_id,
                symbol_id,
                relation="MENTIONS",
                layer="deterministic",
                source=slug
            )

            # Create Object and MEMBER_OF only for dotted symbols.
            # Example: Chart.load -> Object Chart.
            if "." in symbol:
                object_name = symbol.split(".", 1)[0].strip()

                if object_name:
                    object_id = f"obj:{object_name}"

                    g.add_node(
                        object_id,
                        type="Object",
                        label=object_name
                    )

                    # One MEMBER_OF edge per symbol.
                    if symbol_id not in added_memberships:
                        g.add_edge(
                            symbol_id,
                            object_id,
                            relation="MEMBER_OF",
                            layer="deterministic",
                            source="api"
                        )
                        added_memberships.add(symbol_id)

# ------------------------------------------------------------------ (b) layer
def extract_triples(page: dict) -> list[dict]:
    """Call the strong model with EXTRACT_SYSTEM on one page and return only VALID triples:
    relation in RELATIONS, non-empty head/tail, evidence_ok(...) True. Unknown types become
    "Feature". Add "source": page slug to every triple."""
    slug = page["slug"]
    title = page.get("title", slug)
    markdown = page.get("markdown", "")[:10000]

    prompt = f"""Extract factual knowledge graph triples from this documentation page.

Title: {title}
Slug: {slug}

Markdown:
{markdown}

Return a JSON array containing at most 12 triples.

Each triple must have this structure:
{{
    "head": "entity name",
    "head_type": "entity type",
    "relation": "RELATION",
    "tail": "entity name",
    "tail_type": "entity type",
    "evidence": "exact supporting quote from the Markdown"
}}

Allowed entity types:
{", ".join(ENTITY_TYPES)}

Allowed relations:
{json.dumps(RELATIONS, indent=2)}

Rules:
- Only extract facts explicitly supported by the Markdown.
- Use canonical API and library names where possible.
- Evidence must be a direct quote from the supplied Markdown.
- Keep evidence concise, preferably under 25 words.
- Do not invent relationships or entities.
- Return only the JSON array.
"""

    def parse_and_validate(response: str) -> tuple[list[dict], Counter]:
        """Parse the LLM response and reject invalid triples."""

        result = llm.parse_json(response, default=[])

        counts = Counter({
            "wrong_relation": 0,
            "bad_evidence": 0,
            "bad_fields": 0,
            "parse_error": 0,
            "wrong_type": 0
        })

        if not isinstance(result, list):
            counts["parse_error"] += 1
            return [], counts

        valid = []

        for item in result:
            if not isinstance(item, dict):
                counts["bad_fields"] += 1
                continue

            # Validate relation.
            relation = item.get("relation")

            if not isinstance(relation, str) or relation not in RELATIONS:
                counts["wrong_relation"] += 1
                continue

            # Validate entity names.
            head = item.get("head")
            tail = item.get("tail")

            if (
                not isinstance(head, str)
                or not head.strip()
                or not isinstance(tail, str)
                or not tail.strip()
            ):
                counts["bad_fields"] += 1
                continue

            # Validate evidence against the supplied Markdown.
            evidence = item.get("evidence")

            if not isinstance(evidence, str) or not evidence_ok(evidence, markdown):
                counts["bad_evidence"] += 1
                continue

            # Reject triples with invalid entity types.
            head_type = item.get("head_type")
            tail_type = item.get("tail_type")

            if head_type not in ENTITY_TYPES or tail_type not in ENTITY_TYPES:
                counts["wrong_type"] += 1
                continue

            valid.append({
                "head": head.strip(),
                "head_type": head_type,
                "relation": relation,
                "tail": tail.strip(),
                "tail_type": tail_type,
                "evidence": evidence.strip(),
                "source": slug,
            })

        return valid, counts

    # First extraction attempt.
    response = llm.chat(
        prompt,
        system=EXTRACT_SYSTEM,
        tier="strong",
        max_tokens=1500,
    )

    triples, counts = parse_and_validate(response)

    # Preserve the rejection counts from the first attempt.
    total_counts = Counter(counts)

    # Retry once if no valid triples were extracted.
    if not triples:
        retry_prompt = prompt + """

IMPORTANT:
Your previous response did not produce any valid triples.

Please carefully check:
- Every relation must belong to the allowed relation list.
- Head and tail must be non-empty entity names.
- Evidence must be directly supported by the supplied Markdown.
- Entity types must use the allowed entity types.

Return a valid JSON array. If no factual relationships exist,
return an empty JSON array.
"""

        retry_response = llm.chat(
            retry_prompt,
            system=EXTRACT_SYSTEM,
            tier="strong",
            max_tokens=1500,
        )

        retry_triples, retry_counts = parse_and_validate(retry_response)

        # Accumulate rejection counts from both attempts.
        total_counts.update(retry_counts)

        triples = retry_triples

    # Update module-level statistics.
    EXTRACTION_STATS.update(total_counts)
    EXTRACTION_STATS["accepted"] += len(triples)

    # Report validation statistics for this page.
    rejected = sum(total_counts.values())

    if rejected or not triples:
        print(
            f" triple validation [{slug}]: "
            f"accepted={len(triples)}, "
            f"wrong_relation={total_counts['wrong_relation']}, "
            f"bad_evidence={total_counts['bad_evidence']}, "
            f"bad_fields={total_counts['bad_fields']}, "
            f"wrong_type={total_counts['wrong_type']}, "
            f"parse_error={total_counts['parse_error']}"
        )

    return triples

def llm_layer(g: nx.MultiDiGraph, pages: list[dict]) -> list[dict]:
    cached: dict[str, list] = {}
    if TRIPLE_FILE.exists():
        for line in TRIPLE_FILE.read_text().splitlines():
            row = json.loads(line)
            cached.setdefault(row["source"], []).append(row)
        done = set(json.loads((config.OUT / "triples_done.json").read_text())) \
            if (config.OUT / "triples_done.json").exists() else set(cached)
    else:
        done = set()
    todo = [p for p in pages if p["slug"] not in done]
    if todo:
        print(f"  extracting triples from {len(todo)} pages with {config.WORKERS} workers ...")
        with TRIPLE_FILE.open("a") as f:
            for page, triples in zip(todo, llm.imap(extract_triples, todo)):
                cached[page["slug"]] = triples
                done.add(page["slug"])
                for t in triples:
                    f.write(json.dumps(t, ensure_ascii=False) + "\n")
        (config.OUT / "triples_done.json").write_text(json.dumps(sorted(done)))
    symbols = {canon(d["label"]): n for n, d in g.nodes(data=True) if d.get("type") == "Symbol"}
    triples = [t for p in pages for t in cached.get(p["slug"], [])]
    for t in triples:
        ids = []
        for name, typ in ((t["head"], t["head_type"]), (t["tail"], t["tail_type"])):
            key = canon(name)
            node = symbols.get(key) or f"ent:{key}"     # reuse the API symbol node when names match
            if node not in g:
                g.add_node(node, type=typ, label=name)
            ids.append(node)
        g.add_edge(ids[0], ids[1], relation=t["relation"], layer="llm", source=t["source"], evidence=t["evidence"])
    return triples


# ------------------------------------------------------------------ (c) layer
def derived_layer(g: nx.MultiDiGraph, min_shared: int = 2) -> None:
    """Add computed edges:
      * Entity -MENTIONED_IN-> Page for every llm-layer edge (both endpoints -> page:<source>),
        once per (entity, page) pair.
      * Page -RELATED-> Page (both directions) when two pages share >= min_shared Symbol/Entity
        neighbours; attribute weight = number shared.
    Use layer="derived".
    """
    mentioned_pairs = set()

    llm_edges = [
        (u, v, data)
        for u, v, data in g.edges(data=True)
        if data.get("layer") == "llm"
    ]

    for head, tail, data in llm_edges:
        source_slug = data.get("source")

        if not source_slug:
            continue

        page_id = f"page:{source_slug}"

        # Do not create edges to pages that are not in the graph.
        if page_id not in g:
            continue

        for entity in (head, tail):
            pair = (entity, page_id)

            # Add each entity-page relationship only once.
            if pair in mentioned_pairs:
                continue

            g.add_edge(
                entity,
                page_id,
                relation="MENTIONED_IN",
                layer="derived",
                source=source_slug,
            )

            mentioned_pairs.add(pair)

    # ---------------------------------------------------------
    # 2. Build the concept set for each page.
    # ---------------------------------------------------------
    page_concepts = {}

    page_nodes = [
        node
        for node, data in g.nodes(data=True)
        if data.get("type") == "Page"
    ]

    for page_id in page_nodes:
        concepts = set()

        # Concepts from deterministic MENTIONS edges:
        # page -> symbol.
        for _, target, data in g.out_edges(page_id, data=True):
            if (
                data.get("relation") == "MENTIONS"
                and data.get("layer") == "deterministic"
            ):
                concepts.add(target)

        # Concepts from derived MENTIONED_IN edges:
        # entity -> page.
        for source, _, data in g.in_edges(page_id, data=True):
            if (
                data.get("relation") == "MENTIONED_IN"
                and data.get("layer") == "derived"
            ):
                concepts.add(source)


        page_concepts[page_id] = concepts

    # ---------------------------------------------------------
    # 3. RELATED: connect pages sharing enough concepts.
    # ---------------------------------------------------------

    page_ids = sorted(page_concepts)

    for i, page_a in enumerate(page_ids):
        for page_b in page_ids[i + 1:]:
            shared = page_concepts[page_a] & page_concepts[page_b]
            weight = len(shared)

            if weight < min_shared:
                continue

            # Add RELATED in both directions.
            g.add_edge(
                page_a,
                page_b,
                relation="RELATED",
                layer="derived",
                weight=weight,
                source="derived",
            )

            g.add_edge(
                page_b,
                page_a,
                relation="RELATED",
                layer="derived",
                weight=weight,
                source="derived",
            )

# --------------------------------------------------------- stretch: similar layer
def similar_layer(g: nx.MultiDiGraph, min_jaccard: float = 0.5, min_pages: int = 3) -> int:
    """Stretch goal (not graded by tests): Entity -SIMILAR_TO-> Entity, both directions.

    Two Symbol/Entity nodes of the SAME type are similar when they appear on overlapping sets of
    pages: Jaccard(pages(a), pages(b)) >= min_jaccard, and each appears on >= min_pages pages.
    pages(x) = sources of MENTIONS edges into x  ∪  targets of MENTIONED_IN edges out of x.
    Edge attributes: relation="SIMILAR_TO", layer="similar", weight=round(jaccard, 2), source="similar".
    Returns the number of similar pairs (each pair adds two edges).
    Only runs with `python -m kb.graph_build --similar`, so the default graph stays unchanged.
    """
    # Part 5 — TODO: (stretch) Jaccard of the page sets of same-type concepts
    raise NotImplementedError("TODO(Part 5): (stretch) Jaccard of the page sets of same-type concepts")


# ------------------------------------------------------------------- build
def build(use_llm: bool = True, limit: int | None = None,
          similar: bool = False) -> tuple[nx.MultiDiGraph, dict]:
    pages = load_pages()[:limit] if limit else load_pages()
    g = nx.MultiDiGraph()
    llm.reset_usage()
    deterministic_layer(g, pages)
    if use_llm:
        llm_layer(g, pages)
    derived_layer(g)
    if similar:
        similar_layer(g)
    u = llm.reset_usage()
    save(g)
    stats = {"nodes": g.number_of_nodes(), "edges": g.number_of_edges(),
             "node_types": dict(Counter(d.get("type") for _, d in g.nodes(data=True)).most_common()),
             "relations": dict(Counter(d["relation"] for *_, d in g.edges(data=True)).most_common()),
             "calls": u.calls, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "llm_seconds": round(u.seconds, 1), "cost_usd": round(u.cost_usd(), 4)}
    if use_llm and not limit:
        from .compile_wiki import _save_index_cost
        if not u.calls:                     # every triple came from out/triples.jsonl: keep the cost that
            prev = _load_index_costs().get("graph", {})          # was paid when they were extracted
            stats.update({k: prev[k] for k in ("calls", "input_tokens", "output_tokens", "llm_seconds", "cost_usd")
                          if k in prev})
        _save_index_cost("graph", stats)
    if limit:
        print(f"  WARNING: out/graph.json now holds only {len(pages)} pages (smoke test, cost not recorded). "
              "Run `python -m kb.graph_build` without --limit before graph_rag or the benchmark.")
    return g, stats


def _load_index_costs() -> dict:
    path = config.OUT / "index_costs.json"
    return json.loads(path.read_text()) if path.exists() else {}


# node-link JSON names the edge endpoints "source"/"target" by default, which would overwrite the
# edge attribute source=<page slug> on save and drop it on load. Store the endpoints under other keys.
_ENDPOINTS = {"source": "from", "target": "to"}


def save(g: nx.MultiDiGraph) -> None:
    data = nx.node_link_data(g, edges="edges", **_ENDPOINTS)
    (config.OUT / "graph.json").write_text(json.dumps(data, ensure_ascii=False))
    flat = nx.MultiDiGraph()
    for n, d in g.nodes(data=True):
        flat.add_node(n, **{k: str(v) for k, v in d.items()})
    for u, v, d in g.edges(data=True):
        flat.add_edge(u, v, **{k: str(v_) for k, v_ in d.items()})
    nx.write_graphml(flat, config.OUT / "graph.graphml")


def load() -> nx.MultiDiGraph:
    path = config.OUT / "graph.json"
    if not path.exists():
        raise SystemExit("out/graph.json missing: run `python -m kb.graph_build` first")
    data = json.loads(path.read_text())
    if data["edges"] and "from" not in data["edges"][0]:
        raise SystemExit("out/graph.json uses the old format, which lost each edge's source page: rerun "
                         "`python -m kb.graph_build` (extracted triples are cached, so no new LLM calls)")
    return nx.node_link_graph(data, directed=True, multigraph=True, edges="edges", **_ENDPOINTS)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="deterministic + derived layers only")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--similar", action="store_true", help="stretch: add SIMILAR_TO edges")
    args = ap.parse_args()
    _, stats = build(use_llm=not args.no_llm, limit=args.limit, similar=args.similar)
    print(json.dumps(stats, indent=2))

