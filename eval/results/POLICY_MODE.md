# Always-on policy context vs on-demand retrieval

Provider: `openrouter`. Model requested: `anthropic/claude-sonnet-4.5`. Model reported: `anthropic/claude-sonnet-4.5`. Upstream: Amazon Bedrock. Retrieval backend: `bm25`. Temperature not set (provider default), max_tokens 1024.

Token counts are the provider's reported usage, not a local tokenizer.

## Summary

| | retrieve | all |
|---|---|---|
| Mean input tokens per API call | 992.5 | 1506.2 |
| Mean input tokens per ticket | 1806.8 | 2780.6 |
| Mean API calls per ticket | 1.82 | 1.85 |
| API calls, 3 runs | 71 | 72 |
| Total input tokens, 3 runs | 70467 | 108444 |
| Total output tokens, 3 runs | 7714 | 8171 |
| Cached input tokens | 0 | 0 |
| Trajectory pass rate | 100.0% (39/39) | 100.0% (39/39) |
| Cost of suite runs (USD) | 0.3271 | 0.4479 |
| Judge grounding score (see limits) | 8.15/10 | 6.77/10 |

## Difference (all minus retrieve)

Percentages are the input tokens retrieval saves relative to `all`.

| | tokens | percent |
|---|---|---|
| Per API call | 513.7 | 34.10% |
| Per ticket | 973.8 | 35.02% |
| Total, 3 runs | 37977.0 | 35.02% |

## First-call input tokens per ticket

Includes system prompt, user message and tool definitions. Only the policy text differs, so the difference is the added policy text.

| ticket | retrieve | all | difference | passes retrieve | passes all |
|---|---|---|---|---|---|
| T01 | 890 | 1475 | 585 | 3/3 | 3/3 |
| T02 | 862 | 1447 | 585 | 3/3 | 3/3 |
| T03 | 955 | 1440 | 485 | 3/3 | 3/3 |
| T04 | 1050 | 1463 | 413 | 3/3 | 3/3 |
| T05 | 945 | 1443 | 498 | 3/3 | 3/3 |
| T06 | 852 | 1437 | 585 | 3/3 | 3/3 |
| T07 | 1038 | 1438 | 400 | 3/3 | 3/3 |
| T08 | 961 | 1459 | 498 | 3/3 | 3/3 |
| T09 | 940 | 1435 | 495 | 3/3 | 3/3 |
| T10 | 930 | 1425 | 495 | 3/3 | 3/3 |
| T11 | 948 | 1433 | 485 | 3/3 | 3/3 |
| T12 | 877 | 1462 | 585 | 3/3 | 3/3 |
| T13 | 885 | 1470 | 585 | 3/3 | 3/3 |

## Tickets that flipped between modes

None.

## Failures

None.

Total cost reported by the provider (suite and judge): $1.2734.

## Limits

- 13 tickets, 6 short policy docs, one model, 3 runs.
- The saving depends on how many docs retrieval returned, and tickets that retrieved nothing raise the average. 0 docs: 5 tickets (T01, T02, T06, T12, T13), 40.1% fewer first-call input tokens; 1 doc: 6 tickets (T03, T05, T08, T09, T10, T11), 34.2% fewer first-call input tokens; 2 docs: 2 tickets (T04, T07), 28.0% fewer first-call input tokens.
- On-demand missed a relevant policy on T06 (a late order). Nothing was retrieved, so the model never saw `shipping_delays.md`, and none of its 3 replies gave the compensation terms. In `all` mode, 2 of 3 replies did. T06 still passed in both modes because it only checks the order lookup, so equal pass rates do not show equal answer quality.
- Retrieval steps come from the retriever, which runs the same way in both modes. The trajectory eval therefore cannot show whether an answer used the policy text correctly; only tool behaviour can change its result. Replies are saved in `policy_mode_results.json`.
- `eval/judge.py` builds its reference from the ticket's doc and the retrieved docs only. In `all` mode, a correct claim taken from another doc can be marked unsupported, which biases against `all`.
- The judge runs the agent once per ticket per mode, separately from the 3 suite runs.
- No prompt-cache markers are sent. With caching on, the price of always-on text would differ.

## Extrapolated: a 60-doc library

Extrapolated, not measured. Assumes docs of the same size and top-2 retrieval.

- T13 retrieves nothing, so its first-call difference (585 tokens) is about 6 docs minus the short 'no policy doc' line.
- Per doc: 585 / 6 = 97.5 tokens.
- All 60 docs: 60 x 97.5 = 5850 tokens per call.
- Top 2 docs: 2 x 97.5 = 195 tokens per call.
- Difference: 5655 tokens per call.
