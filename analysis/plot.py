#!/usr/bin/env python
"""Analysis for the RTT-fairness sweep.

Reads results/sweep/<config>/s<seed>/{meta,flows}.csv, computes per-config
Jain index statistics and produces figures under results/figures/.
"""

from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ALGO_COLORS = {"reno": "#60a5fa", "cubic": "#f472b6", "bbr": "#fbbf24"}
TRAFFIC_COLORS = {"bulk": "#60a5fa", "onoff": "#fbbf24"}


def load_runs(sweep: Path) -> list[dict]:
    runs = []
    for meta_file in sorted(sweep.glob("*/s*/meta.csv")):
        with meta_file.open() as f:
            meta = next(csv.DictReader(f))
        flows_file = meta_file.parent / "flows.csv"
        flows = []
        with flows_file.open() as f:
            for row in csv.DictReader(f):
                row["goodputMbps"] = float(row["goodputMbps"])
                row["accessMs"] = float(row["accessMs"])
                row["rttApproxMs"] = float(row["rttApproxMs"])
                flows.append(row)
        runs.append({"dir": meta_file.parent, "meta": meta, "flows": flows})
    return runs


def config_key(meta: dict) -> str:
    return f"{meta['algos']}-{meta['qdisc']}-{meta['traffic']}"


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def std(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results")
    args = ap.parse_args()
    root = Path(args.results)
    sweep = root / "sweep"
    figdir = root / "figures"
    figdir.mkdir(parents=True, exist_ok=True)

    runs = load_runs(sweep)
    if not runs:
        raise SystemExit(f"no runs found under {sweep}")

    by_config: dict[str, list[dict]] = defaultdict(list)
    for run in runs:
        by_config[config_key(run["meta"])].append(run)

    # ---- summary table -------------------------------------------------
    summary_rows = []
    for cfg, rs in sorted(by_config.items()):
        jains = [float(r["meta"]["jain"]) for r in rs]
        per_flow = [
            mean([next(f["goodputMbps"] for f in r["flows"] if int(f["flow"]) == i) for r in rs])
            for i in range(3)
        ]
        total = sum(per_flow)
        summary_rows.append(
            {
                "config": cfg,
                "algos": rs[0]["meta"]["algos"],
                "qdisc": rs[0]["meta"]["qdisc"],
                "traffic": rs[0]["meta"]["traffic"],
                "seeds": len(rs),
                "jain_mean": round(mean(jains), 4),
                "jain_std": round(std(jains), 4),
                "gp_f0_22ms": round(per_flow[0], 2),
                "gp_f1_42ms": round(per_flow[1], 2),
                "gp_f2_82ms": round(per_flow[2], 2),
                "total_mbps": round(total, 2),
            }
        )

    summary_path = root / "summary.csv"
    with summary_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        w.writeheader()
        w.writerows(summary_rows)
    for row in summary_rows:
        print(
            f"{row['config']:<28} jain {row['jain_mean']:.3f}±{row['jain_std']:.3f}  "
            f"[{row['gp_f0_22ms']:.2f} / {row['gp_f1_42ms']:.2f} / {row['gp_f2_82ms']:.2f}] Mbps"
        )

    # ---- fig 1: Jain index per config -----------------------------------
    fig, ax = plt.subplots(figsize=(11, 5))
    xs = range(len(summary_rows))
    colors = [TRAFFIC_COLORS[r["traffic"]] for r in summary_rows]
    ax.bar(
        xs,
        [r["jain_mean"] for r in summary_rows],
        yerr=[r["jain_std"] for r in summary_rows],
        color=colors,
        capsize=3,
    )
    ax.set_xticks(list(xs))
    ax.set_xticklabels([r["config"].replace("-", "\n", 1).replace("-", "-\n") for r in summary_rows],
                       rotation=45, ha="right", fontsize=8)
    ax.set_ylabel("Jain fairness index")
    ax.set_ylim(0, 1.05)
    ax.axhline(1.0, color="#94a3b8", lw=0.8, ls="--")
    ax.set_title("RTT fairness by configuration (3 flows, RTT ≈ 22/42/82 ms, mean ± std over seeds)")
    ax.legend(
        handles=[plt.Rectangle((0, 0), 1, 1, color=c, label=t) for t, c in TRAFFIC_COLORS.items()],
        title="traffic model",
        loc="lower left",
        fontsize=8,
    )
    fig.tight_layout()
    fig.savefig(figdir / "jain_summary.png", dpi=160)

    # ---- fig 2: per-flow goodput for key configs ------------------------
    key_cfgs = [c for c in [
        "reno+reno+reno-fifo-bulk", "cubic+cubic+cubic-fifo-bulk", "bbr+bbr+bbr-fifo-bulk",
        "bbr+bbr+bbr-fqcodel-bulk", "reno+cubic+bbr-fifo-bulk", "reno+cubic+bbr-fqcodel-bulk",
    ] if c in by_config]
    fig, ax = plt.subplots(figsize=(10, 5))
    width = 0.8 / 3
    fair = 10.0 / 3
    for ci, cfg in enumerate(key_cfgs):
        rs = by_config[cfg]
        for i in range(3):
            vals = [next(f["goodputMbps"] for f in r["flows"] if int(f["flow"]) == i) for r in rs]
            ax.bar(ci + (i - 1) * width, mean(vals), width * 0.92,
                   color=ALGO_COLORS.get(rs[0]["flows"][i]["algo"], "#94a3b8"),
                   edgecolor="#0f172a", lw=0.5)
    ax.axhline(fair, color="#94a3b8", ls="--", lw=1, label="fair share (3.33 Mbps)")
    ax.set_xticks(range(len(key_cfgs)))
    ax.set_xticklabels([c.replace("+reno+reno+reno", "").replace("reno+reno+reno", "reno×3").replace("cubic+cubic+cubic", "cubic×3").replace("bbr+bbr+bbr", "bbr×3").replace("reno+cubic+bbr", "mixed").replace("-", "\n") for c in key_cfgs], fontsize=9)
    ax.set_ylabel("goodput (Mbps)")
    ax.set_title("Per-flow goodput on the 10 Mbps bottleneck (RTT 22/42/82 ms, mean over seeds)")
    ax.legend(handles=[
        plt.Rectangle((0, 0), 1, 1, color=c, label=a) for a, c in ALGO_COLORS.items()
    ] + [plt.Line2D([0], [0], color="#94a3b8", ls="--", label="fair share (3.33 Mbps)")],
        fontsize=8, loc="upper right")
    fig.tight_layout()
    fig.savefig(figdir / "goodput_flows.png", dpi=160)

    # ---- fig 3: cwnd traces for bbr fifo bulk ---------------------------
    trace_cfg = "bbr+bbr+bbr-fifo-bulk"
    if trace_cfg in by_config:
        seed_dir = sorted(by_config[trace_cfg][0]["dir"].parent.glob("s*"))[0]
        fig, ax = plt.subplots(figsize=(10, 4))
        for i in range(3):
            f = seed_dir / f"cwnd-f{i}.csv"
            ts, cs = [], []
            with f.open() as fh:
                for row in csv.DictReader(fh):
                    ts.append(float(row["t"]))
                    cs.append(float(row["cwnd_bytes"]) / 1448.0)
            ax.plot(ts, cs, lw=0.8, label=f"flow {i} ({by_config[trace_cfg][0]['flows'][i]['algo']}, RTT≈{by_config[trace_cfg][0]['flows'][i]['rttApproxMs']:.0f} ms)")
        ax.set_xlabel("time (s)")
        ax.set_ylabel("cwnd (segments)")
        ax.set_title(f"{trace_cfg}: congestion window (seed dir {seed_dir.name})")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(figdir / "cwnd_bbr_fifo.png", dpi=160)

    print(f"\nwrote {summary_path} and {len(list(figdir.glob('*.png')))} figures to {figdir}")


if __name__ == "__main__":
    main()
