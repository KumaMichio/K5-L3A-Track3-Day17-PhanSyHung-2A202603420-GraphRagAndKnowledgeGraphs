"""Part 2a — Chunking.

Two strategies so you can *measure* the difference in the benchmark:

  fixed    - sliding window of N characters (the naive baseline, provided)
  heading  - one chunk per markdown section, prefixed with a breadcrumb
             "Page title > H2 > H3" so a chunk still makes sense out of context (you write it)

Every chunk is a dict:
    {"id": "graph-nexus-features-pdf-export#3", "slug": ..., "title": ..., "section": ...,
     "breadcrumb": "PDF Export > Dependencies", "text": "PDF Export > Dependencies\n\nNone. ..."}
"""
from __future__ import annotations

import re

from .crawl import load_pages

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE = re.compile(r"^```")


def fixed_chunks(page: dict, size: int = 1200, overlap: int = 200) -> list[dict]:
    """Naive baseline: cut the page body every `size` characters with `overlap`."""
    body = page["markdown"]
    out, start, i = [], 0, 0
    while start < len(body):
        text = body[start:start + size]
        out.append(_chunk(page, i, page["title"], text))
        i += 1
        start += size - overlap
    return out


def heading_chunks(page: dict, max_chars: int = 2000) -> list[dict]:
    """One chunk per section, text prefixed with its breadcrumb.

    Rules:
      * A heading line (`## Foo`) starts a new section. Lines inside ``` code fences are
        never headings (code comments often start with '#').
      * The breadcrumb is the page title followed by the *current* H2/H3/... path, e.g.
        "Combos > Arrangements > Lens". The H1 is the page title, do not repeat it.
      * Skip sections whose body (without the breadcrumb) is empty.
      * If a section is longer than `max_chars`, split it on blank lines into pieces of at
        most ~max_chars, each piece keeping the same breadcrumb.
      * Chunk text = breadcrumb + "\\n\\n" + body. Use _chunk() to build the dict.
    """
    lines = page["markdown"].splitlines()
    title = page["title"]

    heading_stack: list[tuple[int, str]] = []
    section_lines: list[str] = []
    chunks: list[dict] = []
    in_code = False

    def split_into_blocks(body: str) -> list[str]:
        """Split on blank lines, but never inside code fences."""
        blocks = []
        current = []
        code = False

        for line in body.splitlines():
            if _FENCE.match(line):
                code = not code

            if not line.strip() and not code:
                if current:
                    blocks.append("\n".join(current))
                    current = []
            else:
                current.append(line)

        if current:
            blocks.append("\n".join(current))

        return blocks

    def flush_section() -> None:
        nonlocal section_lines

        body = "\n".join(section_lines).strip()
        section_lines = []

        if not body:
            return

        breadcrumb = " > ".join(
            [title] + [heading for _, heading in heading_stack]
        )

        blocks = split_into_blocks(body)

        # Pack complete blocks into chunks.
        # A code block is never split, even if it exceeds max_chars.
        pieces = []
        current = ""

        for block in blocks:
            candidate = f"{current}\n\n{block}" if current else block

            if current and len(candidate) > max_chars:
                pieces.append(current)
                current = block
            else:
                current = candidate

        if current:
            pieces.append(current)

        for piece in pieces:
            chunk_text = f"{breadcrumb}\n\n{piece}"

            chunks.append(
                _chunk(
                    page,
                    len(chunks),
                    breadcrumb,
                    chunk_text
                )
            )

    for line in lines:

        # Track code fences.
        if _FENCE.match(line):
            section_lines.append(line)
            in_code = not in_code
            continue

        # Only recognize headings outside code fences.
        heading_match = None if in_code else _HEADING.match(line)

        if heading_match:
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()

            # Finish the previous section.
            flush_section()

            if level == 1:
                # H1 represents the page title.
                heading_stack.clear()

            else:
                # Remove headings at the same or deeper level.
                while (
                    heading_stack
                    and heading_stack[-1][0] >= level
                ):
                    heading_stack.pop()

                heading_stack.append((level, heading_text))

        else:
            section_lines.append(line)

    # Flush the final section.
    flush_section()

    return chunks


def _chunk(page: dict, i: int, breadcrumb: str, text: str) -> dict:
    return {"id": f"{page['slug']}#{i}", "slug": page["slug"], "title": page["title"],
            "section": page.get("section", ""), "breadcrumb": breadcrumb, "text": text}


def build_chunks(strategy: str = "heading", pages: list[dict] | None = None) -> list[dict]:
    pages = pages if pages is not None else load_pages()
    fn = heading_chunks if strategy == "heading" else fixed_chunks
    return [c for p in pages for c in fn(p)]


if __name__ == "__main__":
    for strategy in ("fixed", "heading"):
        chunks = build_chunks(strategy)
        sizes = sorted(len(c["text"]) for c in chunks)
        print(f"{strategy:8s} {len(chunks):5d} chunks, median {sizes[len(sizes) // 2]} chars, max {sizes[-1]}")
    sample = [c for c in build_chunks("heading") if c["slug"].endswith("pdf-export")][:3]
    for c in sample:
        print("\n---", c["id"], "|", c["breadcrumb"], "\n", c["text"][:300])
