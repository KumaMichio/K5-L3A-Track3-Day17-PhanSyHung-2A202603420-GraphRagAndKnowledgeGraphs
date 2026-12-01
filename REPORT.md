# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Phan Sỹ Hùng · **MSSV:** 2A202603420 · **Provider / model:** `LLM_PROVIDER=openai` (client OpenAI-compatible, `OPENAI_BASE_URL=https://openrouter.ai/api/v1`), `MODEL_STRONG=openai/gpt-4.1-nano`, `MODEL_FAST=openai/gpt-4.1-nano`

## 0. Đọc repo (mục 0.1)

1. `run_one` cho mọi hệ thống cùng 25 câu, cùng generator (`MODEL_STRONG`) và cùng judge. `reset_usage()` được gọi trước và sau hệ thống, rồi lại sau judge, nên số liệu không tính judge. Bộ đếm token là `threading.local`, và `llm.imap` cộng token của các thread con vào bộ đếm của thread gọi (`_merge` dưới `_lock`).
2. Front matter gồm `url, title, section, prev, next, links, symbols`. Ở phần 5 (`deterministic_layer`), `prev/next` tạo cạnh `NEXT`, `links` tạo `LINKS_TO`, `symbols` tạo `MENTIONS`. `links` còn được `follow_links` của agentic dùng.
3. 13 `single_hop`, 4 `multi_hop`, 3 `cross_component`, 2 `aggregation`, 2 `unanswerable`, 1 `conflict`. Dự đoán: flat thua ở `conflict` và `multi_hop`. Thực tế (mục 7): flat hoà ở `multi_hop` (88%), còn `conflict` thì mọi hệ thống đều kém.

## 1. Khám phá corpus

| Section | Số trang | | Section | Số trang |
|---|---|---|---|---|
| timeline-js | 24 | | best-practices | 7 |
| timeline-react | 21 | | integrations | 6 |
| examples | 13 | | about | 5 |
| features | 12 | | graph-nexus | 3 |
| installing | 10 | | site | 1 |
| basics | 8 | | **Tổng** | **110** |

Trang dài nhất / ngắn nhất: `timeline-js-api` (41 246 ký tự) / `examples-teammessages` (105 ký tự); trung vị 2 841 ký tự · Số cặp gần trùng (Jaccard 5-gram ≥ 0,5): 17, trong đó 16 là cặp `timeline-js` ↔ `timeline-react` · Top symbol: `Chart.load` (12 trang), `Chart.layout` (10), `Chart.foreground` (8); 266 symbol, 76 trang không có symbol nào.

Nhận xét: các cặp js/react gần như trùng nhau (`handling-time` 0,98) nên top-k dễ bị lấp bởi hai bản của cùng một nội dung. Thông tin bị trải trên nhiều trang ("pdf" trên 12 trang, "map mode" trên 16). Dữ kiện PDF nằm trên 3 trang mâu thuẫn nhau (`features-pdf-export` nói không cần thư viện, `about-security` và `integrations-third-party-libraries` nói cần PDFKit), nên một chunk đơn lẻ không đủ để trả lời đúng.

## 2. Chunking, BM25, flat RAG

| Câu hỏi | Gold page | `fixed` top-6 có gold? | `heading` top-6 có gold? |
|---|---|---|---|
| q01 (single_hop) | `integrations-webgl` | 1/1 | 1/1 |
| q03 (single_hop) | `basics-layout-basics` | 1/1 | 1/1 |
| q06 (multi_hop) | `features-self-links`, `features-graph-centrality` | 2/2 | 2/2 |
| q10 (cross_component) | `features-3d-view`, `basics-map-mode` | 1/2 | 1/2 |
| q11 (conflict) | `features-pdf-export`, `about-security`, `integrations-third-party-libraries` | 2/3 | 3/3 |
| q12 (single_hop) | `features-pdf-export` | 1/1 | 1/1 |
| **Tổng** | 10 gold pages | **8/10** | **9/10** |

(Slug rút gọn, bỏ tiền tố `graph-nexus-`.)

Trên q11, heading chunking lấy đủ 3/3 trang gold (fixed: 2/3), nhưng `features-pdf-export` chỉ đứng thứ 6. Breadcrumb giúp khi trùng từ với câu hỏi: `PDF Export` của chunk `features-pdf-export#0` khớp "PDF" và "export". Breadcrumb như `Architecture > Security` thì không thêm từ nào có ích. Heading chunk ngắn và tập trung hơn (`third-party-libraries#2` dài 398 ký tự, khớp 6 từ khoá, so với khoảng 1 200 ký tự ở fixed), nên được BM25 chấm cao hơn nhờ chuẩn hoá độ dài. Fixed chunking còn cắt ngang từ (`about-security#1` bắt đầu bằng "cult for malicious agents…"). Tokenizer tách camelCase và dấu chấm (`setMapMode` → set, map, mode; `chart.layout` → chart, layout), nhờ đó câu hỏi "map mode" khớp được với identifier.

## 3. Agentic loop

### 3.1 Trace

| Câu | Phiên bản | Số bước | Chuỗi hành động | Dừng vì |
|---|---|---|---|---|
| q01 (dừng ngay bước 1) | v0 | 1 | `answer` | judge: sufficient=True |
| q10 (cross_component) | v1 | 3 | `search("map mode interaction with 3D view")` → `open_page(features-3d-view)` → `open_page(features-3d-view)` | lặp lại hành động (repeated_action) |
| q23 (multi_hop) | v1 | 4 | `open_page(layout-basics)` → `search` → `open_page(basics-combos)` → `search` | hết `max_steps` |
| q24 (unanswerable) | v1 | 3 | `search` → `search` → `search` | không có bằng chứng mới (no_new_evidence) |
| (phải `follow_links`) | v0, v1, v2 | – | không câu nào dùng `follow_links` (0/6, 0/7, 0/7) | – |

Nhận xét: q01 dừng ngay vì search đầu đã đủ. q10 bị `repeated_action` chặn khi mở lại cùng trang. q23 hết `max_steps`. q24 từ chối trả lời sau 3 lần search không có gì mới, đúng với câu không có trong tài liệu. Judge không lần nào chọn `follow_links`.

### 3.2 Ảnh hưởng của prompt judge (7 câu multi_hop / cross_component: q06, q09, q10, q14, q17, q18, q23)

| | v0 (prompt gốc) | v1 (prompt mới) | v2 (v1 + kiểm tra slug, chặn mở lại trang) |
|---|---|---|---|
| Dùng `open_page` | 0/6 | 5/7 | 2/7 |
| Dùng `follow_links` | 0/6 | 0/7 | 0/7 |
| Judge kết luận `sufficient=True` | 2/6 | 2/7 | 0/7 |
| Search lặp y hệt | 2 (q14, q17) | 0 | 3 (q06, q14, q18) |
| `open_page` lặp lại cùng trang | 0 | 3 (q09, q10, q18) | 0 |
| Slug bịa (judge tự tạo) | 0 | 1 (q17: `about-beta-features`) | 0 |
| q10 | từ chối trả lời | trả lời | từ chối trả lời |
| Lời gọi LLM trung bình / câu | ~2,7 (ước tính) | 3,0 | 3,7 |

Phiên bản dùng cho benchmark: **v1** (prompt trong `kb/agentic_rag.py`). Đây là phiên bản duy nhất trả lời được q10, và rẻ hơn v2 (3,0 so với 3,7 lời gọi mỗi câu).

Nhận xét: prompt chỉ chuyển kiểu lỗi chứ không xoá được lỗi. v1 làm judge dùng `open_page` (0/6 lên 5/7) nhưng sinh vòng lặp mở lại cùng trang và một slug bịa. v2 chặn được hai lỗi đó, nhưng sự lặp lại chuyển sang search, và `sufficient` còn 0/7.

### 3.3 Chi phí so với flat (phiên bản v1)

| Câu | flat: lời gọi / token vào / USD | agentic: lời gọi / token vào / USD | Khác biệt câu trả lời |
|---|---|---|---|
| q01 | 1 / 550 / 0,00007 | 3 / 3905 / 0,00044 | giống nhau |
| q10 | 1 / 1103 / 0,00013 | 4 / 7520 / 0,00083 | flat rào đón, agentic khẳng định "map mode is always 2D" |
| q24 | 1 / 906 / 0,00009 | 4 / 5734 / 0,00062 | cả hai từ chối đúng |

Giá 0,10 / 0,40 USD mỗi 1M token. Trên toàn benchmark, agentic dùng 2,7 so với 1,0 lời gọi/câu, ≈3,9× token vào, ≈3,6× chi phí, độ trễ 4,01 so với 1,80 s, nhưng accuracy bằng nhau (88%).

## 4. Compiled wiki

### 4.1 Các lần build

| | Build 1 | Build 2 (`page_notes` có retry) | Build 3 (hiện tại, dùng cho benchmark) |
|---|---|---|---|
| Trang / chủ đề / bản gần trùng | 110 / 22 / 16 | 110 / 22 / 16 | 110 / 22 / 16 |
| Trang có ghi chú rỗng (`facts: []`) | 20 / 110 (18%) | 1 / 110 (`basics-events-basics`) | 2 / 110 (`best-practices-asynchronous-javascript`, `features-chart-export`) |
| Dòng `CONFLICT:` | 4 (cả 4 đều sai) | 0 | 2 (đều về múi giờ, không phải mâu thuẫn thật) |
| Mâu thuẫn PDF thật được phát hiện | không | không | không |
| Lời gọi LLM | 122 | 148 | 154 |
| Token vào / ra | 215 391 / 42 981 | 263 172 / 48 368 | 270 816 / 49 690 |
| Chi phí index (USD, giá 0,10 / 0,40) | 0,0387 | 0,0456 | 0,047 (ghi trong `out/index_costs.json`) |

Ghi chú rỗng ở build 1 là do model fast trả JSON hỏng (quên đóng mảng `facts`), nên `parse_json` trả `{}`. Trong 20 trang bị mất có `about-security`.

### 4.2 Dòng `CONFLICT:`

Build 1: 4 dòng, cả 4 đều sai (hai vế không mâu thuẫn, hoặc chỉ là "None found"). Build 2: không có dòng nào. Build 3: 2 dòng trong bài **time**, về múi giờ, hai vế không loại trừ nhau. Không build nào có dòng về PDF.

### 4.3 Mâu thuẫn PDF trên trang gốc (`data/raw/`)

`features-pdf-export` (dòng 20): "None. The PDF writer is built into Nexus" · `about-security` (dòng 27): "requires importing PDFKit" · `integrations-third-party-libraries` (dòng 25): "PDF export uses PDFKit".

Ở cả build 2 và 3, hai phía nằm ở hai bài khác nhau: `export.md` ghi "no external dependencies", còn `dependencies-security.md` ghi "PDF export requires PDFKit". Không bài nào ghi `CONFLICT`. Lệnh `--ask "Does PDF export need a third-party library?"` lấy về cả hai bài nhưng chỉ trả lời "không có dependency".

Nhận xét: mâu thuẫn chỉ được tìm *bên trong một bài chủ đề*, mà bước định tuyến đã đưa hai phía vào hai bài khác nhau, nên không lời gọi compile nào thấy cả hai cùng lúc. Ở build 1, phía `about-security` còn mất hẳn vì ghi chú rỗng. Chi phí index tăng 21% (0,0387 lên 0,047 USD) giảm được ghi chú rỗng nhưng không giúp tìm ra mâu thuẫn: chất lượng phụ thuộc vào cách gom nhóm, không phụ thuộc vào số tiền bỏ ra.

## 5. Knowledge graph

| Loại node / quan hệ | Số lượng | Lớp |
|---|---|---|
| Node: Symbol 266 · Feature 258 · Value 173 · Method 140 · Option 111 · Page 110 · Component 62 · Library 48 · Event 36 · Mode 23 · Section 11 · Object 11 | **1 249** | – |
| `MENTIONS` 434 · `LINKS_TO` 347 · `MEMBER_OF` 256 · `IN_SECTION` 110 · `NEXT` 95 | **1 242** | deterministic |
| `MENTIONED_IN` 1 263 · `RELATED` 628 | **1 891** | derived |
| `REQUIRES` 328 · `PART_OF` 285 · `DEFAULT_IS` 115 · `CONFIGURED_BY` 103 · `INCOMPATIBLE_WITH` 27 · `ALTERNATIVE_TO` 10 · `IGNORES` 9 · `REPLACED_BY` 7 | **884** | llm |
| **Tổng cạnh** | **4 017** | |

Chi phí build graph: 111 lời gọi, 155 635 / 71 592 token, 0,0442 USD.

- Tỉ lệ triple bị loại (trên 1 077 triple LLM đề xuất, 884 được giữ): sai ontology **16,6%** (sai kiểu entity 13,4%, sai quan hệ 3,2%), sai evidence **1,1%**, thiếu trường 0,2%.
- 3 triple hữu ích nhất: `Map mode -[INCOMPATIBLE_WITH]-> view3d` (fact chính của câu 3D view + map mode) · `PDF Export -[REQUIRES]-> PDFKit` (một phía của q11) · `Nexus -[DEFAULT_IS]-> WebGL (default)`.
- Triple sai lọt qua bộ lọc: `3D view -[PART_OF]-> features`, evidence `"Features\n\n 3D View"`. Chuỗi này đúng là có trên trang nên qua được bộ kiểm tra evidence, nhưng nó chỉ là tiêu đề menu, không phải một phát biểu. Tương tự, `Nexus -[REQUIRES]-> No third-party runtime dependencies` cũng lọt: ontology không có quan hệ "không phụ thuộc".

## 6. GraphRAG

- q11: 6 trang của graph (`about-security`, `basics-architecture`, `basics-loading-data`, `features-pdf-export`, `about-accessibility`, `integrations-third-party-libraries`) có đủ 3/3 trang gold. Top-6 của flat cũng đủ 3/3, chỉ khác 3 trang không liên quan (`graph-nexus`, `features-chart-export` thay cho `basics-loading-data`, `about-accessibility`).
- Bỏ hub cut-off: subgraph tăng từ 259 node / 461 cạnh lên 469 / 1 015, nhưng context chỉ tăng từ 2 558 lên 2 598 token, với cùng các trang đó (do `MAX_FACTS` / `MAX_PAGES` giới hạn). Hai câu trả lời gần như giống nhau ("requires PDFKit"), và cả hai đều chỉ chọn một phía.

## 7. Benchmark

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|
| closed_book | 46% | 0% | 1.60 | 1.0 | 52 / 70 | 0.0000 | 0 |
| flat | 88% | 93% | 1.80 | 1.0 | 1000 / 59 | 0.0001 | 0 |
| agentic | 88% | 92% | 4.01 | 2.7 | 3922 / 127 | 0.0004 | 0 |
| wiki | 74% | 83% | 1.64 | 1.0 | 1732 / 43 | 0.0002 | 0 |
| graph | 86% | 86% | 1.97 | 1.0 | 2440 / 58 | 0.0003 | 0 |
| hybrid | 84% | 98% | 1.72 | 1.0 | 2580 / 58 | 0.0003 | 0 |

| type | closed_book | flat | agentic | wiki | graph | hybrid |
|---|---|---|---|---|---|---|
| aggregation (n=2) | 0% | 100% | 50% | 75% | 75% | 50% |
| conflict (n=1) | 50% | 50% | 50% | 0% | 0% | 0% |
| cross_component (n=3) | 67% | 100% | 100% | 100% | 100% | 100% |
| multi_hop (n=4) | 50% | 88% | 88% | 50% | 75% | 88% |
| single_hop (n=13) | 38% | 85% | 92% | 77% | 92% | 88% |
| unanswerable (n=2) | 100% | 100% | 100% | 100% | 100% | 100% |

1. **Thắng theo loại câu** (bảng trên): flat thắng hoặc hoà ở mọi loại, trừ `single_hop`, nơi agentic và graph hơn nhờ q13 (flat 0, agentic/graph 1). Không hệ thống nào làm tốt q11 (`conflict`): graph được 0 dù context chứa cả hai phía của mâu thuẫn. **Bootstrap 95% CI** (10 000 lần lấy mẫu lại theo câu hỏi, có ghép cặp): graph − flat = −0,02 [−0,12; +0,10], hybrid − flat = −0,04 [−0,18; +0,10], agentic − flat = 0,00 [−0,12; +0,12], wiki − flat = −0,14 [−0,28; −0,02]. Chỉ khoảng cách của wiki là có ý nghĩa thống kê.
2. **Recall và accuracy:** recall chỉ giải thích được khoảng cách giữa closed_book và phần còn lại. Hybrid có recall cao nhất (98%) nhưng thấp hơn flat ở q07 (0 so với 1) và q22 (0,5 so với 1): context dài hơn (2 580 so với 1 000 token) thêm nhiễu. q11 và q17 sai ở mọi hệ thống dù đã lấy đủ trang gold.
3. **Hoà vốn** = chi phí index ÷ (cost/q của flat − cost/q của hệ thống). Wiki (0,000191) và graph (0,000268 USD/câu) đều đắt hơn flat (0,000123), nên mẫu số âm và không bao giờ hoà vốn.
4. **Kiểm tra tay 5 câu:** đồng ý với judge **…/5** *(TODO: tự chấm 5 câu, nên gồm q11 flat so với graph)*. Judge chấm q11 không nhất quán: flat và graph đưa ra cùng một câu trả lời một phía, nhưng flat được 0,5 (đúng rubric) còn graph được 0. Judge cùng model với generator nên có thể bỏ sót lỗi mà chính nó cũng hay mắc (q17).

Giới hạn: chỉ 25 câu (`conflict` n=1), mỗi cấu hình chạy 1 lần, nên các CI rộng khoảng ±0,1. Giá là giá thật của OpenRouter, nhưng không tính chi phí judge. `unanswerable` đạt 100% một phần nhờ shortcut `ABSTAIN`.

## 8. Khuyến nghị

> *"Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn **flat RAG** (heading chunking + BM25) vì trên corpus này nó đạt accuracy cao nhất (88%) với chi phí và số lời gọi thấp nhất."*

Agentic, graph và hybrid không vượt flat (CI của chênh lệch đều chứa 0), trong khi tốn gấp 2–4 lần mỗi câu, cộng thêm khoảng 0,045 USD tiền index. Wiki còn kém hơn flat một cách có ý nghĩa (−14 điểm). Điểm yếu thật sự là mâu thuẫn giữa các trang (q11), và không hệ thống nào xử lý được, nên một bước kiểm tra mâu thuẫn rẻ lúc index đáng đầu tư hơn graph hay wiki. Chỉ nên cân nhắc lại graph khi corpus lớn hơn nhiều và có nhiều câu hỏi đa bước.
