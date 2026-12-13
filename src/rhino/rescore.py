"""Rescore saved benchmark results with a different ground-truth technique for some labels.
No model is called. Example:

    python -m rhino.rescore DDoS=T1498 --out results/benchmark-CICIDS2017/rescore-ddos-t1498.csv
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from .attack_kb import AttackKB
from .benchmark import METHODS, rank_of
from .evaluate import evaluate_exp

METRICS = ("technique_top1_micro", "technique_top5_micro", "technique_top1_macro",
           "technique_top5_macro")


def relabel(groups, overrides):
    """Copy of `groups` with the technique of each overridden label replaced (tactic unchanged)."""
    return [{**g, "technique": overrides.get(g["label"], g["technique"])} for g in groups]


def rescore(root, groups, kb, overrides):
    new_groups = relabel(groups, overrides)
    rows = []
    for dep_dir in sorted(d for d in root.iterdir() if (d / "run_config.json").exists()):
        ids = set(json.loads((dep_dir / "run_config.json").read_text())["groups"])
        old = [g for g in groups if g["id"] in ids]
        new = [g for g in new_groups if g["id"] in ids]
        for trial_dir in sorted(dep_dir.glob("trial*"), key=lambda p: int(p.name[5:])):
            for method in METHODS:
                res_dir = trial_dir / method
                before, after = evaluate_exp(old, res_dir, kb), evaluate_exp(new, res_dir, kb)
                changed = {1: 0, 5: 0}
                for g_old, g_new in zip(old, new):
                    if g_old["technique"] == g_new["technique"]:
                        continue
                    ranked = json.loads((res_dir / f"{g_old['id']}.json").read_text())["ranked"]
                    r_old, r_new = rank_of(g_old["technique"], ranked), rank_of(g_new["technique"], ranked)
                    for k in changed:
                        hit = lambda r: r is not None and r <= k
                        changed[k] += hit(r_old) != hit(r_new)
                row = {"deployment": dep_dir.name, "method": method, "trial": int(trial_dir.name[5:]),
                       "changed_top1": changed[1], "changed_top5": changed[5]}
                for m in METRICS:
                    row[f"{m}_before"], row[f"{m}_after"] = before[m], after[m]
                rows.append(row)
    return rows


def table(rows):
    lines = [f"{'deployment':28} {'method':8} {'changed top1/top5':>18} "
             + " ".join(f"{m.replace('technique_', ''):>24}" for m in METRICS),
             f"{'':28} {'':8} {'(of 3 trials)':>18} " + " ".join(f"{'before -> after (Δ pp)':>24}" for _ in METRICS)]
    keys = sorted({(r["deployment"], r["method"]) for r in rows}, key=lambda k: (k[0], list(METHODS).index(k[1])))
    for dep, method in keys:
        sel = [r for r in rows if r["deployment"] == dep and r["method"] == method]
        cells = []
        for m in METRICS:
            b, a = np.mean([r[f"{m}_before"] for r in sel]), np.mean([r[f"{m}_after"] for r in sel])
            cells.append(f"{b:6.2f} -> {a:6.2f} ({a - b:+6.2f})")
        changed = f"{sum(r['changed_top1'] for r in sel)}/{sum(r['changed_top5'] for r in sel)}"
        lines.append(f"{dep:28} {method:8} {changed:>18} " + " ".join(f"{c:>24}" for c in cells))
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("overrides", nargs="+", help="LABEL=TECHNIQUE, e.g. DDoS=T1498")
    p.add_argument("--root", type=Path, default=Path("outputs/benchmark/CICIDS2017"))
    p.add_argument("--groups-file", type=Path, default=Path("outputs/CICIDS2017/groups.json"))
    p.add_argument("--out", type=Path, required=True, help="CSV file to write")
    args = p.parse_args()
    overrides = dict(o.split("=", 1) for o in args.overrides)
    groups = json.loads(args.groups_file.read_text())
    unknown = set(overrides) - {g["label"] for g in groups}
    if unknown:
        raise SystemExit(f"unknown labels: {sorted(unknown)}")
    rows = rescore(args.root, groups, AttackKB(), overrides)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    text = table(rows)
    args.out.with_suffix(".txt").write_text(
        f"Rescore with {', '.join(args.overrides)} (no model calls). Mean over trials.\n"
        "'changed' counts group predictions whose top-1 / top-5 hit changes, summed over trials.\n\n"
        + text + "\n")
    print(text)


if __name__ == "__main__":
    main()
