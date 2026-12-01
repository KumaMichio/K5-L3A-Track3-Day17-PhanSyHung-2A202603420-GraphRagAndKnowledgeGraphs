# Lab Day 17 · Track 3: work plan

Personal checklist. Not part of the submission. Details for each step are in `LAB_GUIDE.md`, and hints in `HINTS.md`.

Legend: **[me]** = you write it (graded code or analysis) · **[ai]** = Claude can do it or help directly · **[run]** = a command to run.

## 0 · Setup
- [x] [ai] venv, requirements, `.env` pointed at OpenRouter, key set
- [x] [ai] Windows fixes: `python -m pytest`, `PYTHONUTF8=1`, slug bug in `kb/crawl.py`
- [ ] [me] Pick the models and fill in `MODEL_STRONG` / `MODEL_FAST` in `.env` (non-reasoning, cheap, JSON-reliable)
- [ ] [me] Set `PRICE_*` in `.env` to the chosen models' real $/1M prices
- [ ] [me] Report §0: answer the 3 questions about `llm.py`, `crawl.py`, `questions.json`

## 1 · Corpus exploration (no LLM, no API cost)
- [ ] [me] Throwaway script: pages/section, longest/shortest, near-duplicate pairs, top symbols
- [ ] [me] Report §1 table and comment

## 2 · Chunking, BM25, RRF (no API cost to pass the tests)
- [x] [me] `heading_chunks` → `python -m pytest -q -k chunk`
- [x] [me] `BM25.scores` → `-k bm25`
- [x] [me] `rrf` → `-k "rrf or retrieval"`
- [x] [ai] Review the code once the tests pass
- [ ] [run] `python -m kb.flat_rag "How do I check WebGL support?"` (first real API call; checks the model setup)
- [ ] [me] Checkpoint 2: fixed vs heading on ≥ 5 questions

## 3 · Agentic loop
- [ ] [me] `judge` (safe parse and normalisation) → `-k judge_falls_back`
- [ ] [me] `answer` loop (3 stop conditions) → `-k agentic`
- [ ] [run] `python -m kb.agentic_rag "Can I use the 3D view together with map mode?"`
- [ ] [me] Checkpoint 3: 3 traces and cost compared with flat

## 4 · Compiled wiki
- [ ] [me] `page_notes`, `find_near_duplicates`, `compile_topic` → `-k "near_dup or page_notes"`
- [ ] [run] `python -m kb.compile_wiki --limit 10` → check the cost on openrouter.ai/activity
- [ ] [run] `python -m kb.compile_wiki` (full)
- [ ] [me] Checkpoint 4: CONFLICT lines checked against the source pages, index cost

## 5 · Knowledge graph
- [ ] [me] `deterministic_layer` → `python -m kb.graph_build --no-llm` (~399 nodes / ~1400 edges)
- [ ] [me] `extract_triples`, `derived_layer` → `-k "deterministic or triples or derived"`
- [ ] [run] `python -m kb.graph_build --limit 10`, then the full `python -m kb.graph_build`
- [ ] [me] Checkpoint 5: stats by type and layer, rejection rates, good and bad triples

## 6 · GraphRAG
- [ ] [me] `seeds`, `expand`, `textualize` → `-k expand`
- [ ] [run] the three `python -m kb.graph_rag ...` commands
- [ ] [me] Checkpoint 6: q11 subgraph compared with flat top-6, effect of the hub cut-off

## 7 · Benchmark
- [ ] [me] `page_recall`, `judge` → `python -m pytest -q` all green
- [ ] [run] `python -m kb.benchmark --systems flat,agentic --ids q01,q11`
- [ ] [run] `python -m kb.benchmark` (full), then `--report`
- [ ] [me] Checkpoint 7: per-type winners, recall vs accuracy, break-even, hand-check 5 judge scores, bootstrap CI

## 8 · Submit
- [ ] [me] `REPORT.md` from the template (≤ 4 pages)
- [ ] [ai] Help create the personal repo and point `origin` at it; check that no `.env` or `out/cache` is staged
- [ ] [run] commit and push, then send the URL before 23:59 ICT

## Budget
About $1–2 of OpenRouter credit. Always use `--limit` / `--ids` first. All calls are cached, so reruns are free.
