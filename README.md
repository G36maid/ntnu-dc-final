# ntnu-dc-final — Group 10 final project

**TCP RTT fairness under heterogeneous congestion control (Reno / CUBIC / BBR) in ns-3.48.**

Same bottleneck, different clocks, unfair shares — we put numbers on *when* it is
unfair and by how much, using Jain's fairness index as the primary metric.

## Layout

| path | purpose |
|---|---|
| `src/fairness.cc` | ns-3 scratch program: dumbbell topology, per-flow CC/delay, fifo/fqcodel bottleneck, bulk/onoff traffic, FlowMonitor + cwnd/rtt traces |
| `scripts/run-sweep.sh` | checkpoint experiment matrix runner (parallel, resumable) |
| `analysis/plot.py` | Jain index summary + figures from sweep results |
| `ns-3/` | submodule pinned to the ns-3.48 release (commit `d2add90b4`) |
| `results/` | generated output (git-ignored) |

## Quickstart

```sh
git clone --recurse-submodules git@github.com:G36maid/ntnu-dc-final.git
cd ntnu-dc-final/ns-3 && ./ns3 configure -d optimized && ./ns3 build   # ~10 min
cd .. && make sweep analysis
```

Results land in `results/sweep/<config>/s<seed>/` (flows.csv, meta.csv, cwnd/rtt
traces), figures in `results/figures/`, table in `results/summary.csv`.

## Using an existing ns-3 build

Any ns-3.48 checkout works — point `NS3_DIR` at it:

```sh
make build sweep NS3_DIR=/path/to/ns-3
```

The Makefile copies `src/fairness.cc` into `ns-3/scratch/` and builds through
the `ns3` wrapper; never edit inside `ns-3/` directly.

## Experiment knobs (`src/fairness.cc`)

| knob | values | meaning |
|---|---|---|
| `--algos` | `reno,cubic,bbr` list | per-flow congestion control (mixed lists allowed) |
| `--delaysMs` | e.g. `5,10,20` | per-flow access delay on both sides → RTT ≈ 22/42/82 ms |
| `--qdisc` | `fifo` \| `fqcodel` | bottleneck queue discipline (RQ3: fairness for free?) |
| `--traffic` | `bulk` \| `onoff` | greedy flows vs duty-cycled senders (staggered phases) |
| `--pacing` | bool | pacing on/off for **all** flows — ns-3 BBR turns pacing on for itself, so we pin it uniformly |
| `--bufferBdp` | float | fifo queue size in max-RTT BDP multiples (default 1.0) |

ns-3.48 ships **BBRv1** (ported from Linux 5.4): every claim is scoped to
BBRv1, per the checkpoint feedback. Jain's index is computed over per-flow
goodputs each run; the analysis aggregates mean ± std over seeds.

## Checkpoint matrix (v1)

3 homogeneous algorithms + 1 mixed set × {fifo, fqcodel} × {bulk, onoff},
3 seeds, 60 s each — 42 runs, one command: `make sweep`.

## Group 10

- 鍾詠傑 Chung Yung-Chieh (41173058h)
- 陳玟吟 Chen Wen-Yin (41147003S)
- 施博瀚 Stan Shih (41047034S)

AI declaration: simulation, analysis, and figures were drafted with Claude Code
assistance and reviewed by all members — declared per course policy.
