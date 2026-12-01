"""Part 4 — Enrichment + compiled wiki ("LLM wiki", Karpathy 2026).

RAG re-discovers knowledge at every question. A compiled wiki does the reading ONCE:

  1. enrich   - per page: summary, topic tags (closed vocabulary), atomic facts      (fast model)
  2. dedup    - detect near-duplicate pages (Timeline JS vs Timeline React) by shingles (no LLM)
  3. compile  - per topic: one article from the member pages' facts PLUS related facts from
                other pages, with a "Conflicts" section when sources disagree        (strong model)
  4. lint     - collect every conflict into data/wiki/_lint.md; write data/wiki/index.md

    python -m kb.compile_wiki              # build data/wiki/ (~110 fast + ~25 strong calls)
    python -m kb.compile_wiki --ask "Does PDF export need a third-party library?"
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from functools import lru_cache

from . import config, llm
from .chunking import heading_chunks
from .crawl import load_pages
from .flat_rag import generate
from .retriever import BM25, Retriever, tokenize

# Closed topic vocabulary: a fixed list keeps tagging consistent across 110 pages.
TOPICS = {
    "getting-started": "installing and importing Nexus, chart basics, architecture, first chart",
    "frameworks": "using Nexus with React, Angular, Vue, plain JavaScript; component references",
    "build-typescript": "Webpack, Rollup, TypeScript declarations, UMD and ESM bundles",
    "versions-upgrading": "upgrading, release cadence, deprecation process, alpha and beta features",
    "dependencies-security": "third-party libraries, runtime dependencies, security, obfuscation",
    "data-loading": "loading and merging data, serialize, data format, Neo4j",
    "layouts": "chart.layout, organic/sequential/radial layouts, arrangements",
    "combos": "combos, opening and closing combos, arrangements inside combos",
    "styling-fonts": "node, link and combo styling, fonts, font icons, right-to-left text",
    "events-interaction": "events, handlers, user interaction",
    "rendering-performance": "WebGL and canvas rendering, performance, resizing",
    "map-mode": "map mode, Leaflet, geographic positions",
    "3d-view": "3D view, camera, perspective",
    "export": "chart.export, PDF, PNG, JPEG and SVG export, image formats, CORS",
    "graph-analysis": "graph engine, centrality measures, neighbours, self links",
    "aggregate-links": "link aggregation, aggregate links API",
    "time": "time bar, time zones, handling time",
    "timeline-component": "Nexus Timeline essentials, entities, markers, heatmap, scales, time series, data, events",
    "timeline-migration": "migrating to Timeline 2.0, removed and replaced APIs",
    "accessibility": "accessibility, keyboard, screen readers",
    "troubleshooting": "troubleshooting, coding and testing tips, asynchronous JavaScript",
    "examples": "example applications and demos",
}

NOTES_SYSTEM = """You index one documentation page of the Graph Nexus JavaScript SDK.
Reply with one JSON object and nothing else:
{"summary": "<one sentence, at most 30 words>",
 "topics": ["<1 to 3 topic ids from the list>"],
 "facts": ["<atomic fact>", ...]}
Facts: at most 10, each one self-contained sentence that names its subject (write "PDF export needs no
dependency", not "It needs none"). Keep exact API names, option names, defaults, version numbers,
limitations and requirements. Copy claims faithfully even if they look wrong."""

COMPILE_SYSTEM = """You maintain a compiled wiki about the Graph Nexus JavaScript SDK.
Write one markdown article for the given topic, using ONLY the facts provided. Every bullet ends with
its source slug(s) in square brackets, e.g. [graph-nexus-features-pdf-export].
Structure:
# <Topic title>
<2-3 sentence overview>
## Key facts
- ...
## How to
- <short procedural notes, if the facts support any>
## Conflicts and caveats
- Compare facts from DIFFERENT pages. If two sources disagree (e.g. one says "no dependency", another
  says a library is required), write "CONFLICT: <claim A> [slug-a] vs <claim B> [slug-b]".
- Write "None found." if nothing disagrees.
## Related topics
- <topic ids>"""

NOTES_FILE = config.OUT / "page_notes.json"


# ------------------------------------------------------------------- 1. enrich
def page_notes(page: dict) -> dict:
    """Summary, topics (filtered to TOPICS, default ['examples'] for example pages else
    ['getting-started']) and facts (list of str) for one page. Use the fast tier.
    Send the page as 'Title / slug / section / markdown (first ~6000 chars)' plus the topic list."""
    topic_list = "\n".join(
        f"- {topic_id}: {description}"
        for topic_id, description in TOPICS.items()
    )

    prompt = f"""
Analyze the following Graph Nexus documentation page.

Title:
{page.get("title", "")}

Slug:
{page.get("slug", "")}

Section:
{page.get("section", "")}

Markdown:
{page.get("markdown", "")[:6000]}

Available topic IDs and descriptions:
{topic_list}

Return a JSON object with exactly these fields:
{{
    "summary": "One sentence summarizing the page, at most 30 words.",
    "topics": ["one to three valid topic IDs"],
    "facts": ["atomic, self-contained factual statements"]
}}

Rules:
- Select only topic IDs from the available list.
- Select at most 3 relevant topics.
- Extract up to 10 important facts.
- Each fact must be a self-contained sentence that names its subject.
- Preserve exact API names, option names, defaults, version numbers,
  limitations, and requirements.
- Do not infer information that is not explicitly stated.
- Keep claims faithful to the source, even if they look inconsistent.
- Return valid JSON only.
"""

    def parse_notes(text: str) -> dict:
        result = llm.parse_json(text, default={})

        if not isinstance(result, dict):
            return {}

        raw_facts = result.get("facts", [])
        if not isinstance(raw_facts, list):
            raw_facts = []

        facts = [
            fact.strip()
            for fact in raw_facts
            if isinstance(fact, str) and fact.strip()
        ][:10]

        return {
            "summary": result.get("summary", ""),
            "topics": result.get("topics", []),
            "facts": facts,
        }

    # First attempt.
    response = llm.chat(
        prompt,
        system=NOTES_SYSTEM,
        tier="fast",
        max_tokens=1000
    )

    notes = parse_notes(response)

    # Retry once if no usable facts were extracted.
    if not notes.get("facts"):
        retry_prompt = prompt + """

IMPORTANT: Your previous reply was not valid JSON or did not contain
any usable facts.

Try again carefully.
Return ONLY one valid JSON object.
The "facts" field MUST contain at least one non-empty factual string
supported by the documentation.
Do not return an empty facts list unless the page genuinely contains
no factual information.
"""

        retry_response = llm.chat(
            retry_prompt,
            system=NOTES_SYSTEM,
            tier="fast",
            max_tokens=1000
        )

        notes = parse_notes(retry_response)

        if not notes.get("facts"):
            print(
                f"  WARNING: page_notes failed after retry "
                f"for {page.get('slug', '<unknown>')}"
            )

    # Validate topics.
    raw_topics = notes.get("topics", [])

    if not isinstance(raw_topics, list):
        raw_topics = []

    topics = []
    for topic in raw_topics:
        if isinstance(topic, str) and topic in TOPICS and topic not in topics:
            topics.append(topic)

        if len(topics) >= 3:
            break

    if not topics:
        if page.get("section") == "examples":
            topics = ["examples"]
        else:
            topics = ["getting-started"]

    # Normalize summary.
    summary = notes.get("summary", "")
    summary = str(summary).strip() if summary is not None else ""

    return {
        "summary": summary,
        "topics": topics,
        "facts": notes.get("facts", [])
    }

def enrich(pages: list[dict]) -> dict[str, dict]:
    cached = json.loads(NOTES_FILE.read_text()) if NOTES_FILE.exists() else {}
    todo = [p for p in pages if p["slug"] not in cached]
    if todo:
        print(f"  enriching {len(todo)} pages with {config.WORKERS} workers ...")
        for page, notes in zip(todo, llm.pmap(page_notes, todo)):
            cached[page["slug"]] = notes
        NOTES_FILE.write_text(json.dumps(cached, indent=1, ensure_ascii=False))
    return {p["slug"]: cached[p["slug"]] for p in pages}


# -------------------------------------------------------------------- 2. dedup
def shingles(text: str, n: int = 5) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {" ".join(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def find_near_duplicates(pages: list[dict], threshold: float = 0.5) -> dict[str, str]:
    """Map each duplicate slug -> its canonical slug.

    Two pages are near-duplicates when the Jaccard similarity of their 5-word shingles is
    >= threshold. The canonical page of a pair is the one whose slug sorts first
    (so timeline-js-* wins over timeline-react-*). Compare only pages from different sections
    to keep it fast. Never map a canonical page to something else.
    """
    page_shingles = {
        page["slug"]: shingles(page.get("markdown", ""))
        for page in pages
    }

    # Keep section information for pair filtering.
    page_sections = {
        page["slug"]: page.get("section", "")
        for page in pages
    }

    # Sorting guarantees that the first slug is the canonical candidate.
    slugs = sorted(page_shingles.keys())

    duplicates = {}

    for i, slug_a in enumerate(slugs):
        # A duplicate must never become a canonical page.
        if slug_a in duplicates:
            continue

        set_a = page_shingles[slug_a]

        for slug_b in slugs[i + 1:]:
            # Only compare pages from different sections.
            if page_sections[slug_a] == page_sections[slug_b]:
                continue

            # Never map an existing canonical page to another page.
            if slug_b in duplicates:
                continue

            canonical_slugs = set(duplicates.values())
            if slug_b in canonical_slugs:
                continue

            set_b = page_shingles[slug_b]

            union = set_a | set_b

            # Avoid division by zero for empty shingle sets.
            if not union:
                continue

            similarity = len(set_a & set_b) / len(union)

            if similarity >= threshold:
                # slug_a sorts before slug_b, so slug_a is canonical.
                duplicates[slug_b] = slug_a

    return duplicates

# ------------------------------------------------------------------ 3. compile
def compile_topic(topic: str, member_facts: list[tuple[str, str]], related_facts: list[tuple[str, str]],
                  duplicates: list[tuple[str, str]]) -> str:
    """Return the markdown article for one topic (strong tier, COMPILE_SYSTEM).

    member_facts / related_facts: [(slug, fact)]. Related facts come from pages NOT tagged with this
    topic; they are what lets the compiler notice cross-page conflicts. duplicates: [(dup, canonical)].
    """
    if topic not in TOPICS:
        raise ValueError(f"Unknown topic: {topic}")

    def format_facts(facts: list[tuple[str, str]]) -> str:
        if not facts:
            return "No facts available."

        return "\n".join(
            f"- [{slug}] {fact}"
            for slug, fact in facts
        )

    member_block = format_facts(member_facts)
    related_block = format_facts(related_facts)

    duplicate_block = "No near-duplicate pages identified."

    if duplicates:
        duplicate_block = "\n".join(
            f"- [{dup}] is a near-copy of [{canonical}]. "
            f"Do not treat these pages as independent confirmation."
            for dup, canonical in duplicates
        )

    prompt = f"""
Compile a documentation wiki article for the following topic.

Topic ID:
{topic}

Topic description:
{TOPICS[topic]}

Facts from pages on this topic:
{member_block}

Related facts from other pages (check them for conflicts):
{related_block}

Near-duplicate page information:
{duplicate_block}

Instructions:
- Use ONLY the facts provided above.
- Do not invent APIs, requirements, defaults, examples, or behavior.
- Preserve exact technical names and details.
- Every bullet point must end with its source slug in square brackets.
- When multiple sources support a statement, include their source slugs.
- Do not treat near-duplicate pages as independent confirmation.
- Compare facts from different pages and identify genuine contradictions.
- Do not report a conflict when the statements can reasonably both be true.
- If sources disagree, preserve both claims in the Conflicts and caveats section.
- Every CONFLICT line must use this format:
  CONFLICT: <claim A> [slug-a] vs <claim B> [slug-b]
- If there are no conflicts, write "None found."
- Keep the article concise, structured, and useful for developers.

Use this exact Markdown structure:

# <Topic title>

<2-3 sentence overview>

## Key facts
- ...

## How to
- <short procedural notes, if supported by the facts>

## Conflicts and caveats
- <conflicts or None found.>

## Related topics
- <related topic IDs supported by the provided facts>
"""

    text = llm.chat(
        prompt,
        system=COMPILE_SYSTEM,
        tier="strong",
        max_tokens=2000
    )

    return str(text).strip()

def build(limit: int | None = None) -> dict:
    pages = load_pages()[:limit] if limit else load_pages()
    llm.reset_usage()
    notes = enrich(pages)
    dup = find_near_duplicates(pages)
    print(f"  {len(dup)} near-duplicate pages (e.g. {next(iter(dup.items()), None)})")

    # all facts, searchable, for cross-topic lookups
    all_facts = [(slug, f) for slug, n in notes.items() if slug not in dup for f in n["facts"]]
    fact_index = BM25([tokenize(f) for _, f in all_facts])

    by_topic: dict[str, list[str]] = defaultdict(list)
    for slug, n in notes.items():
        for t in n["topics"]:
            by_topic[t].append(slug)

    jobs = []
    for topic, slugs in sorted(by_topic.items()):
        members = [(s, f) for s in slugs if s not in dup for f in notes[s]["facts"]]
        query = tokenize(TOPICS[topic] + " " + " ".join(f for _, f in members)[:1500])
        related = [all_facts[i] for i, _ in fact_index.top(query, 40) if all_facts[i][0] not in slugs][:15]
        dups = [(d, c) for d, c in dup.items() if d in slugs or c in slugs]
        jobs.append((topic, members, related, dups))
    print(f"  compiling {len(jobs)} topic articles ...")
    articles = llm.pmap(lambda job: compile_topic(*job), jobs)

    for old in config.WIKI_DIR.glob("*.md"):
        old.unlink()
    lint = []
    for (topic, *_), text in zip(jobs, articles):
        (config.WIKI_DIR / f"{topic}.md").write_text(text + "\n", encoding="utf-8")
        lint += [f"- **{topic}**: {line.lstrip('- ').strip()}" for line in text.splitlines()
                 if "CONFLICT" in line.upper() and line.lstrip().startswith("-")]
    index = ["# Graph Nexus wiki — index", "", "## Topics", ""]
    index += [f"- [{t}]({t}.md) — {TOPICS[t]} ({len(by_topic[t])} pages)" for t in sorted(by_topic)]
    index += ["", "## Pages", ""]
    index += [f"- {s}: {n['summary']} (topics: {', '.join(n['topics'])})"
              + (f" — duplicate of {dup[s]}" if s in dup else "") for s, n in sorted(notes.items())]
    (config.WIKI_DIR / "index.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    (config.WIKI_DIR / "_lint.md").write_text("# Lint: conflicts found while compiling\n\n"
                                              + ("\n".join(lint) or "None found.") + "\n", encoding="utf-8")
    u = llm.reset_usage()
    stats = {"pages": len(pages), "topics": len(jobs), "duplicates": len(dup), "conflict_lines": len(lint),
             "calls": u.calls, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "llm_seconds": round(u.seconds, 1), "cost_usd": round(u.cost_usd(), 4)}
    if limit:
        print(f"  WARNING: data/wiki now covers only {len(pages)} pages (smoke test, cost not recorded). "
              "Run `python -m kb.compile_wiki` without --limit before the benchmark.")
    else:
        _save_index_cost("wiki", stats)
    return stats


def _save_index_cost(name: str, stats: dict) -> None:
    path = config.OUT / "index_costs.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    data[name] = stats
    path.write_text(json.dumps(data, indent=2))


# --------------------------------------------------------------------- 4. ask
@lru_cache(maxsize=1)
def _wiki_retriever() -> Retriever:
    pages = []
    for path in sorted(config.WIKI_DIR.glob("*.md")):
        if path.name.startswith("_") or path.name == "index.md":
            continue
        text = path.read_text(encoding="utf-8")
        title = (re.search(r"^# (.+)$", text, re.M) or [None, path.stem])[1]
        pages.append({"slug": f"wiki:{path.stem}", "title": title, "section": "wiki", "markdown": text})
    if not pages:
        raise SystemExit("data/wiki is empty: run `python -m kb.compile_wiki` first")
    return Retriever([c for p in pages for c in heading_chunks(p)], use_embeddings=False)


def answer(question: str, k: int = 6) -> dict:
    chunks = _wiki_retriever().search(question, k)
    context = "\n\n".join(f"[{c['slug']}] {c['text']}" for c in chunks)
    known = {p["slug"] for p in load_pages()}
    cited = [s for s in re.findall(r"\[([a-z0-9][a-z0-9-]*)", context) if s in known]
    return {"answer": generate(question, context), "pages": list(dict.fromkeys(cited)),
            "wiki_pages": list(dict.fromkeys(c["slug"] for c in chunks)), "context_tokens": llm.approx_tokens(context)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="only the first N pages (smoke test)")
    ap.add_argument("--ask", help="answer a question from the compiled wiki")
    args = ap.parse_args()
    if args.ask:
        out = answer(args.ask)
        print(out["answer"], "\n\nwiki:", ", ".join(out["wiki_pages"]))
        sys.exit()
    print(json.dumps(build(args.limit), indent=2))
    print(f"Wrote {config.WIKI_DIR}/index.md, _lint.md and topic articles")
