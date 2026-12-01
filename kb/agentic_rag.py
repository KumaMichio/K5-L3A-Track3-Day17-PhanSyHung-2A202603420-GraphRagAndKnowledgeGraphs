"""Part 3 — Agentic retrieval with a *sufficient context* check.

Flat RAG retrieves once and hopes. Here a cheap controller model looks at the evidence
gathered so far and decides (Joren et al., "Sufficient Context", ICLR 2025):

    sufficient?  -> answer
    otherwise    -> one more action: search(new query) | open_page(slug) | follow_links(slug)

until the evidence is sufficient or the step budget runs out.

    python -m kb.agentic_rag "Can I use the 3D view together with map mode?"
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache

from . import llm
from .crawl import load_pages
from .flat_rag import format_chunks, generate
from .retriever import get_retriever

MAX_EVIDENCE_CHARS = 14000      # what the controller and the generator get to see
PAGE_CHARS = 5000               # open_page truncates long pages

JUDGE_SYSTEM = """You control retrieval for a question-answering agent over the Graph Nexus SDK docs.
Look at the question and the evidence collected so far. Evidence is SUFFICIENT only if a careful reader
could answer EVERY part of the question from it alone, without guessing.

Reply with one JSON object and nothing else:
{"sufficient": true|false,
 "missing": "<which part of the question is not yet supported; empty if sufficient>",
 "action": "answer" | "search" | "open_page" | "follow_links",
 "arg": "<search query, or a page slug from the evidence>"}

Actions:
- search: keyword search with a NEW query (name the API symbol or feature for the missing part).
- open_page: read the full page when a snippet is cut off or a section is clearly relevant.
- follow_links: list the pages a given page links to, when the answer is probably one hop away.
- answer: only when sufficient.
Tips: multi-part questions usually need one search per part. For "does X need / support Y" questions,
look for a second page that confirms or contradicts the first. Never repeat a previous action."""


@lru_cache(maxsize=1)
def _pages() -> dict[str, dict]:
    return {p["slug"]: p for p in load_pages()}


# --------------------------------------------------------------------------- tools
def tool_search(query: str, k: int = 4) -> list[dict]:
    return [{"id": c["id"], "slug": c["slug"], "text": c["text"]} for c in get_retriever().search(query, k)]


def tool_open_page(slug: str) -> list[dict]:
    page = _pages().get(slug.strip().strip("[]"))
    if not page:
        return []
    return [{"id": f"{page['slug']}#page", "slug": page["slug"],
             "text": f"{page['title']} (full page)\n\n{page['markdown'][:PAGE_CHARS]}"}]


def tool_follow_links(slug: str) -> list[dict]:
    page = _pages().get(slug.strip().strip("[]"))
    if not page:
        return []
    lines = [f"- {s}: {_pages()[s]['title']}" for s in page["links"] if s in _pages()]
    if page.get("next") in _pages():
        lines.append(f"- {page['next']}: {_pages()[page['next']]['title']} (next page)")
    return [{"id": f"{page['slug']}#links", "slug": page["slug"],
             "text": f"Pages linked from {page['slug']}:\n" + "\n".join(lines)}]


TOOLS = {"search": tool_search, "open_page": tool_open_page, "follow_links": tool_follow_links}


def _context(evidence: dict[str, dict]) -> str:
    text = format_chunks(list(evidence.values()))
    return text[-MAX_EVIDENCE_CHARS:] if len(text) > MAX_EVIDENCE_CHARS else text


# --------------------------------------------------------------------------- agent
def judge(question: str, evidence: dict[str, dict], history: list[dict]) -> dict:
    """Ask the fast model for a sufficiency verdict + next action. Always returns a dict with
    keys sufficient (bool), missing (str), action (str), arg (str)."""
    slugs = sorted({item["slug"] for item in evidence.values()})

    previous_actions = []

    for item in history:
        action = item.get("action", "")
        arg = item.get("arg", "")

        initial_added = item.get("initial_added", [])
        action_added = item.get("action_added", [])

        line = f'- {action}("{arg}")'

        if initial_added:
            line += f" | initial retrieval added {len(initial_added)} items"

        if action_added:
            line += f" | tool added {len(action_added)} new items"
        elif action in {"search", "open_page", "follow_links"}:
            line += " | tool added 0 new items"

        previous_actions.append(line)

    history_text = (
        "\n".join(previous_actions)
        if previous_actions
        else "No previous actions. Initial retrieval has already been performed."
    )

    prompt = f"""
Question:
{question}

Evidence collected so far:
{_context(evidence)}

Available page slugs:
{slugs}

Previous actions and their results:
{history_text}

Decide whether the evidence is sufficient to answer EVERY part
of the question without guessing.

If insufficient, choose the most useful next action:

1. search:
   Use a NEW, specific query for information that is still missing.
   Name the relevant API symbol, feature, or concept.
   Avoid repeating searches that produced no new evidence.

2. open_page:
   Use this when a relevant page slug is already available in the evidence,
   but the retrieved chunk is only a short snippet or does not contain
   enough detail. Choose a slug from the available page slugs.

3. follow_links:
   Use this when the question connects two features or concepts,
   and the evidence covers only one of them.
   Follow links from a page already present in the evidence to discover
   potentially relevant pages. Choose a slug from the available page slugs.

4. answer:
   Use only when the evidence supports every part of the question.

Important rules:
- Do not repeat the same action with the same argument.
- If an earlier action added 0 new items, choose a different approach.
- For questions involving multiple features, check that evidence covers
  all relevant features before answering.
- Do not assume that two features work together unless the evidence confirms it.
- Prefer open_page when relevant information is already on an available page.
- Prefer follow_links when the missing information may be on a linked page.

Return exactly one JSON object with these keys:
sufficient, missing, action, arg.
"""

    text = llm.chat(
        prompt,
        system=JUDGE_SYSTEM,
        tier="fast",
        max_tokens=400
    )

    result = llm.parse_json(text, default={})

    if not isinstance(result, dict):
        result = {}

    raw_sufficient = result.get("sufficient", False)

    if isinstance(raw_sufficient, str):
        sufficient = raw_sufficient.strip().lower() == "true"
    else:
        sufficient = raw_sufficient is True

    missing = str(result.get("missing", "") or "")
    action = str(result.get("action", "") or "")
    arg = str(result.get("arg", "") or "")

    valid_actions = {"answer", "search", "open_page", "follow_links"}

    if action not in valid_actions:
        action = "answer"

    if sufficient:
        action = "answer"

    return {
        "sufficient": sufficient,
        "missing": missing,
        "action": action,
        "arg": arg
    }


def answer(question: str, max_steps: int = 4) -> dict:
    """Run the loop. Returns {answer, pages, steps, sufficient, trace, context_tokens}.

    1. Start with tool_search(question).
    2. Up to max_steps times: verdict = judge(...); append it to the trace; stop if it says answer;
       otherwise run TOOLS[action](arg) and add new items to the evidence (dedupe by id).
       If an action adds nothing new, stop (the agent is stuck).
    3. generate(question, context). Record whether the last verdict was sufficient: that is the
       signal for *selective generation* (you may abstain when it is False).
    """
    evidence = {}

    # Initial retrieval.
    initial_results = tool_search(question)
    initial_added = []

    for item in initial_results:
        item_id = item["id"]

        if item_id not in evidence:
            evidence[item_id] = item
            initial_added.append(item_id)

    trace = []
    executed_actions = set()

    # Agentic retrieval loop.
    for step in range(max_steps):
        verdict = judge(question, evidence, trace)

        # Record initial retrieval results in the first trace.
        if step == 0:
            verdict["initial_added"] = initial_added.copy()
            verdict["added"] = initial_added.copy()

        trace.append(verdict)

        action = verdict["action"]
        arg = verdict["arg"].strip()

        # Stop if evidence is sufficient or argument is missing.
        if action == "answer" or not arg:
            break

        # Detect repeated action before calling the tool.
        action_key = (action, arg)

        if action_key in executed_actions:
            verdict["stopped_reason"] = "repeated_action"
            break

        executed_actions.add(action_key)

        # Execute the selected retrieval tool.
        new_items = TOOLS[action](arg)

        added = []

        for item in new_items:
            item_id = item["id"]

            if item_id not in evidence:
                evidence[item_id] = item
                added.append(item_id)

        # Record results of this tool action separately.
        verdict["action_added"] = added

        # Keep the added field for trace inspection.
        if step > 0:
            verdict["added"] = added

        # Stop if retrieval did not produce anything new.
        if not added:
            verdict["stopped_reason"] = "no_new_evidence"
            break

    # Build final context and generate the answer.
    context = _context(evidence)
    generated_answer = generate(question, context)

    # Collect unique page slugs, preserving insertion order.
    pages = list(dict.fromkeys(
        item["slug"] for item in evidence.values()
    ))

    sufficient = trace[-1]["sufficient"] if trace else False

    return {
        "answer": generated_answer,
        "pages": pages,
        "steps": len(trace),
        "sufficient": sufficient,
        "trace": trace,
        "context_tokens": llm.approx_tokens(context)
    }

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Can I use the 3D view together with map mode?"
    out = answer(q)
    for i, t in enumerate(out["trace"], 1):
        print(f"step {i}: sufficient={t['sufficient']} -> {t['action']}({t['arg']})  missing: {t['missing'][:80]}")
    print("\n" + out["answer"])
    print("\npages:", ", ".join(out["pages"]))
    print(json.dumps({k: out[k] for k in ("steps", "sufficient", "context_tokens")}))
