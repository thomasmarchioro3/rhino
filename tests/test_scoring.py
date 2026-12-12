"""Scorer check on a hand-calculated weighted example. Run: uv run python tests/test_scoring.py
(or pytest, with `uv sync --group dev`)."""

import json
import tempfile
from pathlib import Path

from rhino.attack_kb import AttackKB
from rhino.evaluate import evaluate_exp

# Three groups in two categories. Weights (flows): 10, 30, 60.
GROUPS = [
    {"id": "g0", "category": "A", "technique": "T1110", "tactic": "Credential Access", "n_flows": 10},
    {"id": "g1", "category": "A", "technique": "T1110", "tactic": "Credential Access", "n_flows": 30},
    {"id": "g2", "category": "B", "technique": "T1499", "tactic": "Impact", "n_flows": 60},
]
C = lambda tid, tactic: {"technique_id": tid, "tactic": tactic}
RESULTS = {
    # g0: right technique at rank 1 (sub-technique counts as its parent).
    "g0": [C("T1110.001", "Credential Access"), C("T1046", "Discovery")],
    # g1: right technique at rank 2; rank 1 has the right tactic with another technique.
    "g1": [C("T1555", "Credential Access"), C("T1110", "Credential Access")],
    # g2: valid empty prediction (a miss at every K).
    "g2": [],
}


def test_weighted_example():
    with tempfile.TemporaryDirectory() as tmp:
        for gid, ranked in RESULTS.items():
            Path(tmp, f"{gid}.json").write_text(json.dumps({"ranked": ranked, "trace": []}))
        m = evaluate_exp(GROUPS, tmp, AttackKB())
    # Technique top-1 hits: g0 only. Micro = 10 / 100 = 10 %.
    # Macro: category A = 10 / (10 + 30) = 25 %, B = 0 %; mean = 12.5 %.
    assert abs(m["technique_top1_micro"] - 10.0) < 1e-9
    assert abs(m["technique_top1_macro"] - 12.5) < 1e-9
    # Top-3 hits: g0 and g1. Micro = 40 %; macro = (100 + 0) / 2 = 50 %.
    assert abs(m["technique_top3_micro"] - 40.0) < 1e-9
    assert abs(m["technique_top3_macro"] - 50.0) < 1e-9
    # Tactic top-1: g0 and g1 have Credential Access at rank 1. Micro = 40 %, macro = 50 %.
    assert abs(m["tactic_top1_micro"] - 40.0) < 1e-9
    assert abs(m["tactic_top1_macro"] - 50.0) < 1e-9
    assert m["technique_top1_per_category"] == {"A": 25.0, "B": 0.0}
    assert m["missing_groups"] == []


def test_missing_group_counts_as_miss():
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "g0.json").write_text(json.dumps({"ranked": RESULTS["g0"], "trace": []}))
        m = evaluate_exp(GROUPS, tmp, AttackKB())
    assert m["missing_groups"] == ["g1", "g2"]
    assert abs(m["technique_top1_micro"] - 10.0) < 1e-9


if __name__ == "__main__":
    test_weighted_example()
    test_missing_group_counts_as_miss()
    print("scoring tests passed")
