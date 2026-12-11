"""RHINO: abstraction -> partitioned inference -> knowledge-grounded refinement (paper Sec. IV),
plus the ablation variants and the Vanilla / CoT baselines."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import prompts as P
from .attack_kb import PARTITIONS

# method name -> options of run_rhino (None marks a single-prompt baseline)
METHODS = {
    "rhino": {},
    "rhino-noabs": {"abstraction": False},
    "rhino-noref": {"refinement": False},
    "rhino-kc3": {"partition": "kc3"},
    "rhino-kc7": {"partition": "kc7"},
    "rhino-random5": {"partition": "random5"},
    "rhino-nopart": {"partition": "none"},
    "vanilla": None,
    "cot": None,
}


def _dump(x):
    return json.dumps(x, indent=1, ensure_ascii=False)


def _candidates(out, key):
    items = out.get(key) if isinstance(out, dict) else None
    return [c for c in (items or []) if isinstance(c, dict) and c.get("technique_id")]


def abstraction(group, llm, trace):
    """B_i = (a_i, d_i) = M(p_abs, f_i)."""
    out = llm.json(P.ABSTRACTION.format(flow=_dump(group["summary"]), notes=P.FIELD_NOTES),
                   trace, "abstraction")
    return {"attributes": out.get("attributes", {}), "description": out.get("description", "")}


def behavior_text(behavior):
    return (f"Structured attributes:\n{_dump(behavior['attributes'])}\n\n"
            f"Behavior description:\n{behavior['description']}")


def flow_text(group):
    return f"Flow summary:\n{_dump(group['summary'])}\n\n{P.FIELD_NOTES}"


def run_rhino(group, llm, kb, behavior, partition="kc5", abstraction=True, refinement=True):
    trace = []
    B = behavior_text(behavior) if abstraction else flow_text(group)
    intent = llm.json(P.INTENT.format(behavior=B), trace, "intent").get("intent", "")

    partials = []
    for j, tactics in enumerate(PARTITIONS[partition], 1):
        out = llm.json(P.GROUP_TT.format(behavior=B, intent=intent, tactics=", ".join(tactics),
                                         catalog=kb.group_catalog(tactics), schema=P.CANDIDATE_SCHEMA),
                       trace, f"tactic_group_{j}")
        partials.append({"tactic_group": tactics, "candidates": _candidates(out, "candidates")})

    fused = _candidates(llm.json(P.FUSION.format(behavior=B, intent=intent, partials=_dump(partials),
                                                 schema=P.CANDIDATE_SCHEMA), trace, "fusion"),
                        "candidates")[:5]
    annotated = kb.annotate(fused)
    ranked = fused
    if refinement and fused:
        refined = _candidates(llm.json(P.REFINE.format(flow=_dump(group["summary"]), behavior=B,
                                                       candidates=_dump(annotated)), trace, "refine"),
                              "ranked")
        if refined:  # keep the fusion output if refinement failed to answer
            ranked = sorted(refined, key=lambda c: -float(c.get("score") or 0))[:5]
    return {"intent": intent, "partials": partials, "fused": annotated, "ranked": kb.annotate(ranked),
            "trace": trace}


def run_baseline(method, group, llm, kb, behavior):
    trace = []
    template = P.VANILLA if method == "vanilla" else P.COT
    out = llm.json(template.format(behavior=behavior_text(behavior), schema=P.CANDIDATE_SCHEMA),
                   trace, method)
    return {"ranked": kb.annotate(_candidates(out, "ranked")[:5]), "trace": trace}


def run(groups, llm, kb, method, out_dir, exp, workers=1):
    """Run one method over all groups; results are written per group, so runs can be resumed.
    The abstraction output is computed once per (model, trial) and shared by all methods, as in
    the paper where every baseline consumes the same abstracted narratives."""
    root = Path(out_dir) / llm.tag
    abs_dir = root / "abstraction" / f"exp{exp}"
    res_dir = root / method / f"exp{exp}"
    abs_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)
    opts = METHODS[method]

    def one(group):
        res_file = res_dir / f"{group['id']}.json"
        if res_file.exists():
            return
        full = root / "rhino" / f"exp{exp}" / f"{group['id']}.json"
        if method == "rhino-noref" and full.exists():
            # Same calls as the full pipeline up to fusion: reuse them instead of re-querying.
            r = json.loads(full.read_text())
            r["trace"] = [t for t in r["trace"] if t["stage"] != "refine"]
            res_file.write_text(_dump({**r, "ranked": r["fused"], "reused_from": str(full)}))
            return
        abs_file = abs_dir / f"{group['id']}.json"
        if opts and opts.get("abstraction") is False:
            behavior = None
        elif abs_file.exists():
            behavior = json.loads(abs_file.read_text())["behavior"]
        else:
            trace = []
            behavior = abstraction(group, llm, trace)
            abs_file.write_text(_dump({"behavior": behavior, "trace": trace}))
        if opts is None:
            result = run_baseline(method, group, llm, kb, behavior)
        else:
            result = run_rhino(group, llm, kb, behavior, **opts)
        result["group_id"] = group["id"]
        res_file.write_text(_dump(result))
        top = [c["technique_id"] for c in result["ranked"]]
        print(f"  {group['id']} ({group['label']}, gt {group['technique']}): {top}")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, groups))
    return res_dir
