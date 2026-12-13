"""`rhino benchmark`: RHINO, Vanilla and CoT on several Ollama deployments (see BENCHMARK.md).

Run side: the pipeline sees only the group id and flow summary. Each group result is a checkpoint
file, written atomically with the hash of the run configuration, so `--resume` continues a stopped
run without repeating finished groups. Scoring side: labels are joined only here, from groups.json.
"""

import csv
import hashlib
import inspect
import json
import os
import statistics
import subprocess
import time
from pathlib import Path

import numpy as np
import yaml

from . import llm as llm_module
from . import prompts
from .attack_kb import KB_DIR, PARTITIONS, AttackKB
from .evaluate import KS, evaluate_exp, parent
from .ollama import OllamaLLM
from .pipeline import abstraction, run_baseline, run_rhino
from .preprocess import CICIDS2017_LABELS

METHODS = ("rhino", "vanilla", "cot")
PILOT_GROUPS = ("g007", "g010")
EXPECTED = {"n_groups": 17, "n_categories": 7, "n_flows": 306378}
RHINO_STAGES = ["intent"] + [f"tactic_group_{j}" for j in range(1, 6)] + ["fusion", "refine"]

# Paper references for CICIDS2017 (arXiv:2510.14233v2). Table IV: technique top-1 micro accuracy
# on Llama-3.3-70B-Instruct, mean and std over three trials.
TABLE_IV = {"rhino": (81.68, 30.47), "cot": (6.94, 4.49), "vanilla": (1.27, 0.85)}
# Table II: micro accuracy on CICIDS2017 (means), [top-1, top-3, top-5] per backbone and method.
TABLE_II = {
    "technique": {
        "GPT": {"rhino": [98.54, 99.56, 99.62], "cot": [2.61, 14.18, 25.94], "vanilla": [2.91, 14.36, 14.49]},
        "Claude": {"rhino": [81.43, 99.23, 99.29], "cot": [72.55, 95.46, 96.30], "vanilla": [2.93, 45.28, 98.90]},
        "Gemini": {"rhino": [96.52, 99.25, 99.26], "cot": [25.72, 55.73, 55.75], "vanilla": [2.93, 20.71, 56.08]},
        "DeepSeek": {"rhino": [94.21, 99.63, 99.73], "cot": [39.29, 55.94, 56.09], "vanilla": [5.12, 5.69, 17.16]},
    },
    "tactic": {
        "GPT": {"rhino": [99.37, 99.56, 99.62], "cot": [2.61, 22.09, 33.85], "vanilla": [2.91, 14.49, 22.40]},
        "Claude": {"rhino": [99.53, 99.65, 99.71], "cot": [72.55, 98.05, 98.89], "vanilla": [2.93, 45.71, 99.33]},
        "Gemini": {"rhino": [99.18, 99.66, 99.68], "cot": [50.22, 99.00, 99.02], "vanilla": [2.97, 9.07, 44.44]},
        "DeepSeek": {"rhino": [99.54, 99.64, 99.74], "cot": [41.88, 55.89, 58.62], "vanilla": [7.70, 10.86, 40.44]},
    },
}


# ----------------------------------------------------------------------------- inputs

def sha256(obj):
    data = obj if isinstance(obj, bytes) else json.dumps(obj, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def code_revision():
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()
    dirty = git("status", "--porcelain", "--untracked-files=no", "--", "src", "pyproject.toml",
                "benchmark.yaml")
    return {"commit": git("rev-parse", "HEAD"), "dirty": bool(dirty)}


def freeze_inputs(groups):
    """Check the prepared dataset and hash everything that the results depend on."""
    n = {"n_groups": len(groups), "n_categories": len({g["category"] for g in groups}),
         "n_flows": sum(g["n_flows"] for g in groups)}
    if n != EXPECTED:
        raise SystemExit(f"prepared dataset is {n}, expected {EXPECTED}: run `rhino prepare` again")
    kb_file = KB_DIR / "enterprise-attack-17.1.json"
    return {
        **n,
        "groups_llm_side_sha256": sha256([[g["id"], g["summary"]] for g in groups]),
        "labels_sha256": sha256([[g["id"], g["label"], g["category"], g["technique"], g["tactic"],
                                  g["n_flows"]] for g in groups]),
        "label_map_sha256": sha256(CICIDS2017_LABELS),
        "prompts_sha256": sha256((inspect.getsource(prompts) + llm_module.SYSTEM).encode()),
        "partitions_sha256": sha256(PARTITIONS["kc5"]),
        "attack_kb_sha256": sha256(kb_file.read_bytes()),
    }


def llm_view(group):
    """What the run side may see: no label, category or ground truth."""
    return {"id": group["id"], "summary": group["summary"]}


# ----------------------------------------------------------------------------- run side

def write_atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def call_stats(trace):
    """Attempts, failures, tokens and wall time of the calls in one trace."""
    stages = {(t["stage"]) for t in trace}
    final = {}
    for t in trace:
        final[t["stage"]] = t
    return {
        "calls": len(stages),
        "attempts": len(trace),
        "retries": len(trace) - len(stages),
        "malformed_attempts": sum(t["status"] == "malformed" for t in trace),
        "api_error_attempts": sum(t["status"] == "api_error" for t in trace),
        "exhausted_calls": sum(bool(t.get("exhausted")) for t in trace),
        "failed_stages": sorted(s for s, t in final.items() if t["status"] != "ok"),
        "prompt_tokens": sum(t.get("prompt_tokens") or 0 for t in trace),
        "output_tokens": sum(t.get("output_tokens") or 0 for t in trace),
        "missing_token_counts": sum(t["status"] != "api_error" and t.get("prompt_tokens") is None
                                    for t in trace),
        "max_context_tokens": max(((t.get("prompt_tokens") or 0) + (t.get("output_tokens") or 0)
                                   for t in trace), default=0),
        "truncated_answers": sum(t.get("done_reason") == "length" for t in trace),
        "llm_time_s": sum(t["latency_s"] for t in trace),
    }


def trace_text(header, trace):
    lines = [header, ""]
    for t in trace:
        lines.append(f"=== {t['stage']} | attempt {t['attempt']} | {t['status']}"
                     f"{' | EXHAUSTED' if t.get('exhausted') else ''} | {t['latency_s']:.1f} s | "
                     f"in {t.get('prompt_tokens')} / out {t.get('output_tokens')} tokens ===")
        if t.get("prompt"):
            lines += ["--- prompt ---", t["prompt"]]
        if t.get("thinking"):
            lines += ["--- thinking ---", t["thinking"]]
        if t.get("error"):
            lines += ["--- error ---", t["error"]]
        lines += ["--- answer ---", str(t.get("response")), ""]
    return "\n".join(lines)


def load_checkpoint(path, config_hash):
    """A finished group result, or None. A file from another configuration is an error."""
    if not path.exists():
        return None
    data = json.loads(path.read_text())  # an unreadable file is a hard error: inspect it
    if data.get("config_hash") != config_hash:
        raise SystemExit(f"{path} was written with another configuration")
    return data


def run_deployment(name, cfg, groups, kb, root, trials, inputs, resume):
    dep_dir = root / name
    settings = OllamaLLM(name, cfg).settings()
    settings["options"].pop("seed")  # the seed is the trial index
    run_config = {"deployment": name, "settings": settings, "inputs": inputs,
                  "groups": [g["id"] for g in groups], "methods": list(METHODS)}
    config_hash = sha256(run_config)
    config_file = dep_dir / "run_config.json"
    if config_file.exists():
        stored = json.loads(config_file.read_text())
        if not resume:
            raise SystemExit(f"{dep_dir} exists: pass --resume to continue it, or use another --out")
        if stored["config_hash"] != config_hash:
            raise SystemExit(f"{dep_dir} was started with another configuration; not resuming")
        revision = code_revision()
        if revision != stored["code_revision"]:
            print(f"  note: code revision {revision} differs from the start {stored['code_revision']}")
        stored.setdefault("resumed_at", []).append(time.strftime("%Y-%m-%d %H:%M:%S"))
        write_atomic(config_file, json.dumps(stored, indent=1))
    else:
        dep_dir.mkdir(parents=True, exist_ok=True)
        identity = OllamaLLM(name, cfg).identity()
        write_atomic(config_file, json.dumps({**run_config, "config_hash": config_hash,
                                              "identity": identity, "code_revision": code_revision(),
                                              "started_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                                             indent=1))
    print(f"{name}: {cfg['model']} at {cfg['url']}, trials {trials}, {len(groups)} groups")

    for trial in trials:
        llm = OllamaLLM(name, cfg, seed=trial)
        trial_dir = dep_dir / f"trial{trial}"
        for sub in ("abstraction", *METHODS):
            (trial_dir / sub).mkdir(parents=True, exist_ok=True)
        for group in groups:
            gid = group["id"]
            abs_file = trial_dir / "abstraction" / f"{gid}.json"
            record = load_checkpoint(abs_file, config_hash)
            if record is None:
                trace, t0 = [], time.time()
                behavior = abstraction(group, llm, trace)
                record = {"group_id": gid, "trial": trial, "config_hash": config_hash,
                          "behavior": behavior, "elapsed_s": time.time() - t0,
                          "stats": call_stats(trace), "trace": trace}
                write_atomic(abs_file, json.dumps(record, indent=1))
                (abs_file.with_suffix(".txt")).write_text(
                    trace_text(f"{name} | abstraction | trial {trial} | {gid}", trace))
            for method in METHODS:
                res_file = trial_dir / method / f"{gid}.json"
                if load_checkpoint(res_file, config_hash) is not None:
                    continue
                t0 = time.time()
                if method == "rhino":
                    result = run_rhino(group, llm, kb, record["behavior"])
                else:
                    result = run_baseline(method, group, llm, kb, record["behavior"])
                stats = call_stats(result["trace"])
                if stats["exhausted_calls"]:
                    outcome = "exhausted"
                elif not result["ranked"]:
                    outcome = "valid_empty"
                else:
                    outcome = "ok"
                result.update(group_id=gid, method=method, trial=trial, deployment=name,
                              config_hash=config_hash, outcome=outcome,
                              elapsed_s=time.time() - t0, stats=stats,
                              abstraction={"file": str(abs_file.relative_to(root)),
                                           "cache": "hit", "elapsed_s": record["elapsed_s"],
                                           "prompt_tokens": record["stats"]["prompt_tokens"],
                                           "output_tokens": record["stats"]["output_tokens"]})
                result.setdefault("refinement_fallback", False)
                write_atomic(res_file, json.dumps(result, indent=1))
                (res_file.with_suffix(".txt")).write_text(trace_text(
                    f"{name} | {method} | trial {trial} | {gid} | abstraction: "
                    f"{abs_file.with_suffix('.txt').relative_to(root)}", result["trace"]))
                top = [c["technique_id"] for c in result["ranked"]]
                print(f"  trial {trial} {gid} {method:7} {outcome:11} {stats['llm_time_s']:6.1f} s "
                      f"{top}", flush=True)


# ----------------------------------------------------------------------------- scoring side

def rank_of(gt, candidates):
    ids = [parent(c.get("technique_id")) for c in candidates or []]
    return ids.index(gt) + 1 if gt in ids else None


def gt_path(group, result):
    """Where the expected technique appears in RHINO's stages (rank, or None if absent)."""
    gt = group["technique"]
    parts = [j for j, p in enumerate(result.get("partials", []), 1)
             if rank_of(gt, p["candidates"]) is not None]
    fused, ranked = rank_of(gt, result.get("fused")), rank_of(gt, result.get("ranked"))
    if not parts:
        lost = "never proposed"
    elif fused is None:
        lost = "dropped at fusion"
    elif ranked is None:
        lost = "dropped at refinement"
    else:
        lost = "kept"
    return {"gt_partitions": parts, "gt_rank_fused": fused, "gt_rank_final": ranked,
            "gt_stage": lost}


def percentile(values, q):
    return float(np.percentile(values, q)) if values else None


def score_method_trial(groups, res_dir, kb, abs_dir):
    """One row of results.csv, and one row per group for predictions.csv."""
    metrics = evaluate_exp(groups, res_dir, kb)
    results, group_rows = [], []
    for g in groups:
        f = res_dir / f"{g['id']}.json"
        if f.exists():
            results.append((g, json.loads(f.read_text())))
    abstractions = {}
    for g, _ in results:
        a = abs_dir / f"{g['id']}.json"
        abstractions[g["id"]] = json.loads(a.read_text()) if a.exists() else None
    stats = [r["stats"] for _, r in results]
    elapsed = [r["elapsed_s"] for _, r in results]
    elapsed_full = [r["elapsed_s"] + r["abstraction"]["elapsed_s"] for _, r in results]
    row = {
        "coverage": f"{len(results)}/{len(groups)}",
        "n_results": len(results),
        "missing_groups": " ".join(metrics["missing_groups"]),
        "outcome_ok": sum(r["outcome"] == "ok" for _, r in results),
        "outcome_valid_empty": sum(r["outcome"] == "valid_empty" for _, r in results),
        "outcome_exhausted": sum(r["outcome"] == "exhausted" for _, r in results),
        "refinement_fallbacks": sum(bool(r.get("refinement_fallback")) for _, r in results),
        "calls": sum(s["calls"] for s in stats),
        "retries": sum(s["retries"] for s in stats),
        "malformed_attempts": sum(s["malformed_attempts"] for s in stats),
        "api_error_attempts": sum(s["api_error_attempts"] for s in stats),
        "exhausted_calls": sum(s["exhausted_calls"] for s in stats),
        "truncated_answers": sum(s["truncated_answers"] for s in stats),
        "max_context_tokens": max([s["max_context_tokens"] for s in stats] +
                                  [a["stats"]["max_context_tokens"] for a in abstractions.values() if a]
                                  or [0]),
        "input_tokens_method": sum(s["prompt_tokens"] for s in stats),
        "output_tokens_method": sum(s["output_tokens"] for s in stats),
        "input_tokens_full": sum(s["prompt_tokens"] + r["abstraction"]["prompt_tokens"]
                                 for s, (_, r) in zip(stats, results)),
        "output_tokens_full": sum(s["output_tokens"] + r["abstraction"]["output_tokens"]
                                  for s, (_, r) in zip(stats, results)),
        "wall_time_method_s": sum(elapsed),
        "wall_time_full_s": sum(elapsed_full),
        "group_latency_median_s": statistics.median(elapsed_full) if elapsed_full else None,
        "group_latency_p95_s": percentile(elapsed_full, 95),
    }
    for level in ("technique", "tactic"):
        for k in KS:
            for avg in ("micro", "macro"):
                row[f"{level}_top{k}_{avg}"] = metrics[f"{level}_top{k}_{avg}"]
    for k in (1, 5):
        for cat, v in metrics[f"technique_top{k}_per_category"].items():
            row[f"technique_top{k}_cat_{cat}"] = v
    for name in ("top1", "top5"):
        for tid, v in metrics[f"class_f1_{name}"].items():
            row[f"f1_{name}_{tid}"] = v
    for key in ("invalid_tt_rate_fused", "invalid_tt_rate_ranked", "tactic_mismatch_rate_top1"):
        row[key] = metrics[key]
    for g, r in results:
        grow = {"group": g["id"], "label": g["label"], "category": g["category"],
                "n_flows": g["n_flows"], "gt": g["technique"], "outcome": r["outcome"],
                "top5": " ".join(parent(c.get("technique_id")) for c in r["ranked"]),
                "gt_rank": rank_of(g["technique"], r["ranked"]),
                "refinement_fallback": r.get("refinement_fallback"),
                "elapsed_s": round(r["elapsed_s"], 2), "trace": str(res_dir / f"{g['id']}.txt")}
        if r["method"] == "rhino":
            grow.update(gt_path(g, r))
        group_rows.append(grow)
    return row, group_rows


def mean_sd(values):
    values = [v for v in values if v is not None]
    if not values:
        return None, None
    return float(np.mean(values)), float(np.std(values, ddof=1)) if len(values) > 1 else 0.0


def fmt(m, s):
    return "n/a" if m is None else f"{m:6.2f} ± {s:5.2f}"


def score(root, groups, kb, tracker=None):
    """Score every deployment found under `root`. Writes results.csv, predictions.csv and
    summary.txt in `root`. Returns the rows of results.csv."""
    dep_dirs = sorted(d for d in root.iterdir() if (d / "run_config.json").exists())
    rows, group_rows, dep_flows = [], [], {}
    for dep_dir in dep_dirs:
        config = json.loads((dep_dir / "run_config.json").read_text())
        dep_flows[dep_dir.name] = sum(g["n_flows"] for g in groups if g["id"] in config["groups"])
        scored = [g for g in groups if g["id"] in config["groups"]]
        for trial_dir in sorted(dep_dir.glob("trial*"), key=lambda p: int(p.name[5:])):
            trial = int(trial_dir.name[5:])
            for method in METHODS:
                row, grows = score_method_trial(scored, trial_dir / method, kb,
                                                trial_dir / "abstraction")
                head = {"deployment": dep_dir.name, "model": config["settings"]["model"],
                        "endpoint": config["settings"]["url"], "method": method, "trial": trial,
                        "config_hash": config["config_hash"][:12],
                        "resumed": bool(config.get("resumed_at"))}
                trace_ids = {}
                if tracker is not None and row["n_results"] == len(scored):
                    ids = tracker.log_method_trial(config, method, trial, row, trial_dir, dep_dir)
                    trace_ids = ids.pop("mlflow_trace_ids")
                    head.update(ids)
                rows.append({**head, **row})
                group_rows += [{**{k: head[k] for k in ("deployment", "method", "trial")}, **g,
                                **({"mlflow_trace_id": trace_ids.get(g["group"])} if trace_ids else {})}
                               for g in grows]
    if not rows:
        raise SystemExit(f"no benchmark results in {root}")
    _write_csv(root / "results.csv", rows)
    _write_csv(root / "predictions.csv", group_rows)
    (root / "summary.txt").write_text(summary_text(root, rows, group_rows, groups, dep_flows))
    print(f"wrote {root / 'results.csv'}, {root / 'predictions.csv'} and {root / 'summary.txt'}")
    return rows


def _write_csv(path, rows):
    fields = []
    for r in rows:
        fields += [k for k in r if k not in fields]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def summary_text(root, rows, group_rows, groups, dep_flows):
    out = [f"RHINO benchmark on CICIDS2017: {root}", ""]
    deps = list(dict.fromkeys(r["deployment"] for r in rows))
    by = {(r["deployment"], r["method"], r["trial"]): r for r in rows}

    out += ["1. Coverage and failures (per method, summed over trials)", ""]
    out.append(f"{'deployment':28} {'method':8} {'trials':>6} {'groups':>9} {'ok':>4} {'empty':>5} "
               f"{'exhaust':>7} {'fallbk':>6} {'retries':>7} {'malformed':>9} {'api_err':>7} "
               f"{'trunc':>5} {'max ctx':>7}")
    for d in deps:
        for m in METHODS:
            rs = [r for r in rows if r["deployment"] == d and r["method"] == m]
            if not rs:
                continue
            out.append(f"{d:28} {m:8} {len(rs):>6} "
                       f"{sum(r['n_results'] for r in rs):>4}/{sum(int(r['coverage'].split('/')[1]) for r in rs):<4} "
                       f"{sum(r['outcome_ok'] for r in rs):>4} {sum(r['outcome_valid_empty'] for r in rs):>5} "
                       f"{sum(r['outcome_exhausted'] for r in rs):>7} "
                       f"{sum(r['refinement_fallbacks'] for r in rs):>6} {sum(r['retries'] for r in rs):>7} "
                       f"{sum(r['malformed_attempts'] for r in rs):>9} "
                       f"{sum(r['api_error_attempts'] for r in rs):>7} "
                       f"{sum(r['truncated_answers'] for r in rs):>5} "
                       f"{max(r['max_context_tokens'] for r in rs):>7}")

    out += ["", "2. Paper comparison: technique top-1 micro accuracy (%), mean ± sample std over trials",
            "   Reference: Table IV, Llama-3.3-70B-Instruct on CICIDS2017.", ""]
    out.append(f"{'deployment':28} {'method':8} {'n':>2} {'accuracy':>16} {'paper':>16} {'gap (pp)':>9}")
    for d in deps:
        for m in METHODS:
            vals = [by[k]["technique_top1_micro"] for k in by if k[0] == d and k[1] == m]
            if not vals:
                continue
            mu, sd = mean_sd(vals)
            ref = TABLE_IV[m]
            out.append(f"{d:28} {m:8} {len(vals):>2} {fmt(mu, sd):>16} {fmt(*ref):>16} "
                       f"{mu - ref[0]:>+9.2f}")

    out += ["", "3. Paired RHINO gain over the baselines (technique top-1 micro, pp; same trial and",
            "   abstraction). Paper Table IV gains: +74.74 over CoT, +80.41 over Vanilla.", ""]
    for d in deps:
        for base in ("cot", "vanilla"):
            diffs = [by[(d, "rhino", t)]["technique_top1_micro"] - by[(d, base, t)]["technique_top1_micro"]
                     for (dd, m, t) in by if dd == d and m == "rhino" and (d, base, t) in by]
            if diffs:
                mu, sd = mean_sd(diffs)
                out.append(f"{d:28} RHINO - {base:8} {fmt(mu, sd)}  per trial: "
                           + ", ".join(f"{x:+.2f}" for x in diffs))

    for level in ("technique", "tactic"):
        out += ["", f"4{'a' if level == 'technique' else 'b'}. {level.capitalize()}-level micro and "
                f"macro accuracy (%), mean ± std over trials", ""]
        out.append(f"{'deployment':28} {'method':8} " + " ".join(
            f"{f'top-{k} {avg}':>16}" for avg in ("micro", "macro") for k in KS))
        for d in deps:
            for m in METHODS:
                rs = [by[k] for k in by if k[0] == d and k[1] == m]
                if rs:
                    out.append(f"{d:28} {m:8} " + " ".join(
                        f"{fmt(*mean_sd([r[f'{level}_top{k}_{avg}'] for r in rs])):>16}"
                        for avg in ("micro", "macro") for k in KS))
        out.append("")
        out.append(f"   Paper Table II, CICIDS2017 {level}-level micro (top-1 / top-3 / top-5 means):")
        for backbone, methods in TABLE_II[level].items():
            out.append(f"   {backbone:9} " + "   ".join(
                f"{m} {'/'.join(f'{v:.2f}' for v in vals)}" for m, vals in methods.items()))

    cats = sorted({g["category"] for g in groups})
    out += ["", "5. Technique top-1 accuracy per category (%), mean over trials "
            "(flow-weighted inside a category)", ""]
    out.append(f"{'deployment':28} {'method':8} " + " ".join(f"{c[:11]:>11}" for c in cats))
    for d in deps:
        for m in METHODS:
            rs = [by[k] for k in by if k[0] == d and k[1] == m]
            if rs:
                out.append(f"{d:28} {m:8} " + " ".join(
                    f"{np.mean([r.get(f'technique_top1_cat_{c}', np.nan) for r in rs]):>11.1f}"
                    for c in cats))

    out += ["", "6. g007 (DoS Hulk, 51.7% of the flow weight; expected T1499): rank of T1499 per trial",
            "   and, for RHINO, where it appears in the stages (partitions that propose it, rank after",
            "   fusion, rank after refinement).", ""]
    for d in deps:
        for m in METHODS:
            gs = [g for g in group_rows if g["deployment"] == d and g["method"] == m and g["group"] == "g007"]
            for g in sorted(gs, key=lambda g: g["trial"]):
                line = (f"{d:28} {m:8} trial {g['trial']}: rank {g['gt_rank'] or '-'}  "
                        f"top5 [{g['top5']}]")
                if m == "rhino":
                    line += (f"  partitions {g['gt_partitions'] or '-'} fused {g['gt_rank_fused'] or '-'}"
                             f" final {g['gt_rank_final'] or '-'} ({g['gt_stage']})")
                out.append(line)

    out += ["", "7. RHINO: where the expected technique is lost, over all groups and trials "
            "(count of group predictions)", ""]
    stages = ("never proposed", "dropped at fusion", "dropped at refinement", "kept")
    out.append(f"{'deployment':28} " + " ".join(f"{s:>21}" for s in stages))
    for d in deps:
        gs = [g for g in group_rows if g["deployment"] == d and g["method"] == "rhino"]
        if gs:
            out.append(f"{d:28} " + " ".join(f"{sum(g['gt_stage'] == s for g in gs):>21}" for s in stages))

    out += ["", "8. Cost per trial (mean over trials). 'full' counts the shared abstraction in every",
            "   method; 'deployment actual' counts it once per group and trial.", ""]
    out.append(f"{'deployment':28} {'method':8} {'in tok full':>12} {'out tok full':>12} "
               f"{'in tok meth':>12} {'out tok meth':>12} {'wall s full':>11} {'median s':>9} {'p95 s':>8}")
    for d in deps:
        for m in METHODS:
            rs = [by[k] for k in by if k[0] == d and k[1] == m]
            if rs:
                avg = lambda key: float(np.mean(v)) if (v := [r[key] for r in rs if r[key] is not None]) \
                    else float('nan')
                out.append(f"{d:28} {m:8} {avg('input_tokens_full'):>12,.0f} "
                           f"{avg('output_tokens_full'):>12,.0f} {avg('input_tokens_method'):>12,.0f} "
                           f"{avg('output_tokens_method'):>12,.0f} {avg('wall_time_full_s'):>11,.0f} "
                           f"{avg('group_latency_median_s'):>9.1f} {avg('group_latency_p95_s'):>8.1f}")
        actual = actual_cost(root / d)
        if actual:
            out.append(f"{d:28} {'actual':8} {actual['input_tokens'] / actual['trials']:>12,.0f} "
                       f"{actual['output_tokens'] / actual['trials']:>12,.0f} {'':>12} {'':>12} "
                       f"{actual['wall_s'] / actual['trials']:>11,.0f}   (all methods + abstraction once)")

    out += ["", "9. Sensitivity (not the main metric): technique top-1 / top-5 micro accuracy (%) when",
            "   T1498 Network Denial of Service is also accepted for the DoS/DDoS groups (expected T1499",
            "   Endpoint Denial of Service). Mean ± std over trials.", ""]
    for d in deps:
        total = dep_flows[d]
        for m in METHODS:
            vals = {1: [], 5: []}
            for t in sorted({k[2] for k in by if k[0] == d and k[1] == m}):
                gs = [g for g in group_rows if (g["deployment"], g["method"], g["trial"]) == (d, m, t)]
                for k in vals:
                    hit = sum(g["n_flows"] for g in gs
                              if any(x == g["gt"] or (g["category"] == "DoS/DDoS" and x == "T1498")
                                     for x in g["top5"].split()[:k]))
                    vals[k].append(100 * hit / total)
            if vals[1]:
                out.append(f"{d:28} {m:8} top-1 {fmt(*mean_sd(vals[1]))}   top-5 {fmt(*mean_sd(vals[5]))}")

    out += ["", "10. Representative traces (trial 1)", ""]
    for d in deps:
        for gid in ("g007", "g010"):
            path = root / d / "trial1" / "rhino" / f"{gid}.txt"
            if path.exists():
                out.append(f"   {path}")
    return "\n".join(out) + "\n"


def actual_cost(dep_dir):
    """Tokens and LLM time of a deployment with each abstraction counted once."""
    total = {"input_tokens": 0, "output_tokens": 0, "wall_s": 0.0, "trials": 0}
    for trial_dir in dep_dir.glob("trial*"):
        total["trials"] += 1
        for f in trial_dir.glob("*/g*.json"):
            r = json.loads(f.read_text())
            total["input_tokens"] += r["stats"]["prompt_tokens"]
            total["output_tokens"] += r["stats"]["output_tokens"]
            total["wall_s"] += r["elapsed_s"]
    return total if total["trials"] else None


# ----------------------------------------------------------------------------- pilot checks

def pilot_report(root, deployments, groups, n_full_groups, n_trials):
    """Checks of the pilot runs, and an estimate of the cost of the full sweep."""
    out = ["Pilot report", ""]
    for name in deployments:
        dep_dir = root / name
        config = json.loads((dep_dir / "run_config.json").read_text())
        num_ctx = config["settings"]["options"].get("num_ctx")
        files = sorted((dep_dir / "trial1").glob("*/g*.json"))
        results = [json.loads(f.read_text()) for f in files]
        abstractions = [r for r in results if "behavior" in r]
        methods = [r for r in results if "method" in r]
        problems = []
        expected = len(groups) * (1 + len(METHODS))
        if len(results) != expected:
            problems.append(f"{len(results)} of {expected} result files")
        for r in methods:
            final = {t["stage"]: t for t in r["trace"]}
            if r["method"] == "rhino":
                want = RHINO_STAGES if r.get("fused") else RHINO_STAGES[:-1]
                missing = [s for s in want if s not in final]
                if missing:
                    problems.append(f"{r['group_id']} rhino: stages missing {missing}")
            bad = [s for s, t in final.items() if t["status"] != "ok"]
            if bad:
                problems.append(f"{r['group_id']} {r['method']}: failed stages {bad}")
            if not Path(dep_dir / "trial1" / r["method"] / f"{r['group_id']}.txt").exists():
                problems.append(f"{r['group_id']} {r['method']}: no text trace")
        stats = [r["stats"] for r in results]
        malformed = sum(s["malformed_attempts"] for s in stats)
        api_errors = sum(s["api_error_attempts"] for s in stats)
        missing_tokens = sum(s["missing_token_counts"] for s in stats)
        max_ctx = max(s["max_context_tokens"] for s in stats) if stats else 0
        truncated = sum(s["truncated_answers"] for s in stats)
        thinking = sum(bool(t.get("thinking")) for r in results for t in r["trace"])
        per_group_s = sum(r["elapsed_s"] for r in results) / max(1, len(groups))
        per_group_tok = sum(s["prompt_tokens"] + s["output_tokens"] for s in stats) / max(1, len(groups))
        calls = sum(s["calls"] for s in stats)
        out += [f"{name}  ({config['settings']['model']} at {config['settings']['url']})",
                f"  identity: {json.dumps(_short_identity(config.get('identity', {})))}",
                f"  result files {len(results)} (abstraction {len(abstractions)}, methods {len(methods)}),"
                f" calls {calls}",
                f"  malformed attempts {malformed}, API errors {api_errors}, truncated answers "
                f"{truncated}, answers with thinking text {thinking}",
                f"  token counts missing in {missing_tokens} attempts",
                f"  longest prompt + answer: {max_ctx} tokens"
                + (f" of num_ctx {num_ctx} ({100 * max_ctx / num_ctx:.0f}%)" if num_ctx else ""),
                f"  per group (abstraction + 3 methods): {per_group_s:.0f} s, {per_group_tok:,.0f} tokens",
                f"  estimate for {n_full_groups} groups x {n_trials} trials: "
                f"{per_group_s * n_full_groups * n_trials / 3600:.1f} h, "
                f"{per_group_tok * n_full_groups * n_trials / 1e6:.2f} M tokens",
                "  checks: " + ("PASS" if not problems else "FAIL: " + "; ".join(problems)), ""]
    text = "\n".join(out)
    (root / "pilot_report.txt").write_text(text)
    print(text)


def model_details(identity):
    """Quantization, size and format from /api/show, or else from /api/tags (the cloud fills in
    only /api/show)."""
    out = {}
    for k in ("quantization_level", "parameter_size", "format", "family"):
        for source in ("show_details", "details"):
            value = (identity.get(source) or {}).get(k)
            if value:
                out[k] = value
                break
    return out


def _short_identity(identity):
    keep = ("digest", "size", "context_length")
    out = {k: identity.get(k) for k in keep if identity.get(k) is not None}
    out.update(model_details(identity))
    for k in ("tags_error", "show_error"):
        if identity.get(k):
            out[k] = identity[k][:120]
    return out


# ----------------------------------------------------------------------------- command

def main(args, groups_file):
    groups = json.loads(Path(groups_file).read_text())
    inputs = freeze_inputs(groups)
    config = yaml.safe_load(open(args.config))["deployments"]
    names = args.deployments or list(config)
    unknown = [n for n in names if n not in config]
    if unknown:
        raise SystemExit(f"unknown deployments {unknown}; choose from {', '.join(config)}")
    root = Path(args.out) / ("benchmark-pilot" if args.pilot else "benchmark") / args.dataset
    root.mkdir(parents=True, exist_ok=True)
    inputs_file = root / "inputs.json"
    if inputs_file.exists() and json.loads(inputs_file.read_text()) != inputs:
        raise SystemExit(f"{inputs_file} differs from the current inputs: use another --out")
    inputs_file.write_text(json.dumps(inputs, indent=1))

    selected = [g for g in groups if not args.pilot or g["id"] in PILOT_GROUPS]
    trials = [1] if args.pilot else list(range(1, args.trials + 1))
    kb = AttackKB()
    tracker = None
    if args.mlflow:
        from .tracking import Tracker  # MLflow is optional: imported only here
        tracker = Tracker(args.mlflow_uri, args.dataset)
    if not args.score_only:
        for name in names:
            run_deployment(name, config[name], [llm_view(g) for g in selected], kb, root, trials,
                           inputs, args.resume)
    score(root, groups, kb, tracker)
    if args.pilot:
        pilot_report(root, [n for n in names if (root / n / "run_config.json").exists()], selected,
                     len(groups), args.trials)
