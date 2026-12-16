"""Generate validated run tables and figures for the ns-3 RTT fairness study."""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import numpy as np

from comparisons import paired_rows, write_evidence
from metrics import (
    BUFFERS, CHECKPOINT_RTTS, HOMOGENEOUS, MIXED, QUEUES, RTTS, TRAFFIC,
    Case, Run, Study, load_runs, tables, trace, write_table,
)

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

INK = "#172f45"
MUTED = "#506478"
COLORS = ("#11658f", "#cd5e20", "#128373")
MARKERS = ("o", "s", "^")
LABELS = {
    "reno": "NewReno", "cubic": "CUBIC", "bbr": "BBRv1", MIXED[0]: "Mixed",
    "fifo": "FIFO", "fqcodel": "FQ-CoDel", "bulk": "Bulk", "onoff": "On/off",
}
plt.rcParams.update({
    "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
    "axes.edgecolor": "#a9b8c5", "axes.labelcolor": INK, "axes.titleweight": "bold",
    "axes.axisbelow": True, "axes.grid": True, "axes.grid.axis": "y",
    "grid.color": "#dce4e9", "grid.linewidth": 0.7, "ytick.major.size": 0,
    "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK, "font.size": 10,
    "legend.frameon": False, "pdf.fonttype": 42,
})


def heading(fig, title: str, details: str, runs: list[Run]) -> None:
    if len(runs) == 1:
        title += f"  ·  RNG run {runs[0].seed}"
    else:
        details += f"  ·  mean ± sample SD across {len(runs)} RNG runs"
    height = fig.get_figheight()
    fig.get_layout_engine().set(rect=(0, 0, 1, 1 - 0.32 / height))
    fig.suptitle(title, y=1 - 0.05 / height, fontsize=15, fontweight="bold")
    fig.supxlabel(details, fontsize=9, color=MUTED)


def legend(fig, labels, bars=False, markers=True) -> None:
    handles = [
        plt.Rectangle((0, 0), 1, 1, color=COLORS[i]) if bars
        else plt.Line2D([], [], color=COLORS[i], marker=MARKERS[i] if markers else None, lw=1.6)
        for i, _ in enumerate(labels)
    ]
    # Leave a separate row below the title so the legend cannot cover it.
    height = fig.get_figheight()
    fig.get_layout_engine().set(rect=(0, 0, 1, 1 - 0.6 / height))
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1 - 0.24 / height),
               ncols=len(labels))


def stats(values: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    """Columns correspond to distinct seeds. A singleton has no sample SD."""
    return values.mean(axis=1), values.std(axis=1, ddof=1) if values.shape[1] > 1 else None


def by_seed(study: Study, cases: list[Case], metric: str) -> np.ndarray:
    # For mixed sweeps, first average the relevant permutations *within*
    # each seed. The six permutations are treatments, not six new seeds.
    return np.mean([[run.metrics[metric] for run in study[c]] for c in cases], axis=0)


def series(ax, values: list[np.ndarray], style: int, scale=1) -> None:
    mean, sd = stats(np.asarray(values) * scale)
    ax.errorbar(range(len(mean)), mean, yerr=sd, color=COLORS[style], marker=MARKERS[style],
                lw=1.8, ms=5, elinewidth=1, capsize=3)


def reference(ax, y: float) -> None:
    ax.axhline(y, color=MUTED, lw=0.9, ls="--", zorder=1)


def fixed_slice(matrix: str, study: Study, goodput: bool):
    """One RTT profile and queue size, with an explicit mixed assignment."""
    rtts = CHECKPOINT_RTTS if matrix == "checkpoint" else RTTS[2]
    algos = [MIXED[0]] if matrix == "demo" else [*HOMOGENEOUS, MIXED[0]]
    flows = [f"{rtt} ms" for rtt in rtts]
    traffic = ["bulk"] if matrix == "demo" else TRAFFIC
    keys = range(3) if goodput else traffic
    fig, axes = plt.subplots(1, 2, figsize=(7.4 if matrix == "demo" else 10.2, 4.5),
                             sharey=True, layout="constrained")
    ymax = 0
    for ax, queue in zip(axes, QUEUES):
        ax.set_title(LABELS[queue], fontsize=11)
        for x, algo in enumerate(algos):
            groups = keys
            if not goodput and matrix == "checkpoint" and algo == MIXED[0]:
                groups = ["bulk"]
            width = 0.78 / len(keys)
            for i, key in enumerate(groups):
                case = Case(algo, queue, "bulk" if goodput else key, rtts)
                metric = f"gp_f{key}_mbps" if goodput else "jain"
                mean, sd = stats(by_seed(study, [case], metric)[None, :])
                pos = x + (i - (len(groups) - 1) / 2) * width
                ax.bar(pos, mean, width=0.9 * width, color=COLORS[i], yerr=sd,
                       error_kw={"capsize": 3, "elinewidth": 1.1, "ecolor": INK})
                top = mean[0] + (sd[0] if sd is not None else 0)
                ymax = max(ymax, top)
                label = f"{mean[0]:.2f}" if goodput else f"{mean[0]:.3f}"
                ax.annotate(label, (pos, top), xytext=(0, 4),
                            textcoords="offset points", ha="center", fontsize=8)
        ax.set_xticks(range(len(algos)), [LABELS[a] for a in algos])
        ax.set_xlim(-0.5, len(algos) - 0.5)
    axes[0].set_ylim(0, 1.17 * ymax)
    axes[0].set_ylabel("Payload goodput (Mb/s)" if goodput else "Jain fairness index")
    title = "Bulk goodput by propagation RTT" if goodput else "Fairness by sender traffic"
    if matrix == "demo":
        title = "Mixed bulk goodput" if goodput else "Mixed bulk fairness"
    details = "/".join(map(str, rtts)) + " ms  ·  1 BDP  ·  Mixed order is NewReno, CUBIC, BBRv1"
    if matrix == "checkpoint" and not goodput:
        details += " (bulk only)"
    heading(fig, title, details, next(iter(study.values())))
    if goodput or len(traffic) > 1:
        legend(fig, flows if goodput else [LABELS[t] for t in traffic], bars=True)
    return fig


def rtt_sweep(study: Study):
    fig, axes = plt.subplots(2, 3, figsize=(9.5, 5.7), sharey="row", sharex=True, layout="constrained")
    for column, algo in enumerate(HOMOGENEOUS):
        upper, lower = axes[:, column]
        upper.set_title(LABELS[algo], fontsize=11)
        reference(upper, 1)
        reference(lower, 0)
        for i, queue in enumerate(QUEUES):
            cases = [Case(algo, queue, rtts=rtts) for rtts in RTTS]
            series(upper, [by_seed(study, [c], "jain") for c in cases], i)
            series(lower, [by_seed(study, [c], "edge_share_gap") for c in cases], i, 100)
        lower.set_xticks(range(4), ["1×", "2×", "4×", "8×"])
        lower.set_xlabel("Max / min base RTT")
        lower.margins(x=0.10)
    axes[0, 0].set_ylabel("Jain fairness index")
    axes[1, 0].set_ylabel("F2 − F0 share (pp)")
    heading(fig, "Fairness and the direction of RTT bias",
            "Bulk  ·  1 BDP  ·  F2 has the longest and F0 the shortest base RTT, tied at 1×",
            next(iter(study.values())))
    legend(fig, [LABELS[q] for q in QUEUES])
    return fig


def mixed_permutations(study: Study):
    fig, axes = plt.subplots(1, 2, figsize=(9.2, 4.8), sharey=True, layout="constrained")
    for ax, queue in zip(axes, QUEUES):
        ax.set_title(LABELS[queue], fontsize=11)
        reference(ax, 100 / 3)
        for i, algo in enumerate(HOMOGENEOUS):
            shares = []
            for flow in range(3):
                cases = [Case(p, queue) for p in MIXED if p.split("+")[flow] == algo]
                shares.append(by_seed(study, cases, f"share_f{flow}"))
            series(ax, shares, i, 100)
        ax.set_xticks(range(3), RTTS[2])
        ax.set_xlabel("Assigned base RTT (ms)")
        ax.margins(x=0.1)
    axes[0].set_ylabel("Share of payload goodput (%)")
    heading(fig, "Mixed flows at each RTT assignment",
            "Bulk  ·  1 BDP  ·  two orders per point per run  ·  dashed line at ⅓",
            next(iter(study.values())))
    legend(fig, [LABELS[a] for a in HOMOGENEOUS])
    return fig


def buffer_sweep(study: Study):
    fig, axes = plt.subplots(2, 2, figsize=(9.3, 6.3), sharex=True, layout="constrained")
    for ax, (metric, label) in zip(axes.flat, [
        ("jain", "Jain fairness index"), ("total_mbps", "Payload goodput (Mb/s)"),
        ("delay_ms", "One-way IP delay (ms)"), ("loss_pct", "IP loss (%)"),
    ]):
        for i, queue in enumerate(QUEUES):
            points = [by_seed(study, [Case(p, queue, bdp=b) for p in MIXED], metric) for b in BUFFERS]
            series(ax, points, i)
        ax.set_ylabel(label)
        ax.margins(x=0.07, y=0.12)
    for ax in axes[-1]:
        ax.set_xticks(range(len(BUFFERS)), BUFFERS)
        ax.set_xlabel("Root queue cap (max-RTT BDP)")
    heading(fig, "Mixed bulk performance across buffer sizes",
            "22/44/88 ms  ·  six NewReno, CUBIC and BBRv1 orders per run",
            next(iter(study.values())))
    legend(fig, [LABELS[q] for q in QUEUES])
    return fig


def bbr_traces(case: Case, run: Run):
    fig, axes = plt.subplots(4, 1, figsize=(9.2, 7.2), sharex=True, layout="constrained")
    details = "Bulk  ·  1 BDP  ·  gray outside goodput window  ·  dashed queue cap"
    duration = run.settings["sim_time_s"]
    max_cwnd = False
    for ax, (prefix, col, label, scale) in zip(axes, [
        ("cwnd", "cwnd_bytes", "cwnd (KiB)", 1024),
        ("inflight", "inflight_bytes", "In flight (KiB)", 1024),
        ("rtt", "rtt_ms", "SRTT (ms)", 1),
    ]):
        for i in range(3):
            t, value = trace(run.path / f"{prefix}-f{i}.csv", col)
            # The ns-3 BBR trace can reach UINT32_MAX. Mark those intervals
            # explicitly off scale so actual window changes remain legible.
            if prefix == "cwnd" and (at_limit := value == 2**32 - 1).any():
                max_cwnd = True
                tx = ax.get_xaxis_transform()
                ax.plot(t[at_limit], np.full(at_limit.sum(), 0.97), "^", transform=tx,
                        color=COLORS[i], ms=5)
                ax.hlines(0.97, t[at_limit], np.r_[t[1:], duration][at_limit], transform=tx,
                          color=COLORS[i])
                value[at_limit] = np.nan
            ax.step(t, value / scale, where="post", color=COLORS[i], lw=0.8)
        ax.set_ylabel(label)
    t, value = trace(run.path / "queue.csv", "queue_pkts")
    axes[-1].step(t, value, where="post", lw=0.75, color=INK)
    reference(axes[-1], run.settings["queue_pkts"])
    axes[-1].set_ylabel("Queue (pkts)")
    axes[-1].set_xlabel("Simulation time (s)")
    for ax in axes:
        ax.set_xlim(0, duration)
        ax.set_ylim(bottom=0)
        ax.axvspan(0, run.settings["warmup_s"], color=MUTED, alpha=0.1)
        ax.axvspan(duration - 1, duration, color=MUTED, alpha=0.1)
    if max_cwnd:
        details += "  ·  ▲ marks cwnd at 4,294,967,295 B"
    heading(fig, "Three BBRv1 flows on FIFO", details, [run])
    legend(fig, [f"{r} ms base RTT" for r in case.rtts], markers=False)
    return fig


def figures(matrix: str, study: Study):
    yield "jain_summary", fixed_slice(matrix, study, goodput=False)
    yield "goodput_flows", fixed_slice(matrix, study, goodput=True)
    if matrix != "demo":
        case = Case("bbr", "fifo", rtts=CHECKPOINT_RTTS if matrix == "checkpoint" else RTTS[2])
        yield "cwnd_bbr_fifo", bbr_traces(case, study[case][0])
    if matrix == "final":
        yield "rtt_sweep", rtt_sweep(study)
        yield "mixed_permutations", mixed_permutations(study)
        yield "buffer_sweep", buffer_sweep(study)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("results"))
    parser.add_argument("--matrix", choices=("checkpoint", "final", "demo"))
    parser.add_argument("--seeds", nargs="+", type=int, help="select and require these seeds in every cell")
    parser.add_argument("--sim-time", type=float, help="require this common duration in seconds")
    parser.add_argument("--evidence", action="store_true", help="prepare the full study for typesetting")
    args = parser.parse_args()
    root = args.results
    if args.evidence and args.matrix != "final":
        parser.error("--evidence requires --matrix final")
    try:
        matrix, study = load_runs(root / "sweep", args.matrix, args.seeds, args.sim_time)
        rows, summary = tables(study)
        comparisons = paired_rows(study) if matrix == "final" else []
        folder = root / "figures"
        folder.mkdir(exist_ok=True)
        for name, fig in figures(matrix, study):
            for ext in ("png", "pdf"):
                fig.savefig(folder / f"{name}.{ext}", dpi=220)
            plt.close(fig)
        write_table(root / "runs.csv", rows)
        write_table(root / "summary.csv", summary)
        if comparisons:
            write_table(root / "paired.csv", comparisons)
        if args.evidence:
            write_evidence(root, study, comparisons)
    except (ValueError, OSError) as exc:
        raise SystemExit(f"analysis failed — {exc}") from exc
    print(f"{matrix} — {len(rows)} runs, {len(summary)} configurations in {root}")
    if matrix != "final":
        for r in summary:
            gp = " / ".join(f"{r[f'gp_f{i}_mbps_mean']:.2f}" for i in range(3))
            print(f"{r['config']:<34} Jain {r['jain_mean']:.3f}   [{gp}] Mb/s")


if __name__ == "__main__":
    main()
