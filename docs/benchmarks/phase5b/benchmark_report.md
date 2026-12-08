# GitBuddy AI — Phase 5A Benchmark Report

- **Execution Date**: 2026-12-08T17:29:03.274885+00:00
- **Environment**: Django (sqlite)
- **Configured Gemini Model**: `gemini-3.5-flash`
- **Test Cases**: TC01, TC02, TC03, TC04, TC05, TC06, TC07, TC08, TC09, TC10 (10 cases)
- **Retrieval Runs per Case**: 5
- **Live Gemini Evaluation Status**: `skipped` — Live Gemini evaluation not enabled (default safe mode; pass --live-gemini to execute).

## Diff-only vs Structural RAG Comparison

| Metric | Diff-only | Structural RAG | Difference |
|---|---|---|---|
| Precision | Pending / N/A | Pending / N/A | Pending / N/A |
| Recall | Pending / N/A | Pending / N/A | Pending / N/A |
| F1 Score | Pending / N/A | Pending / N/A | Pending / N/A |
| Cross-file Detection Rate | Pending / N/A | Pending / N/A | Pending / N/A |
| Source Reference Accuracy | Pending / N/A | Pending / N/A | Pending / N/A |
| Unsupported Finding Rate | Pending / N/A | Pending / N/A | Pending / N/A |
| Avg Prompt Characters | 1333.5 | 1863.3 | 529.8 |
| Hypothetical Full Repo Source Chars | N/A | 252.0 | Local baseline |

## Incremental Indexing Benchmark (~100 Eligible Python Files)

| Scenario | Eligible | New | Modified | Deleted | Reused | Downloads | AST Parsed | Deps | DB Queries | Index Reused | Avg Duration (ms) | Download Reduction |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Scenario A: Initial full indexing | 100 | 100 | 0 | 0 | 0 | 100 | 100 | 99 | 127 | False | 131.19 | 0.0% |
| Scenario B: Modify 5 files and re-index | 100 | 0 | 5 | 0 | 95 | 5 | 5 | 99 | 130 | False | 95.27 | 95.0% |
| Scenario C: Re-index same commit (no changes) | 100 | 0 | 0 | 0 | 100 | 0 | 0 | 99 | 8 | True | 3.51 | 100.0% |
| Scenario D: Add 3, delete 2, rename 2 files | 101 | 5 | 0 | 4 | 98 | 3 | 5 | 98 | 132 | False | 94.8 | 97.0% |

## Known Limitations
- Synthetic 10-case dataset does not represent production accuracy across arbitrary repositories.
- Incremental indexing benchmark mocks GitHub HTTP blob/tree transport in memory; live GitHub API latency depends on network and rate limits.
- Zero-denominator accuracy convention: `None` in JSON, `Pending / N/A` in Markdown.
