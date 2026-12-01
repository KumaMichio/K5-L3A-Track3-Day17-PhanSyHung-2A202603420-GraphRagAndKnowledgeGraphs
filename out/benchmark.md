# Benchmark results

25 questions · generator = MODEL_STRONG (`openai/gpt-4.1-nano`) · judge = same model, judge cost excluded

prices (USD per 1M tokens in / out, as recorded per row): strong 0.1 / 0.4 · fast 0.1 / 0.4

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|
| closed_book | 46% | 0% | 1.60 | 1.0 | 52 / 70 | 0.0000 | 0 |
| flat | 88% | 93% | 1.80 | 1.0 | 1000 / 59 | 0.0001 | 0 |
| agentic | 88% | 92% | 4.01 | 2.7 | 3922 / 127 | 0.0004 | 0 |
| wiki | 74% | 83% | 1.64 | 1.0 | 1732 / 43 | 0.0002 | 0 |
| graph | 86% | 86% | 1.97 | 1.0 | 2440 / 58 | 0.0003 | 0 |
| hybrid | 84% | 98% | 1.72 | 1.0 | 2580 / 58 | 0.0003 | 0 |

## Accuracy by question type

| type | closed_book | flat | agentic | wiki | graph | hybrid |
|---|---|---|---|---|---|---|
| aggregation (n=2) | 0% | 100% | 50% | 75% | 75% | 50% |
| conflict (n=1) | 50% | 50% | 50% | 0% | 0% | 0% |
| cross_component (n=3) | 67% | 100% | 100% | 100% | 100% | 100% |
| multi_hop (n=4) | 50% | 88% | 88% | 50% | 75% | 88% |
| single_hop (n=13) | 38% | 85% | 92% | 77% | 92% | 88% |
| unanswerable (n=2) | 100% | 100% | 100% | 100% | 100% | 100% |

## One-off indexing cost

| index | LLM calls | tokens in / out | LLM time (s) | cost (USD) |
|---|---|---|---|---|
| wiki | 154 | 270816 / 49690 | 397.8 | 0.047 |
| graph | 111 | 155635 / 71592 | 382.5 | 0.0442 |

## Per-question scores

| id | type | closed_book | flat | agentic | wiki | graph | hybrid |
|---|---|---|---|---|---|---|---|
| q01 | single_hop | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q02 | single_hop | 0.5 | 0.5 | 1.0 | 1.0 | 1.0 | 1.0 |
| q03 | single_hop | 1.0 | 1.0 | 1.0 | 1.0 | 0.5 | 0.5 |
| q04 | single_hop | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q05 | single_hop | 0.5 | 1.0 | 1.0 | 0.5 | 1.0 | 1.0 |
| q06 | multi_hop | 1.0 | 1.0 | 1.0 | 0.5 | 1.0 | 1.0 |
| q07 | aggregation | 0.0 | 1.0 | 0.0 | 0.5 | 0.5 | 0.0 |
| q08 | single_hop | 0.5 | 1.0 | 1.0 | 0.0 | 1.0 | 1.0 |
| q09 | cross_component | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q10 | cross_component | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q11 | conflict | 0.5 | 0.5 | 0.5 | 0.0 | 0.0 | 0.0 |
| q12 | single_hop | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q13 | single_hop | 0.0 | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 |
| q14 | cross_component | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q15 | single_hop | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q16 | single_hop | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q17 | multi_hop | 0.5 | 0.5 | 0.5 | 0.5 | 0.5 | 0.5 |
| q18 | multi_hop | 0.0 | 1.0 | 1.0 | 0.5 | 1.0 | 1.0 |
| q19 | single_hop | 0.5 | 0.5 | 0.0 | 1.0 | 0.5 | 0.5 |
| q20 | single_hop | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q21 | aggregation | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q22 | single_hop | 0.0 | 1.0 | 1.0 | 0.5 | 1.0 | 0.5 |
| q23 | multi_hop | 0.5 | 1.0 | 1.0 | 0.5 | 0.5 | 1.0 |
| q24 | unanswerable | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q25 | unanswerable | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |

Prices come from PRICE_* in .env at run time (placeholders unless you set them); indexing cost is priced when the index is built. Latency = max(wall time, recorded LLM time): cache hits replay the original call latency.
