"""Compare matched queues and rotate algorithm assignments within each RNG run."""

from itertools import product
from statistics import fmean, stdev

from metrics import BUFFERS, HOMOGENEOUS, MIXED, QUEUES, RTTS, TRAFFIC, Case, Run, Study, require, trace


def paired_summary(fifo: list[float], fq: list[float]) -> dict:
    """Each observation is one run number, after averaging relevant orderings."""
    differences = [y - x for x, y in zip(fifo, fq, strict=True)]
    row = {}
    for label, samples in (("fifo", fifo), ("fqcodel", fq), ("delta", differences)):
        row[f"{label}_mean"] = fmean(samples)
        row[f"{label}_sd"] = stdev(samples) if len(samples) > 1 else None
    return row


def values(run: Run) -> dict[str, float]:
    """Per-run measures. Weight paths equally when removing propagation delay."""
    m = run.metrics
    metrics = {k: m[k] for k in (
        "jain", "min_share", "edge_share_gap", "total_mbps", "loss_pct", "delay_ms",
        "queue_mean_pkts", "queue_empty_fraction", "pending_ip_packets",
    )}
    if m["queue_empty_after_10s"] is not None:
        metrics["queue_empty_after_10s"] = m["queue_empty_after_10s"]
    # With zero received packets the simulator's zero delay is a placeholder.
    # There is no equal-path residual for that observation.
    if all(run.counters[f"rx_f{i}_packets"] > 0 for i in range(3)):
        metrics["delay_above_propagation_ms"] = fmean(
            m[f"delay_f{i}_ms"] - run.settings[f"rtt_f{i}_ms"] / 2 for i in range(3)
        )
    algorithms = run.settings["algos"].split("+")
    for i, name in enumerate(algorithms):
        metrics[f"share_f{i}"] = m[f"share_f{i}"]
        if len(set(algorithms)) == 3:
            metrics[f"share_{name}"] = m[f"share_f{i}"]
    return metrics


def paired_rows(study: Study) -> list[dict]:
    rows = []
    for group, traffic, rtts, bdp in product((*HOMOGENEOUS, "mixed"), TRAFFIC, RTTS, BUFFERS):
        orders = MIXED if group == "mixed" else [group]
        samples = {queue: [] for queue in QUEUES}
        for order in orders:
            lhs, rhs = (study[Case(order, q, traffic, rtts, bdp)] for q in QUEUES)
            for a, b in zip(lhs, rhs, strict=True):
                require(a.seed == b.seed and all(
                    a.counters[f"start_f{i}_s"] == b.counters[f"start_f{i}_s"] for i in range(3)
                ), f"unmatched RNG run or start times in {a.path} and {b.path}")
            samples["fifo"].append([values(run) for run in lhs])
            samples["fqcodel"].append([values(run) for run in rhs])
        first = samples["fifo"][0]
        # Keep the same set of runs for every reported pair, including optional measures.
        common = set.intersection(*(set(item) for q in QUEUES for order in samples[q] for item in order))
        for metric in sorted(common):
            per_seed = [
                [fmean(order[i][metric] for order in samples[q]) for i in range(len(first))]
                for q in QUEUES
            ]
            rows.append({
                "group": group, "traffic": traffic, "rtt_ratio": rtts[-1] // rtts[0],
                "buffer_bdp": bdp, "queue_pkts": lhs[0].settings["queue_pkts"],
                "orders_per_seed": len(orders), "seeds": len(first), "metric": metric,
                **paired_summary(*per_seed),
            })
    return rows


def write_evidence(root, study: Study, rows: list[dict]) -> None:
    """Typeset the measured values used by the report and slides, without hand entry."""
    require(all([r.seed for r in runs] == [1, 2, 3, 4, 5] and runs[0].settings["sim_time_s"] == 60
                for runs in study.values()), "documents require 60 s runs with seeds 1 through 5")
    entries = {}

    def put(key, value, decimals):
        require(key not in entries, f"duplicate TeX value {key}")
        entries[key] = f"{value:.{decimals}f}"

    # Key order: group, traffic, RTT ratio, BDP, metric, queue (or paired delta).
    # Shares in the tables are fractions. Use percentage points in the narrative.
    for r in rows:
        if r["buffer_bdp"] != 1 and r["queue_pkts"] != 76 and r["rtt_ratio"] != 4:
            continue
        metric = r["metric"]
        prefix = f"{r['group']}-{r['traffic']}-{r['rtt_ratio']}-{r['buffer_bdp']}-{metric}"
        percent = "share" in metric or "fraction" in metric or metric == "queue_empty_after_10s"
        decimals = {"jain": 4, "total_mbps": 3}.get(metric, 1 if percent or "delay" in metric else 2)
        for col in ("fifo", "fqcodel", "delta"):
            for suffix in ("mean", "sd"):
                value = r[f"{col}_{suffix}"]
                put(f"{prefix}-{col}-{suffix}", value * 100 if percent else value, decimals)

    # A fixed assignment for the live demo and the five-run per-flow comparison.
    for q in QUEUES:
        for algo in (*HOMOGENEOUS, MIXED[0]):
            runs = study[Case(algo, q)]
            for i in range(3):
                put(f"gp-{algo}-{q}-{i}", fmean(r.metrics[f"gp_f{i}_mbps"] for r in runs), 2)
            put(f"j-{algo}-{q}", fmean(r.metrics["jain"] for r in runs), 4)
        demo = study[Case(MIXED[0], q)][0]
        for key in ("gp_f0_mbps", "gp_f1_mbps", "gp_f2_mbps", "total_mbps", "loss_pct",
                    "delay_ms", "jain", "pending_ip_packets"):
            places = {"jain": 3, "pending_ip_packets": 0, "delay_ms": 1}.get(key, 2)
            put(f"demo-{key}-{q}", demo.metrics[key], places)
        for i in range(3):
            for algo in HOMOGENEOUS:
                shares = [run.metrics[f"share_f{i}"] for order in MIXED if order.split("+")[i] == algo
                          for run in study[Case(order, q)]]
                put(f"position-{q}-{algo}-{i}", 100 * fmean(shares), 1)

    # A positive mean for a configuration need not hold in each individual run.
    changes, run_changes = [], []
    for case, runs in study.items():
        if case.queue == "fifo":
            other = study[Case(case.algo, "fqcodel", case.traffic, case.rtts, case.bdp)]
            deltas = [b.metrics["jain"] - a.metrics["jain"] for a, b in zip(runs, other, strict=True)]
            changes.append(fmean(deltas))
            run_changes.extend(deltas)
    require(len(changes) == 360 and len(run_changes) == 1800, "incomplete paired comparison")
    put("improved", sum(d > 0 for d in changes), 0)
    put("runs-improved", sum(d > 0 for d in run_changes), 0)
    put("runs-declined", sum(d < 0 for d in run_changes), 0)
    put("delta-low", min(changes), 5)
    put("delta-high", max(changes), 5)
    for b in (2, 4):
        peaks = [r.metrics["queue_peak_pkts"] for order in MIXED
                 for r in study[Case(order, "fqcodel", bdp=b)]]
        put(f"peak-mixed-fq-{b}", max(peaks), 0)

    # Use the same BBR transfer and time interval as the trace discussion.
    run = study[Case("bbr", "fifo")][0]
    for i in range(3):
        times, outstanding = trace(run.path / f"inflight-f{i}.csv", "inflight_bytes")
        in_window = (run.settings["warmup_s"] <= times) & (times < run.settings["sim_time_s"] - 1)
        put(f"trace-mean-kib-{i}", outstanding[in_window].mean() / 1024, 1)
        put(f"trace-max-kib-{i}", outstanding[in_window].max() / 1024, 1)
    _, cwnd = trace(run.path / "cwnd-f2.csv", "cwnd_bytes")
    put("trace-cwnd-max-bytes", cwnd.max(), 0)
    with (root / "evidence.tex").open("w", encoding="ascii") as f:
        for key, number in entries.items():
            f.write(r"\expandafter\def\csname measure-" + key + r"\endcsname{" + number + "}\n")
