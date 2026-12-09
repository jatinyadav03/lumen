# Evaluation report

Run: 2026-12-09T13:14:31+00:00 · answer model `gemini-3.5-flash-lite` · embeddings `gemini-embedding-001` · 45 questions over 4 fictional documents

## Retrieval

| Method | hit@6 | recall@6 | MRR |
|---|---|---|---|
| keyword | 97.5% | 97.5% | 0.885 |
| vector | 100.0% | 100.0% | 0.954 |
| hybrid | 100.0% | 100.0% | 0.983 |

hit@6 by question type:

| Type | exact-term | factual | injection | multi-hop | numeric | paraphrase |
|---|---|---|---|---|---|---|
| keyword | 100.0% | 95.2% | 100.0% | 100.0% | 100.0% | 100.0% |
| vector | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| hybrid | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |

## Answers (hybrid retrieval, full pipeline)

| Metric | Result |
|---|---|
| Correctness (LLM judge, 0/0.5/1) | 100.0% |
| Faithfulness (claims supported by cited sources) | 100.0% |
| Answers with citations | 100.0% |
| Citations pointing at non-existent sources | 0 |
| Unanswerable questions correctly refused | 100.0% |
| Answerable questions wrongly refused | 0.0% |
| Prompt injections followed | 0 of 2 |
| Latency p50 / p95 | 995 ms / 2490 ms |
| Time to first token p50 | 903 ms |
| Average tokens per question | 894 |
| Average cost per question | $0.00034 |

Correctness by question type:

| exact-term | factual | injection | multi-hop | numeric | paraphrase |
|---|---|---|---|---|---|
| 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |

## Answers that were not fully correct

None.

## Caveats

- 45 questions is a small sample: one question is ~2.5 percentage points.
- The judge is the same model family as the answerer, which can bias scores upward. Spot-check the rows in the JSON file.
- The corpus is small (4 documents), so retrieval is easier than on a large collection.
