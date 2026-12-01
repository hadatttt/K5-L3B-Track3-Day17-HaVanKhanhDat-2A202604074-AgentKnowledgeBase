"""Analysis for the report: agentic traces (P3), graph stats + triple filter rates (P5),
q11 subgraph and hub ablation (P6), per-type accuracy, recall-vs-score, break-even and
bootstrap CIs (P7). Run after `python -m kb.benchmark`. LLM calls are cache hits except the
hub-ablation answer.

    python -m analysis.part3_7 > out/analysis_part3_7.txt
"""
from __future__ import annotations

import json
import random
from collections import Counter, defaultdict

from kb import agentic_rag, config, flat_rag, graph_build, graph_rag, llm
from kb.benchmark import load_questions
from kb.crawl import load_pages

Q = {q["id"]: q for q in load_questions()}
rows = [json.loads(l) for l in (config.OUT / "bench_results.jsonl").read_text().splitlines()]
SYSTEMS = ["closed_book", "flat", "agentic", "wiki", "graph", "hybrid"]


def section(t):
    print(f"\n{'=' * 8} {t} {'=' * 8}")


# ------------------------------------------------------------------ Part 3: agentic traces
section("P3 agentic traces")
for qid in [r["id"] for r in rows if r["system"] == "agentic"]:
    pass
for qid in sorted({r["id"] for r in rows if r["system"] == "agentic"}):
    llm.reset_usage()
    out = agentic_rag.answer(Q[qid]["question"])
    u = llm.reset_usage()
    acts = " -> ".join(f"{t['action']}({t['arg'][:40]})" for t in out["trace"])
    last = out["trace"][-1] if out["trace"] else {}
    why = ("answer" if last.get("action") == "answer" else
           "stuck" if last.get("added") == [] else "max_steps")
    print(f"{qid} steps={out['steps']} sufficient={out['sufficient']} calls={u.calls} "
          f"tokens={u.input_tokens}/{u.output_tokens} stop={why} :: {acts}")

# ------------------------------------------------------------------ Part 5: graph stats
section("P5 graph stats")
g = graph_build.load()
print("nodes by type:", dict(Counter(d.get("type") for _, d in g.nodes(data=True)).most_common()))
by_layer = defaultdict(Counter)
for *_, d in g.edges(data=True):
    by_layer[d.get("layer")][d["relation"]] += 1
for layer, c in by_layer.items():
    print(f"edges layer={layer}: total={sum(c.values())} {dict(c.most_common())}")

# triple filter rates: replay the cached extraction replies (cache hits, no cost)
pages = load_pages()
raw_n = bad_rel = bad_ev = empty = kept = 0
for p in pages:
    prompt = (f"Title: {p['title']}\nSlug: {p['slug']}\n\n"
              f"Page markdown:\n{p['markdown'][:8000]}\n\nReturn the JSON array now.")
    data = llm.parse_json(llm.chat(prompt, system=graph_build.EXTRACT_SYSTEM, tier="strong", max_tokens=2000),
                          default=[])
    if isinstance(data, dict):
        data = data.get("triples") or [data]
    for t in data if isinstance(data, list) else []:
        if not isinstance(t, dict):
            continue
        raw_n += 1
        if not str(t.get("head") or "").strip() or not str(t.get("tail") or "").strip():
            empty += 1
        elif str(t.get("relation") or "").upper() not in graph_build.RELATIONS:
            bad_rel += 1
        elif not graph_build.evidence_ok(str(t.get("evidence") or ""), p["markdown"]):
            bad_ev += 1
        else:
            kept += 1
print(f"triples raw={raw_n} kept={kept} bad_relation={bad_rel} ({100 * bad_rel / max(1, raw_n):.1f}%) "
      f"bad_evidence={bad_ev} ({100 * bad_ev / max(1, raw_n):.1f}%) empty={empty}")
llm_edges = [(u, v, d) for u, v, d in g.edges(data=True) if d.get("layer") == "llm"]
print("sample llm triples:")
random.seed(3)
for u, v, d in random.sample(llm_edges, min(25, len(llm_edges))):
    print(f"  {g.nodes[u].get('label')} -[{d['relation']}]-> {g.nodes[v].get('label')} [{d['source']}] \"{d['evidence'][:100]}\"")

# ------------------------------------------------------------------ Part 6: q11 subgraph + hub ablation
section("P6 q11")
q11 = Q["q11"]["question"]
s = graph_rag.seeds(q11, g)
nodes, edges = graph_rag.expand(g, s, 2)
ctx, used = graph_rag.textualize(g, q11, nodes, edges)
print("seeds:", s[:12])
print(f"subgraph nodes={len(nodes)} edges={len(edges)}; pages in subgraph={sum(n.startswith('page:') for n in nodes)}")
print("passage pages:", used)
print("flat top-6:", flat_rag.answer(q11)["pages"])
old = graph_rag.HUB_DEGREE
graph_rag.HUB_DEGREE = 10 ** 9
n2, e2 = graph_rag.expand(g, s, 2)
ctx2, used2 = graph_rag.textualize(g, q11, n2, e2)
print(f"NO hub cut-off: nodes={len(n2)} edges={len(e2)}; passage pages={used2}")
print("NO hub answer:", flat_rag.generate(q11, ctx2)[:600])
graph_rag.HUB_DEGREE = old
hubs = sorted(((g.degree(n), n) for n in g if g.degree(n) > graph_rag.HUB_DEGREE), reverse=True)[:10]
print("hubs:", hubs)

# ------------------------------------------------------------------ Part 7
section("P7 per type")
types = sorted({r["type"] for r in rows})
for t in types:
    print(t, {s: round(sum(r["score"] for r in rows if r["system"] == s and r["type"] == t)
                       / max(1, sum(1 for r in rows if r["system"] == s and r["type"] == t)), 2) for s in SYSTEMS})
grp = ("multi_hop", "cross_component", "conflict")
print("multi+cross+conflict", {s: round(sum(r["score"] for r in rows if r["system"] == s and r["type"] in grp)
                                        / max(1, sum(1 for r in rows if r["system"] == s and r["type"] in grp)), 3)
                               for s in SYSTEMS})

section("P7 per question scores")
table = defaultdict(dict)
for r in rows:
    table[r["id"]][r["system"]] = r["score"]
for qid in sorted(table):
    print(qid, Q[qid]["type"], [table[qid].get(s) for s in SYSTEMS])

section("P7 recall high but wrong")
for r in rows:
    if r["recall"] == 1.0 and r["score"] < 1 and r["system"] != "closed_book":
        print(f"{r['system']} {r['id']} score={r['score']} :: {r['reason'][:140]}")

section("P7 cost per question")
cost = {}
for s in SYSTEMS:
    rs = [r for r in rows if r["system"] == s]
    cost[s] = {k: sum(r[k] for r in rs) / len(rs) for k in ("cost_usd", "input_tokens", "output_tokens", "calls",
                                                                "latency_s")}
    print(s, {k: round(v, 5) for k, v in cost[s].items()})
idx = json.loads((config.OUT / "index_costs.json").read_text())
print("index costs:", json.dumps(idx))
for s, key in (("wiki", "wiki"), ("graph", "graph"), ("hybrid", "graph")):
    for base in ("flat", "agentic"):
        saving = cost[base]["cost_usd"] - cost[s]["cost_usd"]
        ic = idx.get(key, {}).get("cost_usd", 0)
        be = f"{ic / saving:.0f} questions" if saving > 0 else "never (no per-query saving)"
        print(f"break-even {s} vs {base}: index ${ic:.3f}, saving/q ${saving:.5f} -> {be}")

section("P7 bootstrap 95% CI of accuracy difference")
ids = sorted(table)
random.seed(0)
for a, b in (("hybrid", "flat"), ("graph", "flat"), ("agentic", "flat"), ("wiki", "flat"), ("flat", "closed_book")):
    diffs = []
    for _ in range(1000):
        smp = [random.choice(ids) for _ in ids]
        diffs.append(sum(table[i][a] - table[i][b] for i in smp) / len(smp))
    diffs.sort()
    point = sum(table[i][a] - table[i][b] for i in ids) / len(ids)
    print(f"{a} - {b}: {100 * point:+.1f} pts, 95% CI [{100 * diffs[25]:+.1f}, {100 * diffs[974]:+.1f}]")

section("P7 answers for manual judge check")
for r in rows:
    if r["system"] == "flat" and r["id"] in ("q04", "q09", "q11", "q18", "q21"):
        print(f"--- {r['id']} score={r['score']} reason={r['reason']}\nEXPECTED: {Q[r['id']]['expected']}\n"
              f"ANSWER: {r['answer'][:900]}")
