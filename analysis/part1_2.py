"""Part 1 (corpus stats) and Part 2 (fixed vs heading retrieval) — no LLM calls.

    python -m analysis.part1_2
"""
from __future__ import annotations

import json
from collections import Counter

from kb.benchmark import load_questions
from kb.compile_wiki import find_near_duplicates, shingles
from kb.crawl import load_pages
from kb.retriever import get_retriever

pages = load_pages()
out: dict = {}

# ---------------- Part 1
by_sec = Counter(p["section"] for p in pages)
lens = sorted(pages, key=lambda p: len(p["markdown"]))
dup = find_near_duplicates(pages)
sh = {p["slug"]: shingles(p["markdown"]) for p in pages}
sym = Counter(s for p in pages for s in set(p["symbols"]))
out["sections"] = dict(by_sec.most_common())
out["total_chars"] = sum(len(p["markdown"]) for p in pages)
out["longest"] = [(p["slug"], len(p["markdown"])) for p in lens[-3:][::-1]]
out["shortest"] = [(p["slug"], len(p["markdown"])) for p in lens[:3]]
out["near_duplicates"] = len(dup)
out["dup_sections"] = dict(Counter(f"{next(q['section'] for q in pages if q['slug'] == d)} -> "
                                   f"{next(q['section'] for q in pages if q['slug'] == c)}" for d, c in dup.items()))
out["dup_examples"] = [(d, c, round(len(sh[d] & sh[c]) / len(sh[d] | sh[c]), 2)) for d, c in list(dup.items())[:5]]
out["top_symbols"] = sym.most_common(12)
out["pages_with_symbols"] = sum(bool(p["symbols"]) for p in pages)

# ---------------- Part 2: does the top-6 contain each gold page?
rows = []
for q in load_questions():
    if not q["gold_pages"]:
        continue
    row = {"id": q["id"], "type": q["type"], "gold": q["gold_pages"]}
    for strat in ("fixed", "heading"):
        hits = get_retriever(strat).search(q["question"], 6)
        slugs = list(dict.fromkeys(h["slug"] for h in hits))
        row[strat] = sum(g in slugs for g in q["gold_pages"]) / len(q["gold_pages"])
        row[strat + "_first"] = next((i + 1 for i, h in enumerate(hits) if h["slug"] in q["gold_pages"]), None)
    rows.append(row)
out["retrieval"] = rows
out["retrieval_mean"] = {s: round(sum(r[s] for r in rows) / len(rows), 3) for s in ("fixed", "heading")}
out["chunks"] = {s: len(get_retriever(s).chunks) for s in ("fixed", "heading")}

print(json.dumps(out, indent=1))
