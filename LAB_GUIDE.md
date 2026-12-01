# Lab Day 17 · Track 3: step-by-step guide

Personal working notes. Not part of the submission.

This guide gives the spec for each TODO function, what to watch for, and how to run it. It does not contain the function bodies; those are graded as your own code (see `AGENTS.md`). For more detail on any function, open the matching level in `HINTS.md`.

**Order matters:** Parts 2 → 3 → 4 → 5 → 6 → 7, because each system needs the pieces built before it. Use `--limit` and `--ids` before full runs so you don't spend money on bugs.

---

## Step 0 · Setup (≈15 min)

In PowerShell:

```powershell
py -3 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # then edit .env
python check_setup.py
pytest -q                         # expect failures for the unfinished parts
```

In `.env`:

- Set `LLM_PROVIDER` (`anthropic`, `openai`, `bedrock`, `claude-cli`…) and the key for that provider.
- Set `MODEL_STRONG` and `MODEL_FAST`.
- Set the `PRICE_*` values to your provider's real prices, because the cost columns use them.
- Lower `WORKERS` if you hit rate limits.
- Never commit `.env` (−20 points).

**Report section 0:** read `kb/llm.py`, `kb/crawl.py` and `data/questions.json`, then answer the three questions in `REPORT_TEMPLATE.md` §0.

---

## Part 1 · Explore the corpus (no code to submit, 5 pts)

Write a throwaway script or notebook using `kb.crawl.load_pages()`. Each page has `slug`, `title`, `section`, `links`, `symbols` and `markdown`.

- Count pages per `section` and find the longest and shortest page by `len(markdown)`.
- Find near-duplicates with Jaccard similarity on 5-word shingles (look at `timeline-react-*` vs `timeline-js-*`). You'll reuse this idea in Part 4b.
- Use `Counter` over `set(p["symbols"])` to get the most common symbols.

Fill in report §1: the table, plus a short comment on duplication, information scattered across pages, and contradictions.

---

## Part 2 · Chunking, BM25, RRF (15 pts)

| Function | File | What it must do |
|---|---|---|
| `heading_chunks(page, max_chars=2000)` | `kb/chunking.py:35` | See the steps below |
| `BM25.scores(query)` | `kb/retriever.py:59` | Okapi BM25 with k1=1.5 and b=0.75, using the `self.idf`, `self.tf`, `self.len` and `self.avgdl` set up in `__init__`. Skip query terms that are missing from the index and score each unique term once. |
| `rrf(rankings, k=60)` | `kb/retriever.py:75` | For each document, sum `1/(k + rank)` (rank starts at 1) across all the rankings, then sort by score, highest first. |

How `heading_chunks` should work:

- Go through the page line by line.
- Toggle an `in_code` flag on every line that starts with three backticks. Lines inside code are never treated as headings.
- Keep a stack of `(level, text)` for the heading path. When you hit an H*n* heading: flush the current section, pop every entry with level ≥ n, then push the new heading.
- Don't put the H1 on the stack; it's the page title.
- The breadcrumb is `Title > H2 > H3`.
- Skip sections with an empty body.
- If a section is longer than `max_chars`, split it on blank lines; every piece keeps the same breadcrumb.
- The chunk text is `breadcrumb + "\n\n" + body`. Build each chunk with `_chunk()`.

Run:

```powershell
pytest -q -k "chunk or bm25 or rrf or retrieval"
python -m kb.flat_rag "How do I check WebGL support?"
```

**Checkpoint 2:** pick at least 5 questions. For each one, change `strategy=` in `flat_rag.answer` between `"fixed"` and `"heading"` and record whether the gold page appears in the top 6. Then explain why breadcrumbs and the camelCase-splitting `tokenize()` help BM25. Hints: `HINTS.md` Part 2, levels 1 and 2.

---

## Part 3 · Agentic loop (15 pts), `kb/agentic_rag.py`

### `judge(question, evidence, history)` at line 84

- Build a prompt containing the question, the evidence (use `_context(evidence)`), the list of previous actions and args, and the slugs already collected. Tell the model not to repeat an earlier action.
- Call `llm.chat(..., system=JUDGE_SYSTEM, tier="fast")`, then parse the result with `llm.parse_json(text, default={})`.
- **Normalise the result** so it can never crash the loop:
  - If `action` isn't in `TOOLS` and isn't `"answer"`, treat it as `"answer"`.
  - Cast `sufficient` to `bool` and `arg` to `str`.
  - Fill in `missing`.

### `answer(question, max_steps=4)` at line 91

1. Do an initial `tool_search(question)` to seed `evidence`, a dict keyed by item `id`.
2. Loop up to `max_steps` times: call `judge` and add the verdict to the trace. Then check the three stop conditions:
   - **(1)** The action is `answer` or `arg` is empty: stop.
   - **(2)** Run the tool. If it returned no new evidence (every id was already seen), you're stuck: stop.
   - **(3)** The loop ran out of steps: stop.
3. Generate the answer from the context, capped at `MAX_EVIDENCE_CHARS`. If the evidence is still not enough, the answer may be "The documentation does not cover this".
4. Return a dict in the same shape `flat_rag.answer` returns (answer, pages, steps…). Check what `benchmark.run_one` reads from it.

Run:

```powershell
python -m kb.agentic_rag "Can I use the 3D view together with map mode?"
```

**Checkpoint 3:** show traces for 3 questions:

- one that stops at step 1,
- one that needs `follow_links`,
- q24 or q25 (unanswerable).

Then compare the LLM call and token counts against flat. Hints: `HINTS.md` Part 3.

---

## Part 4 · Compiled wiki (15 pts), `kb/compile_wiki.py`

| Function | Spec |
|---|---|
| `page_notes(page)` at line 85 | Prompt the **fast** model with `NOTES_SYSTEM` and parse `{topics, facts}`. **Keep only the topics that are in `TOPICS`**; small models invent topic names. |
| `find_near_duplicates(pages, threshold=0.5)` at line 110 | Use `shingles()`, which is provided. Compute pairwise Jaccard **only between pages in different sections**, and keep pairs at or above 0.5. Return `{copy_slug: original_slug}`, with the more "canonical" slug as the original. |
| `compile_topic(...)` at line 123 | Format the member facts and related facts one per line as `[slug] fact`. Call the **strong** model with `COMPILE_SYSTEM`. Conflicts between sources should come back as `CONFLICT:` lines. |

Run:

```powershell
python -m kb.compile_wiki --limit 10                 # cheap smoke test (doesn't count toward index cost)
python -m kb.compile_wiki                            # full run: ~110 fast + ~22 strong calls
python -m kb.compile_wiki --ask "Does PDF export need a third-party library?"
Select-String -Path data\wiki\*.md -Pattern CONFLICT
```

**Checkpoint 4:**

- Quote the `CONFLICT:` lines (look for the PDF export one) and check them against the original pages in `data/raw/`.
- Record the wiki's index cost from `out/index_costs.json`.

---

## Part 5 · Knowledge graph (15 pts), `kb/graph_build.py`

### `deterministic_layer(g, pages)` at line 77 (no LLM)

- Nodes:
  - `page:<slug>`
  - `section:<name>`
  - `sym:<symbol>`
  - `obj:<object>`, the prefix before the dot, e.g. `chart` from `chart.layout`
- Edges, built from the page metadata:
  - `IN_SECTION` (page → section)
  - `NEXT` (from prev/next)
  - `LINKS_TO` (page → linked page)
  - `MENTIONS` (page → symbol)
  - `MEMBER_OF` (symbol → object)
- Set `layer="deterministic"` and `source=<slug>` on every edge, matching the attributes used elsewhere in the file. Look at `llm_layer` and `save` for the exact names.

### `extract_triples(page)` at line 90

- Prompt the **strong** model with `EXTRACT_SYSTEM` and parse a JSON array.
- **Drop** any triple where:
  - `relation ∉ RELATIONS`,
  - either entity type ∉ `ENTITY_TYPES`, or
  - `evidence_ok(evidence, page_text)` is False.
- Keep counts of what you drop and why; you need these ratios for the report.

### `derived_layer(g, min_shared=2)` at line 133

- `MENTIONED_IN`: add one from each endpoint of an `llm`-layer edge to the page that edge came from.
- `RELATED`: build each page's concept set (targets of its `MENTIONS` edges ∪ sources of `MENTIONED_IN` edges into it). For every pair of pages sharing at least `min_shared` concepts, add `RELATED` in both directions with `weight` set to the number shared. This means `--no-llm` still produces `RELATED` edges.

### `similar_layer` at line 146

Stretch goal with no tests and no points. See `HINTS.md` Hint 4.

Run:

```powershell
python -m kb.graph_build --no-llm        # instant; expect ~399 nodes / ~1400 edges
python -m kb.graph_build --limit 10      # try the LLM layer on 10 pages
python -m kb.graph_build                 # full run (~110 strong calls, resumable)
python -m kb.viz --entity "map mode"     # writes out/graph.html; click an edge to see its evidence
```

**Checkpoint 5:**

- Node and edge counts by type and by layer.
- The % of triples rejected for breaking the ontology and the % rejected for bad evidence.
- The 3 most useful triples, and 1 wrong triple that got past the filters.

---

## Part 6 · GraphRAG (10 pts), `kb/graph_rag.py`

| Function | Spec |
|---|---|
| `seeds(question, g, k_pages=3)` at line 40 | Canonicalise the question with `canon()` and match node labels **longest first**, so "map mode" wins over "map". Then add the top `k_pages` pages from BM25. |
| `expand(g, start, hops=2)` at line 52 | BFS over **both `in_edges` and `out_edges`**. Skip `SKIP_RELATIONS`. A node with degree > `HUB_DEGREE` is visited but **not expanded further**, unless it's a seed. Return `(nodes, edges)`. |
| `textualize(g, question, nodes, edges)` at line 69 | Keep only meaningful edges (`llm` layer, `RELATED`, `LINKS_TO`, `MENTIONS`). Rank them with `_edge_score` (provided) and keep at most `MAX_FACTS`. Write one line per fact: `label(u) -[REL]-> label(v)  [source] "evidence"`. Then pick the `MAX_PAGES` pages that appear most often in the facts and attach the best BM25 chunk from each. Return `(context, pages)`. |

Run:

```powershell
python -m kb.graph_rag "Can I use the 3D view together with map mode?"
python -m kb.graph_rag --hybrid "Does PDF export require any third-party library?"
python -m kb.graph_rag --related "map mode"
```

**Checkpoint 6:**

- Which pages land in q11's subgraph, compared with flat's top 6?
- What happens when you temporarily set `HUB_DEGREE` very high? Look at the node count and the answer quality.

---

## Part 7 · Benchmark (20 pts), `kb/benchmark.py`

| Function | Spec |
|---|---|
| `page_recall(pages, gold)` at line 43 | Return the fraction of gold slugs that appear in `pages`. If `gold` is empty, return **`None`** (not 0). |
| `judge(q, answer)` at line 63 | Shortcut first: if `q["type"] == "unanswerable"` and `answer.lower()` contains `ABSTAIN`, return a score of 1 without calling the LLM. Otherwise call `llm.chat(..., system=JUDGE_SYSTEM, tier="strong")` and parse the result. Convert the score with `float()` inside `try` (default 0), then clamp it to the nearest of {0, 0.5, 1}. Return the dict shape that `run_one` expects. |

Run:

```powershell
pytest -q                                                    # all tests must pass
python -m kb.benchmark --systems flat,agentic --ids q01,q11  # small trial first
python -m kb.benchmark                                       # 6 systems × 25 questions (resumable, cached)
python -m kb.benchmark --report                              # writes out/benchmark.md
```

**Checkpoint 7** (answer these in the report):

1. Which system wins each question type? Back it up with specific questions.
2. Does recall explain accuracy? Find a case where recall is high but the answer is still wrong.
3. Break-even point: the wiki or graph index cost ÷ the per-question cost saved compared with flat (if there's no saving, the cost is never recovered).
4. Hand-check 5 of the judge's scores and report the agreement rate. Discuss same-model judge bias (self-preference, preference for long answers).
5. Bootstrap 95% confidence interval: resample the 25 questions with replacement 1000 times, compute the accuracy difference each time, and take the 2.5% and 97.5% percentiles. If the interval contains 0, the difference isn't significant.

---

## Step 8 · Report and submission

1. Copy `REPORT_TEMPLATE.md` to `REPORT.md` and fill in every section using **your own** numbers (4 pages at most).
2. Point `origin` at your own repo:

   ```powershell
   git remote rename origin upstream
   gh repo create K5-L3-Track3-DAY17-PhanSyHung-<MSSV>-AgentKnowledgeBase --private --source . --remote origin
   ```

   Replace `<MSSV>` with your student ID. Never push to the class `-Student` repo.
3. Commit and push:

   ```powershell
   pytest -q
   git add -- kb out/benchmark.md out/index_costs.json REPORT.md
   git diff --cached --name-only    # must NOT list .env or out/cache/
   git commit -m "Nộp lab Day 17"
   git push -u origin HEAD
   ```

4. Send the repo URL to the Day 17 submission channel by 23:59 ICT.

**Bonus (+5 each):**

- `graph` or `hybrid` beats `flat` by at least 15 percentage points on the multi_hop, cross_component and conflict questions, with an explanation.
- Louvain community summaries, measured on the `aggregation` questions.

**Penalties:** −20 for any `.env` file or API key in the repo or its history. −15 for editing `tests/` or `data/questions.json`.
