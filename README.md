# RHINO reimplementation

This is a reimplementation of RHINO from the paper *"RHINO: Guided Reasoning for Mapping Network Logs
to Adversarial Tactics and Techniques with Large Language Models"* (Meng et al., arXiv:2510.14233v2,
`paper.pdf`). The original code is lost (see `RHINO_partial_documentation_only/`), so this code is
written from the paper text only.

RHINO maps network traffic that a NIDS already flagged as malicious to MITRE ATT&CK techniques:

1. **Preprocessing** (`preprocess.py`, paper Sec. IV-A): group flows, filter repetitive scan traffic
   with an Isolation Forest, and compress each group into a statistical flow summary `f_i`.
2. **Abstraction** (`pipeline.py`, Sec. IV-B): the LLM turns `f_i` into structured attributes `a_i`
   and a behavior description `d_i`.
3. **Partitioned inference** (`pipeline.py`, Sec. IV-C): the LLM writes the attacker intent `I_i`,
   proposes techniques separately for each of 5 tactic groups, and a fusion prompt merges them into
   at most 5 candidates.
4. **Knowledge-grounded refinement** (`attack_kb.py`, `pipeline.py`, Sec. IV-D): code looks up each
   candidate in a local copy of ATT&CK, attaches the official definition and flags invalid IDs and
   wrong tactics. The LLM then corrects the flagged candidates and scores and ranks all of them.

`evaluate.py` computes the metrics of Sec. V-A.

## You need

- Python 3.12 and [uv](https://docs.astral.sh/uv/).
- The CICIDS2017 CSV files in `data/cicids2017/` (`monday.csv` … `friday.csv`). These are the
  CICFlowMeter flows of the corrected CICIDS2017 release by Engelen et al., with the
  `Attempted Category` column. To get them:
  1. Download `dataset.zip` from the
     [WTMC 2021 dataset page](https://intrusion-detection.distrinet-research.be/WTMC2021/index.html)
     (direct link: <https://intrusion-detection.distrinet-research.be/WTMC2021/Dataset/dataset.zip>).
  2. Unzip it and put the five day files in `data/cicids2017/`.

  The dataset authors ask you to cite: G. Engelen, V. Rimmer and W. Joosen, "Troubleshooting an
  Intrusion Detection Dataset: the CICIDS2017 Case Study," IEEE Security and Privacy Workshops
  (SPW), 2021, pp. 7-12, doi: 10.1109/SPW53761.2021.00009.
- Network access once, to download MITRE ATT&CK Enterprise v17.1 into `data/attack/`.
- An OpenAI-compatible LLM endpoint: OpenAI, DeepSeek, Gemini, vLLM or a local Ollama server.

## Usage

1. Install and configure:

   ```bash
   uv sync
   cp config.example.yaml config.yaml   # then set API keys, or export OPENAI_API_KEY etc.
   ```

2. Build the flow groups (about 20 s):

   ```bash
   uv run rhino prepare -d CICIDS2017
   ```

   Output:

   ```
   433628 malicious flows -> 17 groups (306378 flows kept after scan filtering)
   input volume: 48,104,240 chars of flow records -> 21,783 chars of summaries (99.95% reduction)
   ```

   This writes `outputs/CICIDS2017/groups.json`. Each group has the summary that the LLM sees and,
   separately, its label and ground-truth technique.

3. Run a method. `-p` is a provider name from `config.yaml`, `-e` is the trial index:

   ```bash
   uv run rhino run -d CICIDS2017 -p openai -m rhino -e 1
   ```

   Each group prints its ground truth and the ranked prediction, for example:

   ```
   g010 (FTP-Patator, gt T1110): ['T1110', 'T1071', 'T1048', 'T1020', 'T1021']
   ```

   Results are saved per group in `outputs/CICIDS2017/<provider>-<model>/<method>/exp<e>/`, with
   every prompt and answer in `trace`. An interrupted run continues where it stopped. Use
   `-w 4` to process 4 groups in parallel with a remote API.

4. Compute the metrics over all trials found (or pass `-e 1 2 3`):

   ```bash
   uv run rhino check -d CICIDS2017 -p openai -m rhino
   ```

   This prints micro and macro top-1/3/5 accuracy at technique and tactic level, and writes
   `metrics.json` next to the trial folders.

**Note on Ollama:** Ollama runs models with a 4,096-token context by default, and its
OpenAI-compatible API cannot change it. The longest RHINO prompts are close to this limit, and Ollama
cuts the start of longer prompts. Start the server with a larger context, for example
`OLLAMA_CONTEXT_LENGTH=16384 ollama serve`.

## Benchmark on Ollama deployments

`rhino benchmark` runs `rhino`, `vanilla` and `cot` on the deployments of `benchmark.yaml` (local
Ollama on port 11435 and Ollama Cloud) and compares them with the paper. Results and choices are
in `BENCHMARK.md`.

You need:

- `outputs/CICIDS2017/groups.json` from `rhino prepare`.
- For the cloud deployments, a `.env` file with `OLLAMA_API_KEY=...`. The client reads the key
  from this file and sends it only to `https://ollama.com`.

1. Pilot: all three methods on `g007` and `g010`, one trial, in `outputs/benchmark-pilot/`:

   ```bash
   uv run rhino benchmark --pilot --deployments local-qwen3.8-27b
   ```

   Last line of the pilot report: `checks: PASS`.

2. Full run: 17 groups, 3 trials, in `outputs/benchmark/`. Add `--resume` to continue a run that
   stopped. A finished group is never run again.

   ```bash
   uv run rhino benchmark --deployments local-qwen3.8-27b
   uv run rhino benchmark --score-only      # score all deployments again
   ```

   Output in `outputs/benchmark/CICIDS2017/`: `results.csv` (one row per deployment, method and
   trial), `predictions.csv` (one row per group), `summary.txt` (paper comparison), and one text
   trace per group prediction in `<deployment>/trial<k>/<method>/g*.txt`.

3. Optional MLflow tracking. MLflow is in the `dev` dependency group, which `uv sync` does not
   install:

   ```bash
   uv sync --group dev
   uv run --group dev mlflow server --host 127.0.0.1 --port 5000 \
       --backend-store-uri sqlite:///outputs/mlflow/mlflow.db --default-artifact-root outputs/mlflow/artifacts
   uv run --group dev rhino benchmark --score-only --mlflow
   uv run --group dev python -m rhino.tracking reconcile outputs/benchmark/CICIDS2017/results.csv
   ```

   **Warning:** a plain `uv run` removes the `dev` group again. Use `uv run --group dev` while the
   MLflow server runs.

Test of the scorer on a hand-calculated example: `uv run python tests/test_scoring.py`.

## Methods

| `-m` | What it is (paper section) |
| --- | --- |
| `rhino` | Full pipeline, 5 kill-chain tactic groups |
| `rhino-noabs` | No abstraction: the flow summary goes directly to inference (V-C, Table V) |
| `rhino-noref` | No refinement: the fusion output is the final answer (V-C, Table V) |
| `rhino-kc3`, `rhino-kc7` | 3 or 7 kill-chain tactic groups (V1, V2 in Table VI) |
| `rhino-random5` | 5 groups with random tactics, seed 42 (V3) |
| `rhino-nopart` | One inference pass over all 14 tactics (V4) |
| `vanilla`, `cot` | Baselines with a single prompt over the same abstraction output (V-A) |

All methods of one model and trial share the same abstraction output, as in the paper.

## Choices where the paper is not specific

| Topic | Paper | This implementation |
| --- | --- | --- |
| Data | "NIDS logs"; Table I counts match the CICFlowMeter flows | CICFlowMeter flows. They have no application-layer fields (HTTP URIs, FTP commands), so that enrichment step is not possible. |
| Categories | 7 CICIDS2017 categories (Table I) | Labels without "- Attempted"; Infiltration is not used. |
| Ground truth | One technique per category, annotation not published | FTP/SSH-Patator → T1110, DoS/DDoS → T1499, Heartbleed and Web Attack → T1190, Botnet → T1071, Portscan → T1046. Edit `CICIDS2017_LABELS` in `preprocess.py` to change it. |
| Grouping | {src_ip, dst_ip, dst_port, proto} | Same key, but inside each attack label. All Wednesday DoS attacks share one 4-tuple, so without the label they would form one group with mixed ground truth. |
| Scan filter | Isolation Forest, `contamination=0.8`, for sources with > 50 destinations | scikit-learn only accepts `contamination` ≤ 0.5. Here the 80% most repetitive (least anomalous) flows are removed and the rest form one "scanning group" per source (Fig. 2). This gives DoS Hulk 51.7% of all evaluated flows; the paper says "roughly 53%". |
| Binomial sampling | 95% confidence, e = 0.1 | Sample size 97 with finite-population correction. It is used to list the most common per-flow packet/byte patterns of each group. |
| Prompts | In the supplementary material (not available) | Written from Sec. IV, in `prompts.py`. |
| Inference per group | Triplets (technique, tactic, reason) | At most 3 per tactic group; the prompt lists the parent techniques of each tactic. |
| Matching | Not stated | A sub-technique counts as its parent (T1595.002 = T1595). |
| ATT&CK version | Not stated | v17.1 (April 2025). |

## Not implemented

- The DAPT2020 and IoT23 datasets (not in `data/`).
- The ToT, RAG-Chain and Few-Shot baselines, the multi-sampling and self-debate variants, and the
  "self-consistency" box of Fig. 2, which the text does not describe.
- RQ4 to RQ6 (NIDS integration, contamination probe, input perturbations).
