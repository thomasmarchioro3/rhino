"""Optional MLflow tracking of `rhino benchmark --mlflow` (needs `uv sync --group dev`).

Layout: one experiment per dataset, one parent run per deployment, one child run per method and
trial. Each group prediction becomes one MLflow trace with one span per LLM call (attempt), built
after the fact from the recorded trace with the original timestamps. Abstractions are logged once
per group and trial (with the RHINO run) and linked from every method trace that reuses them, so
their time and tokens are counted once.

Reconcile the MLflow metrics with the CSV:
    uv run --group dev python -m rhino.tracking reconcile outputs/benchmark-pilot/CICIDS2017/results.csv
"""

import json
import math
import sys
from pathlib import Path

import mlflow
from mlflow import MlflowClient
from mlflow.entities import Metric, Param
from mlflow.entities.link import Link

from .benchmark import model_details

NS = 1_000_000_000


def _numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class Tracker:
    def __init__(self, uri, dataset):
        mlflow.set_tracking_uri(uri)
        self.uri = uri
        self.client = MlflowClient(uri)
        exp = self.client.get_experiment_by_name(dataset)
        self.exp_id = exp.experiment_id if exp else self.client.create_experiment(dataset)

    # ---------------------------------------------------------------- runs

    def _ids(self, dep_dir):
        f = dep_dir / "mlflow_ids.json"
        ids = json.loads(f.read_text()) if f.exists() else {}
        if ids.get("uri") != self.uri or ids.get("experiment_id") != self.exp_id:
            ids = {"uri": self.uri, "experiment_id": self.exp_id}
        return ids

    def _save_ids(self, dep_dir, ids):
        (dep_dir / "mlflow_ids.json").write_text(json.dumps(ids, indent=1))

    def _params(self, run_id, params):
        batch = [Param(k, str(v)[:6000]) for k, v in params.items() if v is not None]
        for i in range(0, len(batch), 100):
            self.client.log_batch(run_id, params=batch[i:i + 100])

    def _run_params(self, config):
        """Configuration, dataset fingerprint and model identity. The API key is never part of
        the configuration (only the cloud URL is), so nothing secret is logged."""
        s, identity = config["settings"], config.get("identity", {})
        details = model_details(identity)
        return {
            "deployment": config["deployment"], "model": s["model"], "endpoint": s["url"],
            "think": s["think"], "options": json.dumps(s["options"], sort_keys=True),
            "structured_output": s["structured_output"], "max_attempts": s["max_attempts"],
            "config_hash": config["config_hash"], "code_commit": config["code_revision"]["commit"],
            "code_dirty": config["code_revision"]["dirty"],
            "model_digest": identity.get("digest"), "model_context_length": identity.get("context_length"),
            "model_quantization": details.get("quantization_level"),
            "model_parameter_size": details.get("parameter_size"),
            **{f"dataset_{k}": v for k, v in config["inputs"].items()},
        }

    def _parent(self, config, ids):
        if ids.get("parent_run_id"):
            return ids["parent_run_id"]
        run = self.client.create_run(self.exp_id, run_name=config["deployment"],
                                     tags={"rhino.role": "deployment",
                                           "rhino.deployment": config["deployment"],
                                           "rhino.config_hash": config["config_hash"]})
        self._params(run.info.run_id, self._run_params(config))
        ids["parent_run_id"] = run.info.run_id
        return run.info.run_id

    def log_method_trial(self, config, method, trial, row, trial_dir, dep_dir):
        """Log one complete method-trial (once). Returns the MLflow ids for the local results."""
        ids = self._ids(dep_dir)
        key = f"{method}/trial{trial}"
        if key not in ids:
            parent = self._parent(config, ids)
            run = self.client.create_run(self.exp_id, run_name=f"{method}-trial{trial}", tags={
                "mlflow.parentRunId": parent, "rhino.role": "method_trial",
                "rhino.deployment": config["deployment"], "rhino.method": method,
                "rhino.trial": str(trial), "rhino.config_hash": config["config_hash"]})
            run_id = run.info.run_id
            self._params(run_id, {**self._run_params(config), "method": method, "trial": trial})
            metrics = [Metric(k, float(v), 0, 0) for k, v in row.items() if _numeric(v)]
            for i in range(0, len(metrics), 500):
                self.client.log_batch(run_id, metrics=metrics[i:i + 500])
            abs_key = f"abstraction/trial{trial}"
            abs_ids = ids.get(abs_key, {})
            traces = {}
            for f in sorted((trial_dir / method).glob("g*.json")):
                result = json.loads(f.read_text())
                gid = result["group_id"]
                if gid not in abs_ids:
                    record = json.loads((trial_dir / "abstraction" / f"{gid}.json").read_text())
                    abs_ids[gid] = self._log_trace(run_id, f"abstraction {gid}", record["trace"],
                                                   {"group_id": gid}, {"behavior": record["behavior"]},
                                                   {"rhino.group": gid, "rhino.stage": "abstraction",
                                                    "rhino.trial": str(trial)})
                traces[gid] = self._log_trace(run_id, f"{method} {gid}", result["trace"],
                                              {"group_id": gid}, {"ranked": result["ranked"]},
                                              {"rhino.group": gid, "rhino.method": method,
                                               "rhino.trial": str(trial),
                                               "rhino.outcome": result["outcome"]},
                                              result=result, abstraction_trace=abs_ids[gid])
            self.client.set_terminated(run_id, "FINISHED")
            ids[abs_key] = abs_ids
            ids[key] = {"run_id": run_id, "trace_ids": traces}
            self._save_ids(dep_dir, ids)
        return {"mlflow_parent_run_id": ids["parent_run_id"], "mlflow_run_id": ids[key]["run_id"],
                "mlflow_trace_ids": {g: t["trace_id"] for g, t in ids[key]["trace_ids"].items()}}

    # ---------------------------------------------------------------- traces

    def _log_trace(self, run_id, name, trace, inputs, outputs, tags, result=None,
                   abstraction_trace=None):
        start = min((t["start"] for t in trace), default=0.0)
        end = max((t["start"] + t["latency_s"] for t in trace), default=start)
        root = self.client.start_trace(name, span_type="CHAIN", inputs=inputs, tags=tags,
                                       experiment_id=self.exp_id, run_id=run_id,
                                       start_time_ns=int(start * NS))
        trace_id, root_id = root.trace_id, root.span_id
        if abstraction_trace:  # cache hit: zero time and tokens here, linked to the original
            span = self.client.start_span("abstraction (cached)", trace_id, root_id, span_type="RETRIEVER",
                                          attributes={"cache": "hit",
                                                      "abstraction_trace_id": abstraction_trace["trace_id"],
                                                      "prompt_tokens": 0, "output_tokens": 0},
                                          start_time_ns=int(start * NS),
                                          links=[Link(**abstraction_trace)])
            self.client.end_span(trace_id, span.span_id, end_time_ns=int(start * NS))
        parsed = _parsed_outputs(result) if result else {}
        for t in trace:
            span = self.client.start_span(
                t["stage"], trace_id, root_id, span_type="LLM",
                inputs={"prompt": t["prompt"] if t.get("prompt") else "(same prompt as attempt 1)"},
                attributes={k: t.get(k) for k in ("stage", "attempt", "status", "prompt_tokens",
                                                  "output_tokens", "latency_s", "done_reason",
                                                  "error", "http_status", "exhausted")
                            if t.get(k) is not None},
                start_time_ns=int(t["start"] * NS))
            out = {"answer": t.get("response")}
            if t.get("thinking"):
                out["thinking"] = t["thinking"]
            if t["status"] == "ok" and t["stage"] in parsed:
                out["parsed"] = parsed[t["stage"]]
            self.client.end_span(trace_id, span.span_id, outputs=out,
                                 status="OK" if t["status"] == "ok" else "ERROR",
                                 end_time_ns=int((t["start"] + t["latency_s"]) * NS))
            if t["stage"] == "fusion" and result and result.get("fused") is not None:
                # code-level ATT&CK validation between fusion and refinement (no LLM call)
                at = int((t["start"] + t["latency_s"]) * NS)
                v = self.client.start_span("attack_validation", trace_id, root_id, span_type="TOOL",
                                           inputs={"candidates": [c.get("technique_id") for c in result["fused"]]},
                                           start_time_ns=at)
                self.client.end_span(trace_id, v.span_id, end_time_ns=at, outputs={
                    "errors": {c.get("technique_id"): c.get("error") for c in result["fused"]}})
        self.client.end_trace(trace_id, outputs=outputs, end_time_ns=int(end * NS))
        return {"trace_id": trace_id, "span_id": root_id}


def _parsed_outputs(result):
    out = {}
    if result.get("intent") is not None:
        out["intent"] = result["intent"]
    for j, p in enumerate(result.get("partials", []), 1):
        out[f"tactic_group_{j}"] = p["candidates"]
    if result.get("fused") is not None:
        out["fusion"] = [c.get("technique_id") for c in result["fused"]]
    ranked = [c.get("technique_id") for c in result.get("ranked", [])]
    for stage in ("refine", "vanilla", "cot"):
        out[stage] = ranked
    return out


def reconcile(csv_path, uri="http://127.0.0.1:5000"):
    """Compare every numeric column of results.csv with the metric of the same MLflow run."""
    import csv
    client = MlflowClient(uri)
    checked, bad, runs = 0, [], 0
    with open(csv_path) as f:
        for row in csv.DictReader(f):
            if not row.get("mlflow_run_id"):
                continue
            runs += 1
            metrics = client.get_run(row["mlflow_run_id"]).data.metrics
            for k, v in row.items():
                try:
                    value = float(v)
                except (TypeError, ValueError):
                    continue
                if k in ("trial",) or not math.isfinite(value):
                    continue
                checked += 1
                if k not in metrics or abs(metrics[k] - value) > 1e-6 * max(1, abs(value)):
                    bad.append((row["deployment"], row["method"], row["trial"], k, v, metrics.get(k)))
    print(f"{runs} runs, {checked} values compared, {len(bad)} mismatches")
    for b in bad[:20]:
        print("  mismatch:", b)
    return not bad and runs > 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "reconcile":
        ok = reconcile(sys.argv[2], *(sys.argv[3:4]))
        sys.exit(0 if ok else 1)
    print(__doc__)
