"""Preprocessing module (paper Sec. IV-A): group malicious flows, filter repetitive
scan traffic with an Isolation Forest, and compress each group into a flow summary."""

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

SEED = 42
SCAN_DESTINATIONS = 50   # a source contacting more distinct (dst_ip, dst_port) is a scanner
IF_DROP_FRACTION = 0.8   # paper: contamination=0.8 (see README: share of repetitive probes removed)

# CICIDS2017 label -> (attack category, ground-truth technique, its tactic).
# One primary technique per category, as in the paper's evaluation formulation.
# "- Attempted" and Infiltration labels are not used (the paper's Table I lists 7 categories).
CICIDS2017_LABELS = {
    "FTP-Patator": ("FTP-Patator", "T1110", "Credential Access"),
    "SSH-Patator": ("SSH-Patator", "T1110", "Credential Access"),
    "DoS Hulk": ("DoS/DDoS", "T1499", "Impact"),
    "DoS GoldenEye": ("DoS/DDoS", "T1499", "Impact"),
    "DoS Slowloris": ("DoS/DDoS", "T1499", "Impact"),
    "DoS Slowhttptest": ("DoS/DDoS", "T1499", "Impact"),
    "DDoS": ("DoS/DDoS", "T1499", "Impact"),
    "Heartbleed": ("Heartbleed", "T1190", "Initial Access"),
    "Web Attack - Brute Force": ("Web Attack", "T1190", "Initial Access"),
    "Web Attack - XSS": ("Web Attack", "T1190", "Initial Access"),
    "Web Attack - SQL Injection": ("Web Attack", "T1190", "Initial Access"),
    "Botnet": ("Botnet", "T1071", "Command and Control"),
    "Portscan": ("Portscan", "T1046", "Discovery"),
}

FLAGS = ["FIN", "SYN", "RST", "PSH", "ACK", "URG"]
COLUMNS = {
    "Src IP": "src_ip", "Src Port": "src_port", "Dst IP": "dst_ip", "Dst Port": "dst_port",
    "Protocol": "proto", "Timestamp": "ts", "Flow Duration": "duration_us",
    "Total Fwd Packet": "fwd_pkts", "Total Bwd packets": "bwd_pkts",
    "Total Length of Fwd Packet": "fwd_bytes", "Total Length of Bwd Packet": "bwd_bytes",
    "FWD Init Win Bytes": "fwd_init_win", "Bwd Init Win Bytes": "bwd_init_win",
    **{f"{f} Flag Count": f.lower() for f in FLAGS},
    "Label": "label",
}
PROTOCOLS = {6: "TCP", 17: "UDP", 1: "ICMP"}
SERVICES = {20: "ftp-data", 21: "ftp", 22: "ssh", 23: "telnet", 25: "smtp", 53: "dns", 80: "http",
            110: "pop3", 139: "netbios-ssn", 143: "imap", 443: "https", 444: "tls (non-standard port)",
            445: "smb", 3306: "mysql", 3389: "rdp", 8080: "http-alt"}


def load_cicids2017(data_dir="data/cicids2017"):
    frames = []
    for csv in sorted(Path(data_dir).glob("*.csv")):
        print(f"  reading {csv} ...")
        df = pd.read_csv(csv, usecols=list(COLUMNS)).rename(columns=COLUMNS)
        frames.append(df[df.label.isin(CICIDS2017_LABELS)])
    df = pd.concat(frames, ignore_index=True)
    df["ts"] = pd.to_datetime(df.ts, format="mixed")
    return df


def binomial_sample_size(population, z=1.96, p=0.5, e=0.1):
    """Sample size for a proportion at 95% confidence and margin e, with finite-population
    correction (paper: binomial sampling, 95% confidence, e=0.1)."""
    n0 = z * z * p * (1 - p) / (e * e)
    return min(population, math.ceil(n0 / (1 + (n0 - 1) / population)))


def isolation_forest_filter(df):
    """Keep the least repetitive (most anomalous) share of a scanning source's flows."""
    feats = df[["dst_port", "duration_us", "fwd_pkts", "bwd_pkts", "fwd_bytes", "bwd_bytes",
                "fwd_init_win", "bwd_init_win", *[f.lower() for f in FLAGS]]]
    X = np.log1p(feats.clip(lower=0).to_numpy(dtype=float))
    forest = IsolationForest(n_estimators=100, random_state=SEED).fit(X)
    score = forest.score_samples(X)  # lower = more anomalous
    keep = score <= np.quantile(score, 1 - IF_DROP_FRACTION)
    return df[keep]


def _stats(x):
    x = np.asarray(x, dtype=float)
    r = lambda v: float(f"{v:.4g}")
    return {"mean": r(x.mean()), "median": r(np.median(x)), "p95": r(np.percentile(x, 95)),
            "max": r(x.max())}


def summarize(df, scan_info=None):
    """Compress one flow group into the statistical summary f_i shown to the LLM."""
    df = df.sort_values("ts")
    first, last = df.ts.iloc[0], df.ts.iloc[-1]
    span = (last - first).total_seconds()
    gaps = df.ts.diff().dt.total_seconds().dropna()
    ports = df.dst_port.unique()
    s = {
        "src_ip": df.src_ip.iloc[0],
        "dst_ip": df.dst_ip.iloc[0] if df.dst_ip.nunique() == 1 else f"{df.dst_ip.nunique()} distinct hosts",
        "dst_port": int(ports[0]) if len(ports) == 1 else f"{len(ports)} distinct ports",
        "protocol": "/".join(PROTOCOLS.get(int(p), str(p)) for p in df.proto.unique()),
        "service": SERVICES.get(int(ports[0]), "unknown") if len(ports) == 1 else "multiple",
        "num_flows": len(df),
        "distinct_src_ports": int(df.src_port.nunique()),
        "first_seen": first.strftime("%H:%M:%S"),
        "last_seen": last.strftime("%H:%M:%S"),
        "active_span_s": round(span, 1),
        "flows_per_minute": round(len(df) / max(span / 60, 1 / 60), 2),
        "inter_flow_gap_s": {**_stats(gaps), "cv": round(float(gaps.std() / gaps.mean()), 2)}
        if len(gaps) > 1 and gaps.mean() > 0 else None,
        "flow_duration_s": _stats(df.duration_us / 1e6),
        "fwd_packets_per_flow": _stats(df.fwd_pkts),
        "bwd_packets_per_flow": _stats(df.bwd_pkts),
        "fwd_bytes_per_flow": _stats(df.fwd_bytes),
        "bwd_bytes_per_flow": _stats(df.bwd_bytes),
        "total_fwd_bytes": int(df.fwd_bytes.sum()),
        "total_bwd_bytes": int(df.bwd_bytes.sum()),
        "flows_without_response_pct": round(100 * float((df.bwd_pkts == 0).mean()), 1),
        "flows_without_payload_pct": round(100 * float((df.fwd_bytes + df.bwd_bytes == 0).mean()), 1),
        "tcp_flags_pct_of_flows": {f: round(100 * float((df[f.lower()] > 0).mean()), 1) for f in FLAGS},
    }
    if scan_info:
        s["scan_context"] = scan_info
    # Representative per-flow "shapes" from a binomial sample of the group.
    n = binomial_sample_size(len(df))
    sample = df.sample(n=n, random_state=SEED)
    shapes = (sample.groupby(["fwd_pkts", "bwd_pkts", "fwd_bytes", "bwd_bytes"]).size()
              .sort_values(ascending=False).head(5))
    s["sampled_flow_shapes"] = {
        "sample_size": n,
        "most_common (fwd_pkts, bwd_pkts, fwd_bytes, bwd_bytes): share": {
            str(tuple(int(v) for v in k)): f"{100 * c / n:.0f}%" for k, c in shapes.items()},
    }
    return s


def build_groups(df):
    """Group by {label, src_ip, dst_ip, dst_port, proto}; scanning sources become one group."""
    groups = []
    for label, ldf in df.groupby("label", sort=True):
        category, technique, tactic = CICIDS2017_LABELS[label]
        meta = {"label": label, "category": category, "technique": technique, "tactic": tactic}
        n_dst = ldf.groupby("src_ip")[["dst_ip", "dst_port"]].apply(lambda x: len(x.drop_duplicates()))
        scanners = set(n_dst[n_dst > SCAN_DESTINATIONS].index)
        for src in sorted(scanners):
            sdf = ldf[ldf.src_ip == src]
            kept = isolation_forest_filter(sdf)
            top_ports = sdf.dst_port.value_counts().head(15)
            info = {"distinct_destinations_contacted": int(n_dst[src]),
                    "distinct_dst_ports": int(sdf.dst_port.nunique()),
                    "flows_before_filter": len(sdf),
                    "repetitive_flows_filtered_out": len(sdf) - len(kept),
                    "most_contacted_ports": {int(p): int(c) for p, c in top_ports.items()}}
            groups.append({**meta, "n_flows": len(kept), "n_raw_flows": len(sdf),
                           "summary": summarize(kept, info)})
        rest = ldf[~ldf.src_ip.isin(scanners)]
        for _, gdf in rest.groupby(["src_ip", "dst_ip", "dst_port", "proto"]):
            groups.append({**meta, "n_flows": len(gdf), "n_raw_flows": len(gdf),
                           "summary": summarize(gdf)})
    for i, g in enumerate(groups):
        g["id"] = f"g{i:03d}"
    return groups


def prepare(dataset, data_dir, out_path):
    if dataset != "CICIDS2017":
        raise SystemExit(f"Only CICIDS2017 is available in this reimplementation, got {dataset}")
    df = load_cicids2017(data_dir)
    groups = build_groups(df)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(groups, indent=1, default=str))
    raw_chars = len(df.to_csv(index=False))
    summary_chars = sum(len(json.dumps(g["summary"])) for g in groups)
    print(f"{len(df)} malicious flows -> {len(groups)} groups "
          f"({sum(g['n_flows'] for g in groups)} flows kept after scan filtering)")
    print(f"input volume: {raw_chars:,} chars of flow records -> {summary_chars:,} chars of summaries "
          f"({100 * (1 - summary_chars / raw_chars):.2f}% reduction)")
    return groups
