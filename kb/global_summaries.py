"""Bonus — GraphRAG *global* search with community summaries (Edge et al., 2024, arXiv:2404.16130).

Local GraphRAG (graph_rag.py) starts from seeds named in the question. Corpus-wide questions
("which measures ...", "name five ...") have no single seed. Global search instead:

  1. index   - Louvain communities on the semantic graph (pages + entities, structural edges dropped);
               one summary per community (strong model), written ONCE      -> out/communities.json
  2. map     - rank community summaries for the question (BM25), keep the top few
  3. reduce  - answer from those summaries plus the best chunk of each community's top pages

    python -m kb.global_summaries --build
    python -m kb.global_summaries "Which centrality measures take link direction into account?"
    python -m kb.global_summaries --eval            # aggregation questions vs flat, same judge
"""
from __future__ import annotations

import argparse
import json
from collections import Counter

import networkx as nx

from . import config, llm
from .flat_rag import generate
from .graph_build import load
from .graph_rag import SKIP_RELATIONS
from .retriever import BM25, get_retriever, tokenize

COMM_FILE = config.OUT / "communities.json"
MIN_PAGES = 2
TOP_COMMUNITIES = 4

SUMMARY_SYSTEM = """You summarise one community of a knowledge graph built from the Graph Nexus SDK docs.
Using ONLY the facts and page list given, write:
TITLE: <5-8 words naming what the community is about>
SUMMARY: <4-8 sentences covering the main features, APIs, options, defaults, limitations and lists
(e.g. supported measures, unsupported languages). Cite source page slugs in square brackets.>"""


def communities(g: nx.MultiDiGraph, seed: int = 17) -> list[set[str]]:
    """Louvain on an undirected, weighted projection without structural edges or the site hub."""
    h = nx.Graph()
    for u, v, d in g.edges(data=True):
        if d.get("relation") in SKIP_RELATIONS or "page:site" in (u, v):
            continue
        w = float(d.get("weight", 1)) * (2.0 if d.get("layer") == "llm" else 1.0)
        h.add_edge(u, v, weight=h[u][v]["weight"] + w if h.has_edge(u, v) else w)
    return [c for c in nx.community.louvain_communities(h, weight="weight", seed=seed)
            if sum(n.startswith("page:") for n in c) >= MIN_PAGES]


def _community_prompt(g: nx.MultiDiGraph, comm: set[str]) -> tuple[str, list[str]]:
    pages = sorted(n[5:] for n in comm if n.startswith("page:"))
    notes = json.loads((config.OUT / "page_notes.json").read_text()) \
        if (config.OUT / "page_notes.json").exists() else {}
    lines = [f"- {s}: {g.nodes['page:' + s].get('title', s)}"
             + (f" — {notes[s]['summary']}" if s in notes else "") for s in pages]
    facts = []
    for u, v, d in g.subgraph(comm).edges(data=True):
        if d.get("layer") == "llm":
            facts.append(f"{g.nodes[u].get('label', u)} -[{d['relation']}]-> {g.nodes[v].get('label', v)} "
                         f"[{d['source']}] \"{d.get('evidence', '')}\"")
    for s in pages:                                   # page-level facts from the wiki enrichment step
        facts += [f"[{s}] {f}" for f in notes.get(s, {}).get("facts", [])]
    prompt = ("Pages in this community:\n" + "\n".join(lines) + "\n\nFacts:\n" + "\n".join(facts[:80]))
    return prompt, pages


def build() -> dict:
    g = load()
    comms = communities(g)
    llm.reset_usage()
    jobs = [_community_prompt(g, c) for c in comms]
    texts = llm.pmap(lambda j: llm.chat(j[0], system=SUMMARY_SYSTEM, tier="strong", max_tokens=700), jobs)
    rows = []
    for i, ((_, pages), text) in enumerate(zip(jobs, texts)):
        title = next((l[6:].strip() for l in text.splitlines() if l.upper().startswith("TITLE:")), f"community {i}")
        rows.append({"id": i, "title": title, "pages": pages, "summary": text.strip()})
    COMM_FILE.write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    u = llm.reset_usage()
    stats = {"communities": len(rows), "sizes": sorted((len(r["pages"]) for r in rows), reverse=True),
             "calls": u.calls, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "llm_seconds": round(u.seconds, 1), "cost_usd": round(u.cost_usd(), 4)}
    from .compile_wiki import _save_index_cost
    _save_index_cost("global", stats)
    return stats


def answer(question: str, k: int = TOP_COMMUNITIES) -> dict:
    rows = json.loads(COMM_FILE.read_text())
    bm = BM25([tokenize(r["summary"] + " " + " ".join(r["pages"])) for r in rows])
    top = [rows[i] for i, _ in bm.top(tokenize(question), k)] or rows[:k]
    ret = get_retriever()
    scores = ret.bm25.scores(tokenize(question))
    passages, pages = [], []
    for r in top:
        best = max((i for i, c in enumerate(ret.chunks) if c["slug"] in r["pages"]),
                   key=lambda i: scores[i], default=None)
        if best is not None and scores[best] > 0:
            c = ret.chunks[best]
            passages.append(f"[{c['slug']}] {c['text']}")
            pages.append(c["slug"])
    context = ("Community summaries:\n\n" + "\n\n".join(f"## {r['title']}\n{r['summary']}" for r in top)
               + "\n\nPassages:\n\n" + "\n\n".join(passages))
    cited = list(dict.fromkeys(pages + [s for r in top for s in r["pages"]]))
    return {"answer": generate(question, context), "pages": cited,
            "communities": [r["title"] for r in top], "context_tokens": llm.approx_tokens(context)}


def evaluate(types=("aggregation",)) -> list[dict]:
    """Run global vs flat/graph on the chosen question types with the benchmark's judge."""
    from . import benchmark, flat_rag, graph_rag
    systems = {"global": answer, "flat": flat_rag.answer, "graph": graph_rag.answer}
    rows = []
    for q in benchmark.load_questions():
        if q["type"] in types:
            for name, fn in systems.items():
                r = benchmark.run_one(name, fn, q)
                rows.append(r)
                print(f"  {name:7s} {q['id']} score={r['score']} recall={r['recall']}  {r['reason'][:90]}")
    (config.OUT / "global_eval.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    by = Counter()
    for r in rows:
        by[r["system"]] += r["score"]
    n = len(rows) // len(systems)
    print({s: f"{100 * v / n:.0f}%" for s, v in by.items()})
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--eval", action="store_true")
    args = ap.parse_args()
    if args.build:
        print(json.dumps(build(), indent=2))
    elif args.eval:
        evaluate()
    else:
        out = answer(" ".join(args.question) or "Which centrality measures take link direction into account?")
        print(out["answer"], "\n\ncommunities:", out["communities"])
