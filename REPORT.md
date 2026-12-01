# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Hà Văn Khánh Đạt · **MSSV:** 2A202604074 · **Provider / model:** `LLM_PROVIDER=claude-cli`, `MODEL_STRONG=claude-sonnet-5-5`, `MODEL_FAST=claude-haiku-5-5`

> Với `claude-cli`, token là **ước lượng** (`len/4`) và giá là placeholder trong `.env` (strong 2/10, fast 0.1/0.5 USD/1M). So sánh tương đối giữa các hệ thống vẫn hợp lệ; số tuyệt đối thì không.

## 0. Đọc repo (mục 0.1)

1. **Công bằng:** mọi hệ thống gọi cùng `llm.chat()` và cùng `flat_rag.generate()` + `ANSWER_SYSTEM`, cùng model strong và `max_tokens`; chỉ *context* khác nhau. Cache hit vẫn cộng lại latency gốc nên chạy lại không "rẻ hơn". Token của thread con trong `llm.imap/pmap` được `_merge()` cộng vào `Usage` của thread gọi (thread-local), nên chi phí của một câu gồm cả các lời gọi song song.
2. **Metadata trang:** `url, title, section, prev, next, links, symbols` + body markdown, `slug` lấy từ tên file. `prev/next` → cạnh `NEXT` (Part 5) và `follow_links` (Part 3); `links` → `LINKS_TO` và `follow_links`; `symbols` → node `sym:`/`obj:`, cạnh `MENTIONS`/`MEMBER_OF` (Part 5), seed của GraphRAG (Part 6) và thống kê Part 1.
3. **Loại câu:** single_hop 13, multi_hop 4, cross_component 3, aggregation 2, unanswerable 2, conflict 1. Dự đoán trước khi chạy: flat thua ở `conflict` (q11: thấy một phía) và `multi_hop/cross_component` (cần 2 trang). Mục 7 cho thấy dự đoán chỉ đúng với `conflict`.

## 1. Khám phá corpus

| Section | timeline-js | timeline-react | examples | features | installing | basics | best-practices | integrations | about | graph-nexus | site |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Số trang | 24 | 21 | 13 | 12 | 10 | 8 | 7 | 6 | 5 | 3 | 1 |

Tổng 443.612 ký tự. Dài nhất: `graph-nexus-timeline-js-api` (41.246), `timeline-react-api` (34.757), `graph-nexus-api` (19.027). Ngắn nhất: `examples-teammessages` (105), `examples-projecttimeline` (119), `examples-servicemap` (121). **16 cặp gần trùng** (Jaccard shingle-5 ≥ 0,5), tất cả là `timeline-react-*` → `timeline-js-*` (ví dụ `entities` 0,85, `docs` 0,78, `api` 0,74). Top symbol: `Chart.load` (12 trang), `Chart.layout` (10), `Chart.foreground` (8), `Chart.setProperties/merge/options/expand`, `Graph.neighbours` (6). Chỉ 34/110 trang có `symbols`.

**Nhận xét:** (i) gần 1/5 corpus là bản sao React/JS, nên top-k dễ bị lấp bởi hai chunk gần như giống nhau; (ii) một câu trả lời thường rải trên 2–3 trang (q11 cần 3 trang: pdf-export, security, third-party-libraries); (iii) corpus *cố ý* mâu thuẫn (PDF "không phụ thuộc" vs "dùng PDFKit"), nên chunk-level retrieval lấy đúng trang vẫn có thể chỉ đưa ra một phía; (iv) độ dài trang chênh 400 lần, nên cắt cố định làm vỡ ngữ cảnh ở trang dài.

## 2. Chunking, BM25, flat RAG

`fixed`: 499 chunk; `heading`: 808 chunk. Recall trang gold trong top-6 trên **23 câu có gold** (`analysis/part1_2.py`): **fixed 92,0% · heading 93,5%**. Các câu khác nhau:

| Câu | Gold page | `fixed` top-6 có gold? (hạng đầu) | `heading` top-6 có gold? (hạng đầu) |
|---|---|---|---|
| q11 | pdf-export, about-security, third-party-libraries | 2/3 (#2) | **3/3 (#1)** |
| q06 | self-links, graph-centrality | 2/2 (#2) | 2/2 (**#1**) |
| q10 | 3d-view, map-mode | 1/2 (#3) | 1/2 (**#1**) |
| q13 | timeline-js-migration | 1/1 (#2) | 1/1 (**#1**) |
| q18 | deprecation-process, installing-upgrading | 1/2 (#2) | 1/2 (#4) |
| q07 | graph-centrality | 1/1 (#1) | 1/1 (#2) |

Heading thắng hoặc hoà ở 21/23 câu và đẩy trang gold lên hạng 1 thường xuyên hơn; fixed chỉ hơn ở q07, q18. **Breadcrumb** (`PDF Export > Dependencies`) đưa tên trang và tên section vào *mỗi* chunk, nên một đoạn ngắn kiểu "None. The writer is built in" vẫn khớp truy vấn "PDF export … library". **Tokenizer** tách `GraphNexus.webGLSupport` thành `graphnexus.webglsupport, graphnexus, webglsupport, graph, nexus, web, gl, support`, nên câu hỏi tự nhiên ("check WebGL support") khớp được tên API viết liền; không có bước này BM25 coi `webglsupport` là một token hiếm không bao giờ xuất hiện trong câu hỏi.

## 3. Agentic loop

| Câu | Số bước | Chuỗi hành động | Dừng vì |
|---|---|---|---|
| q01 (dừng ngay bước 1) | 1 | `answer()` | judge: sufficient |
| q13 (mở thêm trang) | 2 | `open_page(timeline-js-migration)` → `answer()` | judge: sufficient |
| q24 (unanswerable, có `follow_links`) | 4 | `search(license pricing)` → `search(license fee)` → `follow_links(installing-graph-nexus)` → `search(license terms)` | hết `max_steps`, sufficient=False → trả "does not cover" (điểm 1) |
| q25 (unanswerable) | 4 | `search(Svelte install)` → `open_page(examples)` → `open_page(timeline-js-getting-started)` → `answer()` | judge chọn answer → từ chối đúng (điểm 1) |

21/25 câu dừng ngay ở bước 1 (BM25 heading đã đủ); chỉ q13, q17, q24, q25 cần thêm hành động. **Chi phí:** agentic 2,32 lời gọi/câu vs flat 1,0; token vào 2.386 vs 1.117 (×2,1); latency 16,9 s vs 7,6 s (×2,2). Do judge chạy ở tier fast, chi phí tiền gần bằng flat ($0,0032 vs $0,0034). Lợi ích: +2 điểm % (q18: 0,5 → 1), bootstrap CI [+0, +6]. Đúng như Pi-Serini gợi ý: BM25 tốt + vòng lặp search/read đã đủ cho corpus này.

## 4. Compiled wiki

- 22 trang chủ đề, 16 trang near-duplicate bị loại khỏi facts, **39 dòng `CONFLICT:`** trong `data/wiki/_lint.md`. Dòng về PDF (topic `export`), nguyên văn: *"CONFLICT: PDF export needs no dependency because the PDF writer is built into Nexus [graph-nexus-features-pdf-export] vs PDF export uses PDFKit and can also use SVG-to-PDFKit [graph-nexus-integrations-third-party-libraries]"*.
- **Kiểm chứng trên trang gốc:** `graph-nexus-features-pdf-export.md` dòng 20 *"None. The PDF writer is built into Nexus, so there is nothing extra to install…"*; `graph-nexus-integrations-third-party-libraries.md` dòng 25 *"PDF export uses PDFKit and can also use SVG-to-PDFKit."*; `graph-nexus-about-security.md` dòng 27 *"Using PDF chart export requires importing PDFKit…"*. Mâu thuẫn là thật.
- Nhiều dòng `CONFLICT` khác là nhiễu (model tự ghi "probably compatible", "naming difference only"): ước lượng khoảng 1/3 là mâu thuẫn thật (PDF, Leaflet bundled vs phải load, tên gói `nexusgraph` vs `graph-nexus`, `showEventFolds`).
- **Chi phí index wiki:** 132 lời gọi (110 fast + 22 strong), 229.612 token vào / 81.835 ra, 1.698 s LLM, $0,65.

## 5. Knowledge graph

| Lớp | Quan hệ (số cạnh) | Tổng |
|---|---|---|
| deterministic | MENTIONS 434, LINKS_TO 347, MEMBER_OF 256, IN_SECTION 110, NEXT 95 | 1.242 |
| llm | CONFIGURED_BY 263, REQUIRES 241, PART_OF 185, DEFAULT_IS 99, ALTERNATIVE_TO 69, IGNORES 59, INCOMPATIBLE_WITH 46, REPLACED_BY 29 | 991 |
| derived | MENTIONED_IN 1.318, RELATED 732 | 2.050 |

Node (1.143): Symbol 266, Feature 233, Option 143, Value 112, Page 110, Method 77, Component 60, Library 50, Mode 41, Event 29, Section 11, Object 11. Bản `--no-llm`: 398 node / 1.398 cạnh.

- **Tỉ lệ triple bị loại:** sai ontology **0%**, sai evidence **0%** (991/991 triple thô được giữ; đếm lại bằng cách phát lại câu trả lời đã cache). Sonnet 5.5 bám ontology và trích nguyên văn rất tốt, nên bộ lọc không bắt được gì trong lần chạy này; nó vẫn cần thiết với model yếu hơn (test `test_extract_triples_validates` cho thấy nó loại đúng).
- **3 triple hữu ích:** `neighbours -[IGNORES]-> aggregate links` và `components -[IGNORES]-> aggregate links` [features-aggregate-links] (giới hạn ẩn, đúng loại câu multi-hop); `aggregateLinks -[CONFIGURED_BY]-> aggregateBy` [features-aggregate-links]; `heatmapDirection -[DEFAULT_IS]-> any` [timeline-js-heatmap].
- **Triple sai lọt lưới:** `Beta features -[ALTERNATIVE_TO]-> Alpha features` với evidence *"Some Beta features don't go through Alpha because they're already at an advanced stage…"*. Quote có thật trong trang nên `evidence_ok` cho qua, nhưng quote **không chứng minh** quan hệ (Beta là giai đoạn sau Alpha, không phải thay thế). Bộ lọc chỉ kiểm "quote tồn tại", không kiểm "quote suy ra được triple". Tương tự `Organic -[PART_OF]-> Layout in 3D` lấy evidence là một danh sách tên layout.

## 6. GraphRAG

- **q11:** seed = `ent:pdf export`, `ent:nexus` + 3 trang BM25 (third-party-libraries, about-security, basics-architecture). Expand 2 hop: 260 node / 565 cạnh, 58 trang. Passage đưa vào context: **pdf-export, graph-nexus, …plain-javascript, …rollup, third-party-libraries, about-security**, đủ 3 trang gold. Top-6 của flat cũng có đủ 3 trang gold (recall 1,0) nhưng flat chỉ được 0,5: câu trả lời chọn phe PDFKit. Graph/hybrid được 1,0 vì các fact `PDF export -[REQUIRES]-> PDFKit` [security] đặt cạnh passage "None. The PDF writer is built in" [pdf-export] làm mâu thuẫn lộ ra rõ.
- **Bỏ hub cut-off** (`HUB_DEGREE=∞`): subgraph tăng 260 → 416 node, 565 → 1.118 cạnh (×2), nhưng 6 trang passage giữ nguyên và câu trả lời vẫn nêu mâu thuẫn, vì `MAX_FACTS=40` và xếp hạng `_edge_score` lọc bớt nhiễu. Hub lớn nhất: `page:graph-nexus-api-signatures` (bậc 202), `basics-map-mode` (131), `basics-combos` (122). Không có cut-off, chi phí duyệt tăng gấp đôi và mọi câu đi qua `api-signatures` đều kéo về hàng trăm symbol không liên quan.

## 7. Benchmark

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|
| closed_book | 10% | 0% | 9.90 | 1.0 | 47 / 178 | 0.0019 | 0 |
| flat | 94% | 93% | 7.58 | 1.0 | 1117 / 119 | 0.0034 | 0 |
| agentic | 96% | 92% | 16.87 | 2.3 | 2386 / 167 | 0.0032 | 0 |
| wiki | 86% | 98% | 7.25 | 1.0 | 3157 / 114 | 0.0075 | 0 |
| graph | 86% | 88% | 7.64 | 1.0 | 2830 / 116 | 0.0068 | 0 |
| hybrid | 90% | 98% | 7.41 | 1.0 | 3003 / 126 | 0.0073 | 0 |

Index một lần: wiki $0,65 (132 lời gọi), graph $0,78 (110 lời gọi), global summaries $0,16 (13 lời gọi).

1. **Thắng theo loại câu.** *single_hop* (n=13): flat = agentic = 100%, wiki/graph 81%, vì context tổng hợp làm loãng chi tiết: q22 wiki 0 điểm (trang wiki không giữ giá trị trả về cụ thể của `getAggregateInfo`), q03 graph/hybrid 0 điểm (40 fact về `chart.layout` lấn át passage "organic là mặc định", model trả "not covered"). *conflict* (q11): wiki = graph = hybrid = 100% vs flat/agentic 50%, vì chỉ cấu trúc biên dịch/đồ thị đặt hai phía cạnh nhau. *multi_hop*: agentic và wiki 100% (q18: agentic tự search thêm; wiki gom deprecation + upgrading vào một topic) vs flat 88%. *aggregation*: wiki 100% (q07 liệt kê đủ betweenness/PageRank/eigencentrality nhờ facts đã chuẩn hoá) vs còn lại 75%. *cross_component*: mọi hệ thống có retrieval 100% trừ wiki 67%. Gộp `multi_hop + cross_component + conflict`: flat 87,5%, graph 93,8% (+6,3 điểm, **không đạt** ngưỡng +15 của bonus), hybrid 87,5%.
2. **Recall không giải thích hết accuracy.** wiki và hybrid có recall cao nhất (98%) nhưng accuracy thấp hơn flat (86%, 90% vs 94%). 16 trường hợp recall = 1 mà điểm < 1, ví dụ flat q11 (đủ 3 trang, chọn một phe), graph q03 (đúng trang nhưng bị nhiễu fact), wiki q22 (trang wiki trích đúng nguồn nhưng mất chi tiết). Recall đo *trang nào được nhìn thấy*, không đo *đoạn văn nào thực sự nằm trong context* và model đọc ra sao.
3. **Điểm hoà vốn.** Công thức: `N = chi phí index / (cost/q của baseline − cost/q của hệ thống)`. Wiki/graph/hybrid đắt hơn flat **mỗi câu** ($0,0068–0,0075 vs $0,0034) vì context gấp 2,5–2,8 lần, nên mẫu số âm và **không bao giờ hoà vốn về tiền**. Index chỉ "đáng" về chất lượng: nó sửa được 1 câu conflict (+0,5 điểm/câu). Với corpus 25 câu này, $0,78 index graph đổi lấy +0,5 điểm ở q11 nhưng mất 2,5 điểm ở single_hop.
4. **Kiểm tra tay 5 câu (flat):** q04 (1,0), q09 (1,0), q11 (0,5), q18 (0,5), q21 (1,0). Đồng ý **5/5**. q11 đúng là chọn một phe; q18 thiếu "major release khoảng 1 lần/năm" và tự suy ra mốc 2027-06-01. **Thiên lệch có thể có:** judge cùng model với generator (Sonnet 5.5) nên có thể ưu tiên văn phong của chính nó (self-preference, Panickssery et al. 2024) và câu trả lời dài, nhiều trích dẫn (verbosity bias, Zheng et al. 2023). Câu dạng "the documentation does not cover this" ở câu answerable luôn bị chấm 0, nên judge phạt nặng sự thận trọng; điều này làm wiki/graph thiệt hơn flat.
5. **Ý nghĩa thống kê (bootstrap 1.000 lần, 25 câu):** agentic − flat +2,0 điểm, CI 95% [+0, +6]; hybrid − flat −4,0 [−14, +4]; graph − flat −8,0 [−20, +6]; wiki − flat −8,0 [−22, +4]; flat − closed_book +84 [+74, +94]. Chỉ khoảng cách retrieval vs không retrieval là chắc chắn; mọi khác biệt giữa các hệ thống có retrieval đều có CI chứa 0.

**Bonus: global summaries.** Louvain trên đồ thị ngữ nghĩa (bỏ cạnh cấu trúc và `page:site`, cạnh llm trọng số ×2) → 13 cộng đồng có ≥ 2 trang (kích thước 38, 18, 11, 10, 6, 6, 4, 4, 3, 2, 2, 2, 2), mỗi cộng đồng một tóm tắt (strong). Trả lời theo kiểu global search: BM25 chọn 4 tóm tắt + chunk tốt nhất của mỗi cộng đồng (`kb/global_summaries.py`). Trên 2 câu `aggregation`: global 75% = flat 75% = graph 75% (q21 cả ba được 1; q07 cả ba được 0,5 vì thiếu betweenness). Wiki đạt 100% ở q07 vì có topic `graph-analysis` riêng. Câu aggregation ở đây chỉ gom trong **một** trang (centrality, webgl), nên tóm tắt cộng đồng không có lợi thế; global search sẽ có ích với câu thật sự toàn corpus ("các tính năng nào cần plugin bên thứ ba?").

**Giới hạn:** 25 câu (1 câu conflict, 2 câu aggregation), một lần chạy, không đặt temperature (Claude 5.x không cho chỉnh). Judge cùng model với generator. Token là ước lượng `len/4` do dùng `claude-cli`, giá là placeholder. Kết luận về chi phí chỉ đúng *tương đối*.

## 8. Khuyến nghị

> *"Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn **flat RAG trên heading chunks + BM25** làm mặc định, bọc trong **vòng lặp agentic** cho câu khó, vì nó đạt 94–96% với chi phí/câu thấp nhất ($0,0032–0,0034) và không cần index LLM."*

Graph/wiki không thắng về độ chính xác tổng (86–90%, CI chứa 0) và không bao giờ hoà vốn về tiền vì context mỗi câu lớn gấp 2,5 lần. Nhưng chúng là cách duy nhất bắt được mâu thuẫn (q11: 100% vs 50%), và `_lint.md` của wiki (39 dòng CONFLICT, trong đó có lỗi tài liệu thật như PDF/PDFKit, `nexusgraph` vs `graph-nexus`) có giá trị như một công cụ **QA tài liệu** chạy offline, không phải như hệ thống hỏi đáp. Nếu dùng graph khi trả lời, nên dùng hybrid và ưu tiên passage trước fact, vì 40 fact làm loãng câu single-hop (q03).
