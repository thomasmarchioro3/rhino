"""Metrics of paper Sec. V-A: micro/macro top-K accuracy at technique and tactic level, invalid-TT
rate, tactical consistency (mismatch rate), and one-vs-rest class-wise F1."""

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from sklearn.metrics import precision_recall_fscore_support

KS = (1, 3, 5)


def parent(tid):
    return (tid or "").strip().upper().split(".")[0]


def evaluate_exp(groups, res_dir, kb):
    hits, weights, cats = defaultdict(list), [], []
    invalid = {"fused": [0, 0], "ranked": [0, 0]}
    mismatch = {k: [0, 0] for k in KS}  # [flows with wrong tactic, flows with correct technique]
    y_true, y_top1, y_top5 = [], [], []
    missing = []
    for g in groups:
        f = Path(res_dir) / f"{g['id']}.json"
        if not f.exists():
            missing.append(g["id"])
        res = json.loads(f.read_text()) if f.exists() else {"ranked": []}
        ranked = res["ranked"]
        techs = [parent(c["technique_id"]) for c in ranked]
        tactics = [kb.tactic(c.get("tactic")) for c in ranked]
        for k in KS:
            tech_hit = g["technique"] in techs[:k]
            hits[("technique", k)].append(tech_hit)
            hits[("tactic", k)].append(g["tactic"] in tactics[:k])
            if tech_hit:
                i = techs.index(g["technique"])
                mismatch[k][1] += g["n_flows"]
                mismatch[k][0] += g["n_flows"] * (tactics[i] != g["tactic"])
        for stage in invalid:
            for c in res.get(stage, []):
                invalid[stage][0] += c.get("error") is not None
                invalid[stage][1] += 1
        weights.append(g["n_flows"])
        cats.append(g["category"])
        y_true.append(g["technique"])
        y_top1.append(techs[0] if techs else "none")
        y_top5.append(g["technique"] if g["technique"] in techs[:5] else y_top1[-1])

    w = np.array(weights, dtype=float)
    out = {"missing_groups": missing}
    for (level, k), h in hits.items():
        h = np.array(h, dtype=float)
        per_cat = {c: float(np.average(h[[x == c for x in cats]], weights=w[[x == c for x in cats]]))
                   for c in sorted(set(cats))}
        out[f"{level}_top{k}_micro"] = 100 * float(np.average(h, weights=w))
        out[f"{level}_top{k}_macro"] = 100 * float(np.mean(list(per_cat.values())))
        out[f"{level}_top{k}_per_category"] = {c: 100 * v for c, v in per_cat.items()}
    for stage, (bad, total) in invalid.items():
        out[f"invalid_tt_rate_{stage}"] = 100 * bad / total if total else None
    for k, (bad, total) in mismatch.items():
        out[f"tactic_mismatch_rate_top{k}"] = 100 * bad / total if total else None
    labels = sorted(set(y_true))
    for name, y_pred in (("top1", y_top1), ("top5", y_top5)):
        _, _, f1, _ = precision_recall_fscore_support(y_true, y_pred, labels=labels, sample_weight=w,
                                                      average=None, zero_division=0)
        out[f"class_f1_{name}"] = dict(zip(labels, map(float, f1)))
    tokens = 0
    for f in Path(res_dir).glob("g*.json"):
        tokens += sum(t["tokens"] or 0 for t in json.loads(f.read_text()).get("trace", []))
    out["tokens_excluding_abstraction"] = tokens
    return out


def check(groups, method_dir, kb, exps=None):
    method_dir = Path(method_dir)
    exp_dirs = sorted(method_dir.glob("exp*")) if not exps else [method_dir / f"exp{e}" for e in exps]
    per_exp = {d.name: evaluate_exp(groups, d, kb) for d in exp_dirs}
    if not per_exp:
        raise SystemExit(f"No results found in {method_dir}")
    summary = {}
    for key, v in next(iter(per_exp.values())).items():
        if isinstance(v, (int, float)) and v is not None:
            vals = np.array([r[key] for r in per_exp.values() if r[key] is not None], dtype=float)
            summary[key] = {"mean": float(vals.mean()),
                            "std": float(vals.std(ddof=1)) if len(vals) > 1 else 0.0}
    (method_dir / "metrics.json").write_text(json.dumps({"summary": summary, "per_exp": per_exp},
                                                        indent=1))
    print(f"\n{method_dir}  ({len(per_exp)} trial(s): {', '.join(per_exp)})")
    for d, r in per_exp.items():
        if r["missing_groups"]:
            print(f"  WARNING {d}: no result for {len(r['missing_groups'])} groups (counted as wrong)")
    fmt = lambda k: f"{summary[k]['mean']:6.2f}±{summary[k]['std']:5.2f}"
    print(f"{'':22}" + "".join(f"{'Top-' + str(k):>15}" for k in KS))
    for level in ("technique", "tactic"):
        for avg in ("micro", "macro"):
            print(f"  {level + ' ' + avg:20}" + "".join(f"{fmt(f'{level}_top{k}_{avg}'):>15}" for k in KS))
    for k in ("invalid_tt_rate_fused", "invalid_tt_rate_ranked", "tactic_mismatch_rate_top1"):
        if k in summary:
            print(f"  {k:32} {fmt(k)} %")
    print(f"  {'tokens (w/o abstraction)':32} {summary['tokens_excluding_abstraction']['mean']:,.0f}")
    first = next(iter(per_exp.values()))
    print("  per-category technique top-1 / top-5 (first trial):")
    for c, v in first["technique_top1_per_category"].items():
        print(f"    {c:14} {v:6.1f}  {first['technique_top5_per_category'][c]:6.1f}")
    return summary
