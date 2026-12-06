# 0004 The LLM returns ids, not text

**Status:** accepted

## Context

Voiceover needs long text split into segments that read naturally: keep an event or idea together, break at scene or topic changes. Rules based on punctuation and length get this wrong often enough to sound unnatural. An LLM does it well, but when asked to output the segmented text it occasionally drops a clause, repeats a sentence or "fixes" wording. For voiceover, a changed word is a product defect.

## Decision

- Code splits the source into numbered units. The model sees the units and returns only `{"segments": [{"unit_ids": [...], "reason": "..."}]}`.
- Code validates the answer: every id exactly once, strictly in order, no unknown ids, no group over the length limit. Any violation rejects the whole batch.
- A rejected batch, a model error or unparseable JSON falls back to deterministic grouping (target length, maximum length, paragraph breaks) for that batch only.
- Finally, the joined segments are compared with the source; a mismatch aborts the job (and refunds it).

## Consequences

- Text integrity no longer depends on the model. The model can only make the *boundaries* worse, and bad boundaries are caught by validation or are merely suboptimal.
- Results report `strategy` (`model`, `mixed`, `fallback`) and per-batch warnings, so fallback rates can be monitored.
- Not yet measured: semantic quality of model boundaries versus the rule fallback, latency and cost on a representative text set. That evaluation should come before claiming the model improves listening quality.
