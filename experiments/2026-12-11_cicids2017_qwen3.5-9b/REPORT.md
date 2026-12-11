# Reproduction attempt: CICIDS2017 with a local 9B model

**Result: the paper's main CICIDS2017 result was not reproduced.** With `qwen3.5:9b` as backbone,
RHINO reaches 2.26% top-1 micro accuracy, against 81–99% in the paper. It also scores below the
Vanilla and CoT baselines. Two ablation trends of the paper do hold.

| Paper claim (CICIDS2017) | Paper | This run | Reproduced? |
| --- | --- | --- | --- |
| RHINO top-1 technique accuracy, micro | 81.68% (Llama-3.3-70B), 81.4–98.5% (commercial) | 2.26% | No |
| RHINO top-1 technique accuracy, macro | 75.2–76.8% (commercial) | 28.57% | No |
| RHINO beats Vanilla and CoT | Yes, by a large margin | No: both baselines get 12.65% micro, 42.86% macro | No |
| Baselines fail on CICIDS2017 (micro) | Vanilla 1.3–5.1%, CoT 2.6–72.6% | 12.65% | Yes (same failure: DoS) |
| Removing abstraction lowers accuracy | 98.54% → 3.00% micro (GPT-4o) | 2.26% → 0.97% micro, 28.57% → 14.29% macro | Direction yes |
| Refinement lowers the invalid technique–tactic rate | 7.5% → 2.6% | 0.00% → 1.23% | No (already 0% before refinement) |
| RHINO has fewer invalid pairs than baselines | Yes | 1.23% vs 17.65% (Vanilla), 35.53% (CoT) | Yes |

## Setup

- **Code:** branch `rhino-reimplementation` at commit `2ed7078`, plus the `rhino-noref` reuse change
  in `src/rhino/pipeline.py` on this branch.
- **Model:** `qwen3.5:9b` (Q4_K_M) in Ollama, temperature 0, "thinking" off
  (`reasoning_effort: none`), default context of 4,096 tokens.
- **Hardware:** RTX 4050 Laptop GPU (6 GB). The model did not fit in GPU memory, so Ollama ran it
  34% on CPU and 66% on GPU. Requests ran one at a time; GPU utilization stayed near 21%.
- **Data:** 17 flow groups, 306,378 flows after scan filtering (`outputs/groups.json`).
- **Trials:** 1 (the paper uses 3). With temperature 0, local trials give nearly the same output.
- **Run time:** RHINO + Vanilla + CoT took 1 h 53 min; `rhino-noabs` took 51 min. `rhino-noref`
  needs no new calls: it reuses the fusion output of the `rhino` run.

Commands:

```bash
uv run rhino prepare -d CICIDS2017
for m in rhino vanilla cot rhino-noref rhino-noabs; do uv run rhino run -p ollama -m $m -e 1; done
for m in rhino vanilla cot rhino-noref rhino-noabs; do uv run rhino check -p ollama -m $m; done
```

## Results

Technique-level accuracy (%), one trial:

| Method | Top-1 micro | Top-3 micro | Top-5 micro | Top-1 macro | Top-3 macro | Top-5 macro | Tactic top-1 macro | Invalid pairs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `rhino` | 2.26 | 12.68 | 12.72 | 28.57 | 44.97 | 47.24 | 30.84 | 1.23 |
| `rhino-noref` | 0.00 | 11.39 | 12.68 | 0.00 | 30.69 | 44.97 | 2.27 | 0.00 |
| `rhino-noabs` | 0.97 | 11.35 | 11.35 | 14.29 | 28.57 | 28.57 | 14.29 | 0.00 |
| `vanilla` | 12.65 | 12.77 | 12.77 | 42.86 | 50.17 | 50.17 | 45.79 | 17.65 |
| `cot` | 12.65 | 12.73 | 12.77 | 42.86 | 47.90 | 51.96 | 14.29 | 35.53 |

"Invalid pairs" is the share of output candidates with a non-existent technique ID or a tactic that
is not valid for the technique. CoT's low tactic score comes from such invalid pairs: for example, it
gives correct techniques with wrong tactics.

Paper values for comparison (CICIDS2017, Tables II and IV):

| Method | Top-1 micro | Top-1 macro |
| --- | --- | --- |
| RHINO | 98.54 (GPT-4o), 81.43 (Claude), 96.52 (Gemini), 94.21 (DeepSeek), 81.68 (Llama-70B) | 75.23–76.79 |
| Vanilla | 2.91, 2.93, 2.93, 5.12, 1.27 | 33.32–42.33 |
| CoT | 2.61, 72.55, 25.72, 39.29, 6.94 | 29.48–66.25 |

Top-3 predictions per group (correct technique in bold; sub-techniques count as their parent):

| Group | Label | Flows | Ground truth | rhino | rhino-noref | rhino-noabs | vanilla | cot |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| g000 | Botnet | 139 | T1071 | T1048, T1571, T1020 | T1048, T1571, T1562.001 | T1595, T1592, T1593 | T1078, T1048, T1567 | T1568, T1044, T1597 |
| g001 | Botnet | 220 | T1071 | T1567, T1048, T1020 | T1567, T1048, T1020 | T1595, T1571, T1593 | T1048, T1041, T1568 | T1570, T1048, T1567 |
| g002 | Botnet | 109 | T1071 | T1567, T1041, **T1071** | T1041, **T1071**, T1567 | T1595, T1592, T1593 | T1048, T1571, **T1071** | T1567, T1048, **T1071** |
| g003 | Botnet | 117 | T1071 | T1571, T1041, T1020 | T1571, T1041, T1020 | T1595, T1046, T1571 | T1048, **T1071**, T1567 | T1567, T1567, T1567 |
| g004 | Botnet | 151 | T1071 | T1567, T1041, T1020 | T1567, T1041, T1020 | T1595, T1046, T1571 | T1571, T1573, **T1071** | T1568, **T1071**, T1571 |
| g005 | DDoS | 95,144 | T1499 | T1595, T1046, T1593 | T1595, T1593, T1046 | T1048, T1020, T1041 | T1046, T1595, T1598 | T1595, T1596, T1078 |
| g006 | DoS GoldenEye | 7,567 | T1499 | T1048, T1020, T1041 | T1048, T1020, T1041 | T1595, T1046, T1071 | T1078, T1567, T1070 | T1568, T1105, T1199 |
| g007 | DoS Hulk | 158,468 | T1499 | T1595, T1048, T1071 | T1048, T1041, T1071 | T1048, T1041, T1020 | T1567, T1071, T1568 | T1071, T1048, T1571 |
| g008 | DoS Slowhttptest | 1,740 | T1499 | T1595, T1592, T1046 | T1595, T1592, T1046 | T1595, T1592, T1593 | T1046, T1090, T1562.001 | T1595, T1078, T1070 |
| g009 | DoS Slowloris | 3,859 | T1499 | T1048, T1020, T1041 | T1048, T1020, T1041 | T1595, T1046, T1083 | T1048, T1078, T1070 | T1568, T1074, T1071 |
| g010 | FTP-Patator | 3,972 | T1110 | **T1110**, T1071, T1048 | T1071, T1048, T1020 | T1595, T1046, T1592 | **T1110**, T1078, T1076 | **T1110**, T1078, T1595 |
| g011 | Heartbleed | 11 | T1190 | T1571, T1071, T1041 | T1571, T1071, T1041 | T1573, T1571, T1041 | T1570, T1071, T1078 | T1071, T1571, T1572 |
| g012 | Portscan | 31,816 | T1046 | T1595, **T1046**, T1016 | T1595, T1592, **T1046** | T1595, **T1046**, T1016 | **T1046**, T1085, T1595 | **T1046** |
| g013 | SSH-Patator | 2,961 | T1110 | **T1110**, T1087, T1021.004 | T1071, T1087, **T1110** | **T1110**, T1078, T1021 | **T1110**, T1078, T1079 | **T1110**, T1078, T1562.003 |
| g014 | Web Attack - Brute Force | 73 | T1190 | T1594, T1593, T1071 | T1594, T1593, T1074 | T1071, T1041, T1029 | T1074, T1090, T1071 | T1590, T1592 |
| g015 | Web Attack - SQL Injection | 13 | T1190 | T1595, T1046, T1593 | T1595, T1046, T1083 | T1595, T1046, T1016 | T1046, T1083, T1070 | T1595, T1595.002, T1595.003 |
| g016 | Web Attack - XSS | 18 | T1190 | T1595, T1592, T1046 | T1595, T1592, T1046 | T1567, T1041, T1071 | T1595.002, T1082, T1096 | T1595, T1592, T1046 |

## Why the result was not reproduced

1. **The backbone misreads the DoS traffic, and DoS is 87% of the flows.** The five DoS/DDoS groups
   hold 266,778 of 306,378 flows, so micro accuracy depends almost only on them. No method puts T1498
   or T1499 in its top 3 for any DoS group. The flow summaries do contain the DoS evidence. For
   DoS Hulk (`g007`) the summary shows 158,468 connections at 8,712 flows per minute to one web
   server, each answered with an 11.6 kB page. The model's abstraction reads this as *"the
   destination is actively pushing large payloads to the source ... automated data exfiltration"*.
   For Slowloris (`g009`), connections stay open about 100 s while sending small requests with almost
   no reply; the model again calls it *"one-way data transfer (exfiltration)"*.
2. **In RHINO, an abstraction error reaches every later step.** The intent copies the abstraction
   ("data exfiltration"), and the 5 tactic-group passes then only find exfiltration, collection or
   scanning techniques. The baselines read the same abstraction, so they fail on DoS too. The
   no-abstraction ablation is worse (14.29% vs 28.57% macro), so the problem is the model's reading
   of the traffic, not the abstraction step itself.
3. **The backbone is much smaller than the paper's.** The paper's smallest backbone is
   Llama-3.3-70B, about 8 times larger, and it runs at full precision on an A100. This run uses a
   4-bit 9B model. The paper's commercial backbones could not be tested: no API keys are available
   here.
4. **The CSV flows have no application-layer fields.** Without HTTP URIs, the SQL injection, XSS and
   web brute-force groups look like a few short HTTP sessions, and every method calls them scanning
   (T1595) or something else. The paper's Table I counts 1,073,698 "malicious log lines" for
   CICIDS2017, against 433,628 CICFlowMeter flows. Its NIDS logs may therefore contain such fields,
   but the paper does not say so.
5. **The prompts are a reconstruction.** The paper's prompts are in its supplementary material,
   which is not available. Differences in wording may matter more for a small model.

These factors make little or no difference:

- **Ground truth choices.** DoS predictions never contain T1498 or T1499, so the DoS mapping does
  not change the result. RHINO ranks T1595 first for Portscan. With T1595 as ground truth, RHINO's
  top-1 macro would rise from 28.57% to 42.86% and micro from 2.26% to 12.65%. This equals the
  baselines' current scores, and the baselines would lose Portscan, which they rank T1046 first.
  RHINO would then lead, but still far below the paper.
- **Context length.** 5 of about 440 calls used more than 3,900 of the 4,096 tokens, all of them
  refinement calls (4 in `rhino-noabs`, 1 in `rhino`). The abstraction and inference calls, where
  the DoS error starts, stayed well below the limit.
- **Refinement and ranking.** The fusion output has no order (as in the paper), so the
  `rhino-noref` top-1 value depends on the order the model happens to write. One refinement answer
  in `rhino-noabs` (`g011`) was not valid JSON after 3 attempts; that group kept its fusion output.

## Not tested

- The paper's backbones (GPT-4o, Claude Sonnet 4, Gemini 2.5 Flash, DeepSeek V3, Llama-3.3-70B).
- Trials 2 and 3, the partition variants (`rhino-kc3`, `rhino-kc7`, `rhino-random5`,
  `rhino-nopart`), ToT, RAG-Chain and Few-Shot.
- DAPT2020 and IoT23.

## Suggested next step

Run the same commands with an API backbone, for example `-p deepseek`; the paper reports a full
CICIDS2017 run costs under $1 with DeepSeek V3. This tests whether the failure comes from the
backbone (reason 3) or from the reimplementation (reasons 4 and 5).

## Files

- `outputs/groups.json`: the flow summaries and ground truth of the 17 groups.
- `outputs/ollama-qwen3.5_9b/<method>/exp1/gNNN.json`: predictions with every prompt and answer
  (`trace`).
- `outputs/ollama-qwen3.5_9b/<method>/metrics.json`: all metrics, including per-category accuracy
  and class-wise F1.
- `outputs/ollama-qwen3.5_9b/abstraction/exp1/`: the abstraction output shared by all methods.
