"""RHINO reimplementation: `rhino prepare | run | check | benchmark` (see README.md)."""

import argparse
import json
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(prog="rhino")
    sub = ap.add_subparsers(dest="cmd", required=True)
    bench = sub.add_parser("benchmark", help="RHINO, Vanilla and CoT on the Ollama deployments")
    bench.add_argument("-d", "--dataset", default="CICIDS2017")
    bench.add_argument("--out", default="outputs", help="output root directory")
    bench.add_argument("--groups-file", help="prepared groups (default: outputs/<dataset>/groups.json)")
    bench.add_argument("-c", "--config", default="benchmark.yaml")
    bench.add_argument("--deployments", nargs="*", help="names in the config (default: all)")
    bench.add_argument("--trials", type=int, default=3)
    bench.add_argument("--pilot", action="store_true", help="only g007 and g010, one trial, "
                       "in outputs/benchmark-pilot")
    bench.add_argument("--resume", action="store_true", help="continue a stopped run")
    bench.add_argument("--score-only", action="store_true", help="only score the existing results")
    bench.add_argument("--mlflow", action="store_true", help="also log to MLflow (uv sync --group dev)")
    bench.add_argument("--mlflow-uri", default="http://127.0.0.1:5000")
    for name in ("prepare", "run", "check"):
        p = sub.add_parser(name)
        p.add_argument("-d", "--dataset", default="CICIDS2017")
        p.add_argument("--out", default="outputs", help="output root directory")
        if name == "prepare":
            p.add_argument("--data-dir", default="data/cicids2017")
        else:
            p.add_argument("-p", "--provider", default="ollama", help="provider name in config.yaml")
            p.add_argument("-m", "--method", default="rhino")
            p.add_argument("-c", "--config", default="config.yaml")
        if name == "run":
            p.add_argument("-e", "--exp", type=int, default=1, help="trial index")
            p.add_argument("-w", "--workers", type=int, default=1, help="parallel groups")
            p.add_argument("--groups", nargs="*", help="only these group ids (e.g. g007)")
        if name == "check":
            p.add_argument("-e", "--exp", type=int, nargs="*", help="trial indices (default: all)")
    args = ap.parse_args()

    out = Path(args.out) / args.dataset
    groups_file = out / "groups.json"
    if args.cmd == "benchmark":
        from .benchmark import main as benchmark
        benchmark(args, args.groups_file or Path("outputs") / args.dataset / "groups.json")
        return
    if args.cmd == "prepare":
        from .preprocess import prepare
        prepare(args.dataset, args.data_dir, groups_file)
        return

    from .attack_kb import AttackKB
    from .llm import LLM
    from .pipeline import METHODS
    if args.method not in METHODS:
        raise SystemExit(f"unknown method {args.method}; choose from {', '.join(METHODS)}")
    if not groups_file.exists():
        raise SystemExit(f"{groups_file} not found: run `rhino prepare -d {args.dataset}` first")
    groups = json.loads(groups_file.read_text())
    kb = AttackKB()
    llm = LLM(args.provider, args.config)

    if args.cmd == "run":
        from .pipeline import run
        todo = [g for g in groups if not args.groups or g["id"] in args.groups]
        print(f"{args.method} on {args.dataset} with {llm.tag}, trial {args.exp}: {len(todo)} groups")
        run(todo, llm, kb, args.method, out, args.exp, args.workers)
    else:
        from .evaluate import check
        check(groups, out / llm.tag / args.method, kb, args.exp)
