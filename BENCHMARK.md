# RHINO benchmark on local Ollama and Ollama Cloud (CICIDS2017)

This report covers the benchmark of `PLAN.md`: full RHINO, Vanilla and CoT, 3 trials each, on 5
model deployments, run on 2026-12-13 with `rhino benchmark`. All 45 method-trials (765 group
predictions, 2,805 model calls) finished with full coverage.

## Summary

- **No deployment comes close to the paper.** RHINO technique top-1 micro accuracy is 0 to 42%,
  against 81.68% in the paper (Table IV, Llama-3.3-70B). The gap is −39 to −82 percentage points
  (pp).
- **RHINO does not beat the simple prompts reliably.** On the main metric (technique top-1
  micro), RHINO wins on 2 deployments, loses on 2, and on DeepSeek beats Vanilla but loses to
  CoT. The paper reports gains of +74.7 pp over CoT and +80.4 pp over Vanilla. The baselines here
  score much higher than in the paper (up to 67% instead of 1 to 7%).
- **One group decides most of the micro score.** `g007` (DoS Hulk) carries 51.7% of the flow
  weight. Its expected technique is T1499 (Endpoint Denial of Service). RHINO's tactic partitions
  proposed T1499 for `g007` in only 2 of 15 deployment-trials. They proposed T1498 (Network Denial
  of Service) in 14 of 15, and T1498 was RHINO's top answer in 6 of 15. The same happened in the
  earlier Qwen 9B run.
- **With equal weight per category (macro), RHINO is more useful.** RHINO technique top-1 macro is
  50.7 to 55.7% on the four larger models, 8 to 11 pp above Vanilla on each of them, and above CoT
  on three of them.
- **Two categories are never right at top-1.** Every deployment and method gets 0% top-1 on
  Heartbleed and Web Attack (expected T1190). Heartbleed is also never in the top 5. For Web
  Attack, T1190 is in the top 5 in 4 of 135 predictions: llama3.1:8b CoT at rank 2 in all 3 trials,
  and DeepSeek Vanilla at rank 4 once. The flow features have no payload or HTTP fields, and the
  models map these groups to C2 or exfiltration techniques (T1071, T1041).
- **Mapping DDoS to T1498 does not close the gap.** Rescoring the saved predictions with DDoS →
  T1498 (an unverified label) raises RHINO top-1 micro to at most 52.73%, and the baselines move
  too.
- **The runs were clean.** No API errors, no HTTP 429, no empty predictions, no exhausted retries,
  no refinement fallbacks. There were 3 retries in total, all for one llama3.1:8b CoT answer that
  hit the output limit (see "Failures").

Result files (copied from `outputs/benchmark/CICIDS2017/` to `results/benchmark-CICIDS2017/`):

- `results.csv`: one row per deployment, method and trial (45 rows) with all metrics, coverage,
  failures, tokens, latency and MLflow run IDs;
- `predictions.csv`: one row per group prediction (765 rows) with the top 5, the rank of the
  expected technique, the RHINO stage diagnostics, the text trace path and the MLflow trace ID;
- `summary.txt`: all tables of this report;
- `inputs.json`, `run_config-*.json`, `pilot_report.txt`: frozen inputs, run settings with model
  identity, and the pilot checks;
- `rescore-ddos-t1498.csv` and `.txt`: the saved predictions rescored with DDoS mapped to T1498
  (see "Rescore with DDoS mapped to T1498").

The text traces (every prompt and answer) stay in `outputs/benchmark/CICIDS2017/<deployment>/`.

## Setup

| Deployment | Endpoint | Model | Weights reported by the server |
| --- | --- | --- | --- |
| `local-llama3.1-8b` | `http://localhost:11435` | `llama3.1:8b` | Q4_K_M, 8.0B, digest `46e0c10c039e` |
| `local-qwen3.8-27b` | `http://localhost:11435` | `qwen3.8:27b` | Q4_K_M, 27.3B, digest `aaee06c39dcf` |
| `local-gemma4-31b` | `http://localhost:11435` | `gemma4:31b` | Q4_K_M, 30.7B, digest `17ba34c06c80` (downloaded for this run) |
| `cloud-gemma4-31b` | `https://ollama.com` | `gemma4:31b` | BF16, 32.7B, digest `221b330d11a8` |
| `cloud-deepseek-v4-pro-0813` | `https://ollama.com` | `deepseek-v4-pro:0813` | FP8, 1.65T, digest `db976f1eacdd` |

All deployments use the same settings (`benchmark.yaml`):

- temperature 0, seed = trial index (1, 2, 3), `think: false`, `num_ctx` 16384, `num_predict` 4096;
- the same prompts and system prompt. The answer format is asked for in the prompt only (no
  `format` field, so the API does not enforce JSON);
- one worker (one request at a time) per deployment. The three local deployments ran one after the
  other. The two cloud deployments ran at the same time as the local chain.

Frozen inputs (`inputs.json`): 17 groups, 7 categories, 306,378 flows after scan filtering, and
SHA-256 hashes of the flow summaries that the LLM sees, the labels, the label map, the prompts, the
tactic partitions and the ATT&CK v17.1 catalog. The run side gets only the group id and the flow
summary, so no label or ground truth can reach a prompt. All results are in a new output folder,
so no older run or cache was reused.

The abstraction is made once per deployment, trial and group, and RHINO, Vanilla and CoT all use
it. Code revision: the llama and cloud runs record commit `0a8a518`, the qwen and local Gemma runs
`c34275c`. The second commit only adds a section to `summary.txt`, so the code that calls the
models is the same.

## Decisions I made

`PLAN.md` did not fix these choices, or I changed what it said. Decisions 1 to 4 can change the
numbers.

1. **Native Ollama API (`/api/chat`), not the OpenAI-compatible `/v1` API.** The plan names the
   `/v1` endpoints. But `/v1` cannot set the context size (`num_ctx`), and Ollama cuts long prompts
   without an error (see the README note on Ollama). The native API also turns thinking off
   reliably and returns input and output token counts. Both endpoints use the same API, so the
   comparison stays fair. The longest prompt plus answer was 4,835 tokens, 30% of `num_ctx`.
2. **Repeatability is different per deployment.** llama3.1:8b and qwen3.8:27b repeat their answers
   from trial to trial (48 of 51 ranked lists identical), so their standard deviations are close
   to 0. Local Gemma, cloud Gemma and DeepSeek do not repeat (2 to 6 of 51 identical). For local
   Gemma, two calls with the same prompt and the same seed gave different answers, so the seed is
   not the cause. Its model file enables speculative decoding (`draft_num_predict 3`). That is one
   possible cause; I did not confirm it.
3. **The ground truth stays as frozen.** `preprocess.py` maps every DoS/DDoS group to T1499. I did
   not change it after seeing the results. Section 9 of `summary.txt` gives a separate sensitivity
   result that also accepts T1498 for DoS/DDoS (see "Why the gap is so large"). It is not the main
   metric.
4. **Local and cloud Gemma are not the same weights.** They share the tag `gemma4:31b`, but local
   is Q4_K_M and cloud is BF16, with different digests. A difference between them can come from
   quantization or from hosting. This benchmark cannot separate the two.
5. **Retry policy:** at most 4 attempts per call. Before the next attempt the client waits 30 s ×
   attempt after HTTP 429, 10 s × attempt after other API errors, and no time after a malformed
   answer. Every attempt is kept in the trace.
6. **Output limit:** `num_predict` 4096 stops a model that repeats itself without end. An answer
   cut at this limit fails to parse, counts as malformed, and is retried.
7. **Interrupted calls:** a call that is running when the process stops is lost and runs again on
   resume. Its tokens are not counted.
8. **MLflow logs after the fact.** `--mlflow` builds the MLflow runs and spans from the saved
   traces, with the original timestamps, once a method-trial is complete. So the benchmark never
   depends on the MLflow server. I logged the full sweep this way with
   `rhino benchmark --score-only --mlflow`.
9. **Statistics:** sample standard deviation (n − 1) over 3 trials. The paired RHINO gain compares
   methods within the same trial, so they share the same abstraction.

## Results

### Paper comparison (technique top-1 micro accuracy, %)

Mean ± sample std over 3 trials. The gap is in pp against Table IV of the paper (Llama-3.3-70B,
CICIDS2017).

| Deployment | RHINO | gap | CoT | gap | Vanilla | gap |
| --- | --- | --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | 39.81 ± 47.54 | −41.87 | 67.40 ± 26.01 | +60.46 | 12.29 ± 0.73 | +11.02 |
| cloud-gemma4-31b | 12.86 ± 0.02 | −68.82 | 9.40 ± 6.01 | +2.46 | 5.93 ± 5.96 | +4.66 |
| local-gemma4-31b | 42.37 ± 25.62 | −39.31 | 45.42 ± 26.93 | +38.48 | 60.20 ± 25.76 | +58.93 |
| local-llama3.1-8b | 0.00 ± 0.00 | −81.68 | 10.38 ± 0.00 | +3.44 | 0.04 ± 0.00 | −1.23 |
| local-qwen3.8-27b | 12.82 ± 0.03 | −68.86 | 2.44 ± 0.03 | −4.50 | 12.69 ± 0.00 | +11.42 |
| **Paper (Table IV)** | **81.68 ± 30.47** | | **6.94 ± 4.49** | | **1.27 ± 0.85** | |

### Paired RHINO gain (technique top-1 micro, pp)

| Deployment | RHINO − CoT | per trial | RHINO − Vanilla | per trial |
| --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | −27.59 ± 26.03 | −51.72, −31.05, +0.00 | +27.52 ± 46.80 | +0.97, +0.04, +81.56 |
| cloud-gemma4-31b | +3.46 ± 6.00 | +0.00, +10.38, +0.00 | +6.94 ± 5.97 | +10.38, +10.38, +0.04 |
| local-gemma4-31b | −3.05 ± 17.99 | −22.57, +12.85, +0.57 | −17.83 ± 26.90 | −43.19, +10.38, −20.67 |
| local-llama3.1-8b | −10.38 ± 0.00 | −10.38 (3×) | −0.04 ± 0.00 | −0.04 (3×) |
| local-qwen3.8-27b | +10.38 ± 0.00 | +10.38 (3×) | +0.14 ± 0.03 | +0.11, +0.15, +0.15 |
| **Paper (Table IV)** | **+74.74** | | **+80.41** | |

The per-trial gains are big steps (10.38 pp = the Portscan group, 51.72 pp = `g007`), because
a few groups carry most of the flow weight.

### Top-K and macro accuracy (%)

Technique level, mean over 3 trials (the std is in `summary.txt`, section 4a). Macro gives each of
the 7 categories the same weight.

| Deployment | Method | top-1 micro | top-3 micro | top-5 micro | top-1 macro | top-5 macro |
| --- | --- | --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | RHINO | 39.81 | 39.81 | 39.81 | 50.72 | 50.72 |
| | Vanilla | 12.29 | 68.27 | 68.27 | 39.90 | 57.41 |
| | CoT | 67.40 | 78.62 | 78.81 | 55.25 | 58.54 |
| cloud-gemma4-31b | RHINO | 12.86 | 13.07 | 13.07 | 55.73 | 56.47 |
| | Vanilla | 5.93 | 23.24 | 23.24 | 45.45 | 58.84 |
| | CoT | 9.40 | 23.24 | 23.24 | 50.97 | 58.84 |
| local-gemma4-31b | RHINO | 42.37 | 53.26 | 53.26 | 54.19 | 63.06 |
| | Vanilla | 60.20 | 99.35 | 99.35 | 43.55 | 71.33 |
| | CoT | 45.42 | 77.03 | 77.03 | 50.49 | 67.67 |
| local-llama3.1-8b | RHINO | 0.00 | 0.00 | 0.08 | 0.00 | 5.05 |
| | Vanilla | 0.04 | 10.42 | 10.51 | 2.12 | 21.57 |
| | CoT | 10.38 | 10.44 | 10.44 | 14.29 | 19.00 |
| local-qwen3.8-27b | RHINO | 12.82 | 14.13 | 14.15 | 53.31 | 57.35 |
| | Vanilla | 12.69 | 12.89 | 12.89 | 45.13 | 57.14 |
| | CoT | 2.44 | 43.94 | 43.94 | 39.03 | 62.24 |

Paper Table II (CICIDS2017, technique micro top-1 / top-3 / top-5) for RHINO: GPT 98.54 / 99.56 /
99.62, Claude 81.43 / 99.23 / 99.29, Gemini 96.52 / 99.25 / 99.26, DeepSeek 94.21 / 99.63 / 99.73.
Here, RHINO top-5 micro is at most 53.26%. At the tactic level, RHINO top-1 micro is 95.00%
(DeepSeek) and 97.98% (local Gemma), close to the paper's 99.2 to 99.5%. It is 58.50% for cloud
Gemma, 43.88% for qwen and 0% for llama (`summary.txt`, section 4b).

### Per category (technique top-1, %, mean over trials)

| Deployment | Method | Botnet | DoS/DDoS | FTP-Patator | Heartbleed | Portscan | SSH-Patator | Web Attack |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | RHINO | 90.0 | 31.7 | 100.0 | 0.0 | 100.0 | 33.3 | 0.0 |
| | Vanilla | 78.8 | 0.5 | 100.0 | 0.0 | 100.0 | 0.0 | 0.0 |
| | CoT | 90.0 | 63.4 | 100.0 | 0.0 | 100.0 | 33.3 | 0.0 |
| cloud-gemma4-31b | RHINO | 90.1 | 0.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 |
| | Vanilla | 84.8 | 0.0 | 100.0 | 0.0 | 33.3 | 100.0 | 0.0 |
| | CoT | 90.1 | 0.0 | 100.0 | 0.0 | 66.7 | 100.0 | 0.0 |
| local-gemma4-31b | RHINO | 45.3 | 34.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 |
| | Vanilla | 38.5 | 66.4 | 100.0 | 0.0 | 0.0 | 100.0 | 0.0 |
| | CoT | 45.3 | 41.5 | 100.0 | 0.0 | 66.7 | 100.0 | 0.0 |
| local-llama3.1-8b | RHINO | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| | Vanilla | 14.8 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| | CoT | 0.0 | 0.0 | 0.0 | 0.0 | 100.0 | 0.0 | 0.0 |
| local-qwen3.8-27b | RHINO | 73.2 | 0.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 |
| | Vanilla | 15.9 | 0.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 |
| | CoT | 73.2 | 0.0 | 100.0 | 0.0 | 0.0 | 100.0 | 0.0 |

The brute-force groups (FTP/SSH-Patator → T1110) and Portscan (T1046) are easy for the larger
models. DoS/DDoS decides the micro score. Heartbleed and Web Attack are never right at top-1.

### `g007` (DoS Hulk, 51.7% of the flow weight)

Rank of the expected T1499 in the final RHINO answer, and where it appears in the RHINO stages:

| Deployment | Trial 1 | Trial 2 | Trial 3 |
| --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | never proposed (top 1: T1498) | never proposed (T1498) | rank 1 (partition 5, rank 2 after fusion, rank 1 after refinement) |
| cloud-gemma4-31b | never proposed (T1119) | never proposed (T1498) | never proposed (T1498) |
| local-gemma4-31b | never proposed (T1498) | rank 1 (partition 5, rank 2 after fusion, rank 1 after refinement) | never proposed (T1498) |
| local-llama3.1-8b | never proposed (T1595), 3× identical | | |
| local-qwen3.8-27b | never proposed (T1595), 3× identical | | |

When a partition proposes T1499, refinement moves it to rank 1, ahead of T1498. The problem is
earlier. The partition for Command and Control, Exfiltration and Impact proposes T1498 in 14 of 15
deployment-trials, but T1499 only twice. Proposing T1498 is not the same as answering it: T1498 is
RHINO's final top answer in 6 of 15 deployment-trials (DeepSeek trials 1 and 2, cloud Gemma trials 2
and 3, local Gemma trials 1 and 3). llama3.1:8b and qwen3.8:27b put T1595 first and T1498 at rank 4
or 5. Over all three methods, T1498 is the top answer in 14 of 45 predictions for `g007`.
Vanilla and CoT on local Gemma put T1499 at rank 1 in 2 of 3 trials, which is why the baselines win
on that deployment. Over all groups, the expected technique was lost here (RHINO, 51 group
predictions per deployment):

| Deployment | never proposed | dropped at fusion | dropped at refinement | kept |
| --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | 21 | 7 | 0 | 23 |
| cloud-gemma4-31b | 27 | 0 | 0 | 24 |
| local-gemma4-31b | 19 | 1 | 0 | 31 |
| local-llama3.1-8b | 33 | 12 | 0 | 6 |
| local-qwen3.8-27b | 21 | 3 | 0 | 27 |

Refinement never drops the expected technique. Most losses happen before it, in the partitions.
DeepSeek's fusion step dropped T1190 for web attacks 4 times, T1499 for slow DoS twice and
T1110 for SSH-Patator once.

### Failures and coverage

| | Count |
| --- | --- |
| Group predictions with a result | 765 of 765 |
| Model calls / attempts | 2,805 / 2,808 |
| Malformed answers | 3 (all cut at the 4,096-token output limit) |
| API errors (incl. HTTP 429) | 0 |
| Exhausted calls (4 failed attempts) | 0 |
| Valid empty predictions | 0 |
| Refinement fallbacks (fusion output kept) | 0 |

The 3 malformed answers are the same call in each trial: llama3.1:8b, CoT, group `g015`. The first
attempt kept repeating text until the output limit, and the second attempt gave a valid answer.

### Cost

| Deployment | Wall time | Mean per call | Input tokens | Output tokens |
| --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | 19.9 min | 2.12 s | 758,251 | 175,480 |
| cloud-gemma4-31b | 10.3 min | 1.10 s | 677,164 | 138,132 |
| local-gemma4-31b | 55.4 min | 5.92 s | 678,209 | 135,410 |
| local-llama3.1-8b | 34.6 min | 3.68 s | 616,515 | 175,903 |
| local-qwen3.8-27b | 65.4 min | 6.99 s | 798,463 | 205,798 |

These totals cover all 3 trials and all methods, with each abstraction counted once. No run was
resumed. The cloud sweep used 1.75 M tokens, plus about 0.2 M for the pilots and tests. Per trial,
RHINO needs about 6 times the tokens of Vanilla or CoT: for example, on cloud Gemma, 205k input
tokens against 33k, counting the shared abstraction in each method. `summary.txt` (section 8) has
the per-method cost with and without the shared abstraction, and the median and p95 latency per
group.

## Why the gap is so large

1. **The DoS label.** The reimplementation maps DoS/DDoS to T1499, and the paper does not publish
   its labels. T1498, a close sibling technique, is the most common top answer for DoS Hulk (14 of
   45 predictions over all methods), and RHINO proposes it in 14 of 15 runs. If T1498
   is also accepted for DoS/DDoS, RHINO technique top-1 micro becomes 95.00 ± 0.58% (DeepSeek) and
   97.98 ± 0.59% (local Gemma), close to the paper. Cloud Gemma goes to 58.50%, qwen to 43.88% and
   llama stays at 0%. I chose this check after I saw the results, so it shows how much the label
   matters. It is not a fair replacement for the main metric.
2. **Flow-only inputs.** CICFlowMeter flows have no URIs or payloads, so web attacks and
   Heartbleed look like ordinary HTTPS or HTTP sessions. All 15 deployment-method pairs score 0
   top-1 on these two categories.
3. **Reconstructed prompts.** The paper's prompts are not available. The prompts in `prompts.py`
   are written from the paper text.
4. **Different weights.** None of the five models is in the paper. The paper's open-weight
   setting is Llama-3.3-70B (Table IV). Here, local Gemma and DeepSeek do best, and llama3.1:8b
   rarely proposes the expected technique at all.

## Rescore with DDoS mapped to T1498

The paper's 11 techniques include both T1499 and T1498 (Fig. 3), so the authors map at least one
scenario to T1498. One plausible mapping is DoS (Hulk, GoldenEye, Slowloris, Slowhttptest) → T1499
and DDoS → T1498. The paper does not say which scenario uses T1498, so this mapping is **not
verified**. I rescored the saved predictions with only `DDoS` changed to T1498, without new model
calls:

```bash
.venv/bin/python -m rhino.rescore DDoS=T1498 --out results/benchmark-CICIDS2017/rescore-ddos-t1498.csv
```

Only `g005` (DDoS, 31.05% of the flow weight) changes label. Unlike the sensitivity check above,
T1499 is no longer accepted for DDoS. "Changed" counts the `g005` predictions (3 per row) whose
top-1 hit changes.

| Deployment | Method | changed top-1 | top-1 micro before | after | Δ pp |
| --- | --- | --- | --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | RHINO | 3 | 39.81 | 50.16 ± 11.69 | +10.35 |
| | Vanilla | 2 | 12.29 | 32.99 ± 18.26 | +20.70 |
| | CoT | 2 | 67.40 | 46.70 ± 30.19 | −20.70 |
| cloud-gemma4-31b | RHINO | 1 | 12.86 | 23.22 ± 17.95 | +10.35 |
| | Vanilla | 1 | 5.93 | 16.28 ± 15.83 | +10.35 |
| | CoT | 1 | 9.40 | 19.75 ± 21.58 | +10.35 |
| local-gemma4-31b | RHINO | 3 | 42.37 | 52.73 ± 42.62 | +10.35 |
| | Vanilla | 3 | 60.20 | 49.85 ± 41.50 | −10.35 |
| | CoT | 3 | 45.42 | 76.48 ± 26.93 | +31.05 |
| local-llama3.1-8b | RHINO | 0 | 0.00 | 0.00 ± 0.00 | +0.00 |
| | Vanilla | 0 | 0.04 | 0.04 ± 0.00 | +0.00 |
| | CoT | 0 | 10.38 | 10.38 ± 0.00 | +0.00 |
| local-qwen3.8-27b | RHINO | 3 | 12.82 | 43.88 ± 0.03 | +31.05 |
| | Vanilla | 3 | 12.69 | 43.74 ± 0.00 | +31.05 |
| | CoT | 0 | 2.44 | 2.44 ± 0.03 | +0.00 |

Paired RHINO gain in technique top-1 micro after the rescore (pp, mean ± std over trials):

| Deployment | RHINO − CoT | RHINO − Vanilla |
| --- | --- | --- |
| cloud-deepseek-v4-pro-0813 | +3.46 ± 26.03 | +17.17 ± 16.11 |
| cloud-gemma4-31b | +3.46 ± 6.00 | +6.94 ± 5.97 |
| local-gemma4-31b | −23.75 ± 53.12 | +2.88 ± 42.81 |
| local-llama3.1-8b | −10.38 ± 0.00 | −0.04 ± 0.00 |
| local-qwen3.8-27b | +41.44 ± 0.00 | +0.14 ± 0.03 |

- 25 of the 45 DDoS predictions change their top-1 hit, and 20 change their top-5 hit.
- RHINO top-1 micro rises on 4 of 5 deployments, by 10.35 to 31.05 pp. The best result is 52.73%
  (local Gemma), still 28.95 pp below the paper's 81.68%.
- The baselines also move, in both directions, so the label choice changes which method wins.
  RHINO now beats CoT on 3 deployments (was 2) and Vanilla on 4 (was 3). On local Gemma and
  qwen3.8:27b the gain over Vanilla is under 3 pp.
- This label alone does not explain the gap to the paper. The macro scores change by at most
  5.09 pp. Full table with top-5 and macro: `rescore-ddos-t1498.txt`.

## Verification

- **Scorer:** `tests/test_scoring.py` checks micro, macro and per-category accuracy on a weighted
  example calculated by hand (weights 10, 30, 60 in 2 categories). Expected values: technique
  top-1 micro 10%, macro 12.5%; top-3 micro 40%, macro 50%. The test passes.
- **Interrupt and resume:** a cloud Gemma pilot was stopped with SIGTERM after 3 of 8 result files.
  Without `--resume` the command refuses to continue. With `--resume` it ran only the 5 missing
  results. There were 8 unique files, no duplicate stage attempts, and the token totals in the CSV
  equal the sum over the files (`outputs/resume-test/`).
- **Base dependencies only:** in a new virtual environment made with `uv sync` (no `dev` group),
  `import mlflow` fails and a cloud Gemma pilot runs and writes `results.csv`, `predictions.csv`,
  `summary.txt` and the text traces (`outputs/base-deps-test/`).
- **Pilots:** all five deployments passed the pilot checks on `g007` and `g010`: JSON parsed, all
  stages complete, token counts present, at most 22% of `num_ctx` used, text traces written
  (`pilot_report.txt`).
- **MLflow:** a tracked pilot and then the full sweep were logged to `http://127.0.0.1:5000`
  (SQLite in `outputs/mlflow/mlflow.db`). Experiment `CICIDS2017` has one parent run per deployment
  and one child run per method and trial. Each group prediction is a trace with one span per LLM
  attempt and an `attack_validation` span. A cached abstraction is a zero-cost span linked to the
  original abstraction trace. `python -m rhino.tracking reconcile` compared 2,622 metric values of
  the 45 full-sweep runs with `results.csv`: 0 mismatches. The tracked pilot gave 127 values, 0
  mismatches. The experiment also contains the tracked pilot's parent run, also named
  `cloud-gemma4-31b`; its `rhino.config_hash` tag is different from the full sweep's.

## How to reproduce

```bash
uv run rhino benchmark --pilot                     # all deployments, g007 and g010
uv run rhino benchmark --deployments local-llama3.1-8b local-qwen3.8-27b local-gemma4-31b
uv run rhino benchmark --deployments cloud-gemma4-31b
uv run rhino benchmark --deployments cloud-deepseek-v4-pro-0813
uv run rhino benchmark --score-only
```

The cloud deployments need `OLLAMA_API_KEY` in `.env`. `README.md` has the MLflow steps.
