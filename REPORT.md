# Báo cáo Lab Day 17 — Agent Knowledge Base

> Sao chép tệp này thành `REPORT.md` ở gốc repo. Tối đa 4 trang. Mỗi nhận định nên dẫn về một con số hoặc một câu hỏi cụ thể (`q11`, `q14`…).

**Họ tên:** … · **MSSV:** … · **Provider / model:** `LLM_PROVIDER=…`, `MODEL_STRONG=…`, `MODEL_FAST=…`

## 0. Đọc repo (mục 0.1)

1. Vì sao benchmark công bằng giữa các hệ thống? Token của các thread song song được cộng vào đâu?
2. Metadata của một trang trong `data/raw/`; `prev/next`, `links`, `symbols` dùng ở phần nào?
3. Các loại câu hỏi trong `questions.json`; loại nào bạn đoán flat RAG sẽ thua (ghi lại để đối chiếu ở mục 7)?

## 1. Khám phá corpus

| Section | Số trang |
|---|---|
| … | … |

Trang dài nhất / ngắn nhất: … · Số cặp gần trùng: … · Top symbol: …

Nhận xét (2–4 câu): đặc điểm nào làm chunk-level retrieval khó?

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

Phân tích chi tiết trên q11 (*"Does PDF export in Nexus require any third-party library?"*):

**1. Tại sao Heading Chunking cho kết quả tốt hơn?**

Cả Fixed Chunking và Heading Chunking đều truy xuất được ba trang giống nhau trong top 3: Architecture, Security và Third-party Libraries. Tuy nhiên, Heading Chunking trả về các section cụ thể và sát với nội dung câu hỏi hơn, thay vì những đoạn nội dung rộng như Fixed Chunking.

Đặc biệt, trang nói về PDF Export chỉ xuất hiện ở vị trí thứ 6 trong kết quả Heading Chunking. Điều này cho thấy Heading Chunking có cải thiện khả năng truy xuất, nhưng vẫn chưa đưa được đầy đủ thông tin liên quan đến mâu thuẫn lên những vị trí đầu tiên.

**2. Breadcrumb hỗ trợ BM25 như thế nào?**

Breadcrumb giúp cải thiện khả năng tìm kiếm khi các từ trong breadcrumb trùng với từ khóa của câu hỏi.

Ví dụ, câu hỏi có các từ PDF và export, trong khi breadcrumb của chunk `graph-nexus-features-pdf-export#0` là `PDF Export`. Cả hai từ khóa đều khớp trực tiếp, giúp chunk này xuất hiện trong top 6 của Heading Chunking.

Tuy nhiên, không phải breadcrumb nào cũng có ích. Trong top 3, những breadcrumb như `Architecture > Security` hoặc `Runtime dependencies` gần như không bổ sung từ khóa phù hợp với câu hỏi, vì câu hỏi không chứa các từ security hay dependencies.

Ngoài ra, độ dài chunk cũng ảnh hưởng đến điểm BM25. Chunk `third-party-libraries#2` của Heading Chunking chỉ dài khoảng 398 ký tự nhưng khớp với 6 từ khóa trong câu hỏi. Trong khi đó, chunk tương ứng của Fixed Chunking dài khoảng 1.200 ký tự. Nhờ cơ chế chuẩn hóa độ dài của BM25, một chunk ngắn và tập trung vào nội dung liên quan có thể được xếp hạng cao hơn chunk dài chứa lượng thông tin ít tập trung hơn.

**3. Ảnh hưởng của cách chia chunk đến tính toàn vẹn nội dung**

Fixed Chunking chia tài liệu theo số lượng ký tự cố định mà không quan tâm đến cấu trúc heading, câu văn hay ranh giới giữa các section. Vì vậy, nội dung có thể bị cắt giữa chừng, khiến chunk mất đi một phần ngữ cảnh.

Ví dụ, chunk `graph-nexus-about-security#1` của Fixed Chunking bắt đầu bằng cụm "cult for malicious agents...". Đây thực chất là phần cuối của một từ bị cắt bởi ranh giới chunk trước đó.

Ngược lại, Heading Chunking chia tài liệu dựa trên cấu trúc heading của Markdown, giúp giữ nội dung trong từng section có tổ chức và ngữ cảnh rõ ràng hơn. Điều này giúp các chunk dễ hiểu và có ý nghĩa hơn khi được truy xuất.

**4. Tác dụng của Tokenizer**

Tokenizer có khả năng tách các từ trong identifier theo quy tắc camelCase và các dấu phân cách. Ví dụ, `setMapMode` được tách thành set, map, mode, còn `chart.layout` được tách thành chart, layout.

Nếu không có bước tách này, câu hỏi chứa cụm từ map mode sẽ khó khớp với identifier `setMapMode`, vì BM25 chủ yếu dựa trên sự trùng khớp giữa các token. Việc tách identifier giúp tăng khả năng tìm thấy những nội dung liên quan dù cách viết trong câu hỏi và tài liệu khác nhau.

## 3. Agentic loop

### 3.1 Trace

| Câu | Phiên bản | Số bước | Chuỗi hành động | Dừng vì |
|---|---|---|---|---|
| q01 (dừng ngay bước 1) | v0 | 1 | `answer` | judge: sufficient=True |
| q10 (cross_component) | v1 | 3 | `search("map mode interaction with 3D view")` → `open_page(features-3d-view)` → `open_page(features-3d-view)` | lặp lại hành động (repeated_action) |
| q23 (multi_hop) | v1 | 4 | `open_page(layout-basics)` → `search` → `open_page(basics-combos)` → `search` | hết `max_steps` |
| q24 (unanswerable) | v1 | 3 | `search` → `search` → `search` | không có bằng chứng mới (no_new_evidence) |
| (phải `follow_links`) | v0, v1, v2 | – | không câu nào dùng `follow_links` (0/6, 0/7, 0/7) | – |

<!-- TODO: nhận xét về các trace -->

### 3.2 Ảnh hưởng của prompt judge (7 câu multi_hop / cross_component: q06, q09, q10, q14, q17, q18, q23)

| | v0 (prompt gốc) | v1 (prompt mới) | v2 (v1 + kiểm tra slug, chặn mở lại trang) |
|---|---|---|---|
| Dùng `open_page` | 0/6 | 5/7 | 2/7 |
| Dùng `follow_links` | 0/6 | 0/7 | 0/7 |
| Judge kết luận `sufficient=True` | 2/6 | 2/7 | 0/7 |
| Search lặp y hệt | 2 (q14, q17)¹ | 0 | 3 (q06, q14, q18) |
| `open_page` lặp lại cùng trang | 0 | 3 (q09, q10, q18) | 0 |
| Slug bịa (judge tự tạo) | 0 | 1 (q17: `about-beta-features`) | 0 |
| q10 | từ chối trả lời | trả lời | từ chối trả lời |
| Lời gọi LLM trung bình / câu | ~2,7² | 3,0 | 3,7 |

(v0 chạy trên 6 câu, chưa có q10; dòng q10 của v0 lấy từ lần chạy riêng.)
¹ So sánh trên 40 ký tự đầu của query. ² Ước tính từ số bước (10 lời gọi judge + 6 lời gọi generate cho 6 câu); v1 và v2 là số đo thực.

Phiên bản dùng cho benchmark: <!-- TODO: chọn v0/v1/v2 và lý do -->

<!-- TODO: nhận xét về ảnh hưởng của prompt -->

### 3.3 Chi phí so với flat (phiên bản v1)

| Câu | Hệ thống | Lời gọi LLM | Token vào / ra | Chi phí (USD) | Câu trả lời |
|---|---|---|---|---|---|
| q01 | flat | 1 | 550 / 32 | 0,00003 | `GraphNexus.webGLSupport()` |
| q01 | agentic | 3 | 3905 / 127 | 0,00022 | giống flat |
| q10 | flat | 1 | 1103 / 58 | 0,00007 | trả lời có rào đón ("không nói rõ, nhưng map mode luôn 2D…") |
| q10 | agentic | 4 | 7520 / 199 | 0,00042 | khẳng định "No, map mode is always 2D…" |
| q24 | flat | 1 | 906 / 8 | 0,00005 | từ chối trả lời ✓ |
| q24 | agentic | 4 | 5734 / 124 | 0,00031 | từ chối trả lời ✓ |

Model: `openai/gpt-4.1-nano` qua OpenRouter cho cả hai tier, giá 0,05 / 0,20 USD mỗi 1M token.

Agentic tốn thêm bao nhiêu lời gọi LLM / token so với flat? <!-- TODO: nhận xét -->

## 4. Compiled wiki

### 4.1 Các lần build

| | Build 1 | Build 2 (`page_notes` có retry) |
|---|---|---|
| Trang / chủ đề / bản gần trùng | 110 / 22 / 16 | 110 / 22 / 16 |
| Trang có ghi chú rỗng (`facts: []`) | 20 / 110 (18%) | 1 / 110 (`basics-events-basics`) |
| Dòng `CONFLICT:` | 4 (cả 4 đều sai) | 0 |
| Mâu thuẫn PDF thật được phát hiện | không | không |
| Lời gọi LLM | 122 | 148 |
| Token vào / ra | 215 391 / 42 981 | 263 172 / 48 368 |
| Chi phí index (USD) | 0,0194 | 0,0228 (ghi trong `out/index_costs.json`) |

Nguyên nhân ghi chú rỗng ở build 1: model fast trả JSON hỏng (quên đóng mảng `facts`, ví dụ `"...plugins."}` thay vì `"...plugins."]}`), `parse_json` trả `{}` nên trang bị mất toàn bộ facts. Trong 20 trang bị mất có `graph-nexus-about-security`.

### 4.2 Dòng `CONFLICT:` (build 1, nguyên văn từ `data/wiki/_lint.md`)

- **dependencies-security**: CONFLICT: Nexus supports WebGL as the default rendering method [graph-nexus-basics-architecture] vs Nexus 3.5 and later specifically use WebGL by default, with no mention of other default modes [graph-nexus-basics-architecture].
- **dependencies-security**: CONFLICT: WebGL conversion of SVGs to bitmaps with a maximum size of 256x256px is supported [graph-nexus-best-practices-image-formats] vs WebGL rendering involves conversion for performance and stability, with larger SVGs potentially losing sharpness [graph-nexus-best-practices-image-formats].
- **export**: CONFLICT: Nexus exports charts to PDF, PNG, JPEG, and SVG without external dependencies [graph-nexus-features-pdf-export] vs support for additional formats or features not explicitly mentioned. None found.
- **export**: No explicit support or reference to exporting in formats other than PDF, PNG, JPEG, and SVG beyond those mentioned; no conflicts found.

Build 2: `None found.`

### 4.3 Mâu thuẫn PDF trên trang gốc (`data/raw/`)

| Trang | Câu gốc |
|---|---|
| `graph-nexus-features-pdf-export.md` (dòng 20, mục *Dependencies*) | "None. The PDF writer is built into Nexus, so there is nothing extra to install, import or load with a script tag." |
| `graph-nexus-about-security.md` (dòng 27) | "Using PDF chart export requires importing PDFKit and optionally SVG-to-PDFKit as third-party plugins." |
| `graph-nexus-integrations-third-party-libraries.md` (dòng 25) | "PDF export uses PDFKit and can also use SVG-to-PDFKit." |

Trong wiki build 2, hai phía nằm ở hai bài khác nhau và không bài nào ghi `CONFLICT`:
- `data/wiki/export.md`: "The PDF export does not have any external dependencies; the PDF writer is built into Nexus [graph-nexus-features-pdf-export]."
- `data/wiki/dependencies-security.md`: "Using map mode requires importing Leaflet as a third-party plugin, and PDF export requires PDFKit and optionally SVG-to-PDFKit. [graph-nexus-about-security]"

`python -m kb.compile_wiki --ask "Does PDF export need a third-party library?"` (build 2):

> The documentation states that the PDF export in Nexus does not have any external dependencies and that the PDF writer is built into Nexus [graph-nexus-features-pdf-export].
>
> wiki: wiki:dependencies-security, wiki:export

<!-- TODO: nhận xét — vì sao wiki không phát hiện mâu thuẫn, câu trả lời --ask chọn phía nào, bài học về chi phí index so với chất lượng -->

## 5. Knowledge graph

| Loại node / quan hệ | Số lượng | Lớp |
|---|---|---|
| … | … | … |

- Tỉ lệ triple bị loại: sai ontology …%, sai evidence …%.
- 3 triple hữu ích nhất: …
- 1 triple sai lọt qua bộ lọc, và vì sao lọt: …

## 6. GraphRAG

- q11: trang nào lọt vào subgraph? So với top-6 của flat: …
- Bỏ hub cut-off thì sao (số node, chất lượng câu trả lời): …

## 7. Benchmark

Dán bảng chính từ `out/benchmark.md`:

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|

1. Hệ thống thắng ở từng loại câu, và vì sao (1–2 câu cụ thể làm dẫn chứng): …
2. Recall có giải thích được accuracy không? Trường hợp recall cao mà vẫn sai: …
3. Điểm hoà vốn của wiki / graph (cách tính và kết quả): …
4. Kiểm tra tay 5 câu: đồng ý với judge …/5. Thiên lệch có thể có khi judge cùng model với generator: …

Giới hạn của kết quả (cỡ mẫu, số lần chạy, giá token có thật hay placeholder): …

## 8. Khuyến nghị

> *"Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn … vì …"*

(3–5 câu, dựa trên số liệu ở mục 7.)
