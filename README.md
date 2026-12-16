# TCP RTT fairness on a shared bottleneck

Group 10's ns-3.48 experiments compare TCP NewReno, CUBIC and BBRv1.
Three senders share a 10 Mb/s link. We vary the propagation RTTs, rotate
which controller gets which path, and compare FIFO with FQ-CoDel at
identical packet limits. The primary metric is Jain's index of application
payload goodput. Per-flow rates, IP delay and loss put that index in context.

## Findings from the 3,600-run study

At **22/44/88 ms, one BDP (76 packets), continuous traffic**, the table
averages the six mixed assignments within each RNG run, then gives all
five runs equal weight. The change column uses the unrounded paired
differences. SD is the sample standard deviation of those differences.

| Measure | FIFO | FQ-CoDel | Change ± SD |
|---|---:|---:|---:|
| Jain index | 0.7228 | 0.9835 | +0.2607 ± 0.0078 |
| Minimum flow share | 12.6% | 28.1% | +15.6 ± 0.7 pp |
| Total payload goodput | 9.540 Mb/s | 9.295 Mb/s | −0.245 ± 0.023 Mb/s |
| Mean one-way IP delay | 96.5 ms | 38.6 ms | −57.9 ± 0.8 ms |
| Observed IP loss | 0.94% | 3.42% | +2.48 ± 0.12 pp |

- At one BDP on FIFO, the 22 ms flow beats the longest path for
  homogeneous NewReno and CUBIC bulk transfers at every unequal RTT ratio.
  The longest BBRv1 flow wins the same comparison.
- In mixed bulk traffic, putting BBRv1 on the 88 ms path gives it an
  83.3% mean FIFO share, versus 43.8% at 22 ms. Each point averages both
  orders of the other controllers. A fixed path order can overstate the
  typical imbalance.
- From 1× to 8× RTT, mixed FIFO fairness rises from 0.466 to 0.738
  if the queue grows with the largest BDP. With 76 packets throughout,
  fairness falls from 0.927 to 0.660.
- FQ-CoDel raises mean fairness in all 360 configuration pairs in this
  grid. It lowers fairness in 52 of the 1,800 individual matched runs.
  The comparison changes scheduling and drop policy together. These
  measurements concern three simulated flows and the ns-3 BBRv1 model.

## Reproduce the two-run demo

Use Linux or WSL with Bash, GNU Make, coreutils, a C++23 compiler, CMake 3.25+,
[uv](https://docs.astral.sh/uv/) and Python 3.11 or later managed by uv.
[Tectonic](https://tectonic-typesetting.github.io/) is needed only for the
report and slides. The first build needs network access to fetch dependencies.

```sh
git clone --recurse-submodules git@github.com:G36maid/ntnu-dc-final.git
cd ntnu-dc-final
git submodule update --init --recursive
uv sync --frozen
(cd ns-3 && uv run --no-project python ./ns3 configure -d optimized \
    --enable-modules=applications,flow-monitor,internet,point-to-point,traffic-control)
make test smoke
make demo
```

Run Make targets from the repository root. If an optimized ns-3.48 tree
is already configured, export `NS3_DIR=/absolute/path/to/ns-3.48` instead
of configuring the submodule. The build copies `src/fairness.cc` to
`$NS3_DIR/scratch/fairness.cc` if it differs and builds that target through
the ns-3 wrapper. Keep changes to the scenario in `src/`. The pinned
submodule commit is `d2add90b452d600cfb4859baed8e9ea633519447`.

`make demo` pairs NewReno at 22 ms, CUBIC at 44 ms and BBRv1 at 88 ms
under the two queues. It prints the three payload rates and Jain index
for RNG run 1. Open `results/demo/figures/goodput_flows.pdf` and
`results/demo/summary.csv`. This pair is a demonstration. The balanced
mixed comparison averages all six assignments.

## Run the experiments

| Target | Effect | Default directory |
|---|---|---|
| `make test` | Build and test the scenario, analysis and resume behavior in temporary directories | temporary |
| `make smoke` | One 20-second scenario to check setup | `results/smoke/` |
| `make demo` | Two matched simulations plus plots | `results/demo/` |
| `make all` | Checkpoint design, 14 configurations × 3 RNG runs, then analysis | `results/` |
| `make final` | Full design, 720 configurations × 5 RNG runs, then analysis | `results/final/` |
| `make documents` | Validate the full design, refresh tables and plots, then typeset the report and deck | `results/final/documents/` |

```sh
make all
make final documents
```

To split the work, run `make final-sweep` and then `make documents`.
`make analysis` and `make final-analysis` process existing checkpoint and
final sweeps respectively without building ns-3. `make sweep` and
`make demo-sweep` run only their respective simulations. `JOBS` controls
the build and `PAR` controls concurrent simulations. Both default to 4.
Use a different `RESULTS` directory for each design and for short trials.
Avoid concurrent writers to a results directory.

```sh
make all SEEDS="1 2" SIM_TIME=12 PAR=2 RESULTS=results/trial
make analysis RESULTS=results/trial
```

`SEEDS` selects checkpoint run numbers. `FINAL_SEEDS` selects final run
numbers. Standalone analysis infers a common run set and duration unless
you supply them. The documents require the full matrix with runs 1–5 and
a duration of 60 seconds. The output names are `Team10.pdf` and
`Report_10_41047034S.pdf`. The report is the individual draft for Stan Shih.
See [presentation notes](docs/presentation.md) for the live demo.

## Experimental design

| Factor | Final study |
|---|---|
| Controller assignment | Three homogeneous groups and all six permutations of NewReno, CUBIC and BBRv1 |
| Base RTTs in ms | 22/22/22, 22/31/44, 22/44/88, 22/62/176 |
| Buffer multiplier | 0.25, 0.5, 1, 2, 4 times the largest propagation BDP |
| Forward bottleneck | FIFO or FQ-CoDel, 10 Mb/s, 1 ms one way |
| Application | Bulk or staggered 10 Mb/s on/off, two seconds per phase |
| Repetition | Seed fixed to 1, RngRun 1–5, per-sender start jitter uniform on 0–100 ms |

The access links run at 100 Mb/s. Each path has equal access link
delay `d` at its two ends. Its base RTT is `4d + 2` ms, excluding
serialization and queueing. For max RTT in seconds, the root packet
cap is `ceil(multiplier × 10^7 × max_RTT / (8 × 1448))`. The lower
device queue holds one waiting packet. A one-BDP cap grows from 19 to
152 packets across the RTT profiles. Multipliers 4, 2, 1 and 0.5 instead
keep the cap at 76 packets. TCP pacing is enabled for all flows.

The checkpoint keeps its original 22/42/82 ms paths, one BDP, zero
start jitter, and just one mixed order with bulk traffic. Its 42 runs
use the corrected simulator too. Old IP-byte estimates and defaults for
segment size and queue limits are not directly comparable to these runs.
Without jitter, repeated deterministic configurations can coincide.

## Reading the output

Each run lives under `<root>/sweep/<configuration>/s<run>/`.

- `flows.csv` contains the algorithm, path, actual start time, sink
  payload bytes, payload after drain, and forward IP counters for each flow.
  `meta.csv` records the settings and Jain index.
- `queue.csv` and `inflight-f*.csv` sample queue occupancy and bytes in
  flight every 10 ms. `cwnd-f*.csv` and `rtt-f*.csv` record socket events.
  The trace plot marks any 32-bit maximum congestion window off scale.
  `queue_peak_pkts` is the largest sample during the payload window.
  Events between samples can exceed this value.
- `.complete` records the executable SHA-256, arguments and checksums
  of all 12 CSVs. Rerunning the same sweep verifies these before skipping
  an intact run. Changed arguments, a changed binary or damaged CSVs
  cause the affected runs to be regenerated. A failed run retains its
  log in a hidden staging directory and causes the sweep to fail.
- `runs.csv` holds one row per run. `summary.csv` holds per-configuration
  means and sample standard deviations. A single run has no sample SD.
  `figures/` contains PDF and PNG versions of each chart.
- The final study also produces `paired.csv`. For each run number,
  average mixed orders first, then compute FQ-CoDel minus FIFO. The
  reported SD is over five paired differences. Shares are fractions
  in the CSVs and percentages in the documents. `loss_pct` is already
  a percentage.

The sink counts application bytes delivered in **[1, 59) seconds**.
Goodput is `8 × payloadBytes / 58 / 10^6` Mb/s. Jain's index is
`(sum g)^2 / (3 × sum(g^2))` for each run, including zero-rate flows.
FlowMonitor counts forward IP packets through second 60, including the
drain interval, headers and retransmissions. Loss is observed lost packets
divided by transmitted packets. Packets still pending at stop are reported
separately. IP delay is weighted by received packets. The residual delay
averages each flow's mean delay minus half its base RTT, equally across
flows. It includes serialization. A paired residual requires at least
one received IP packet on every path in every contributing run.

## Group 10

- 鍾詠傑 Chung Yung-Chieh (41173058H)
- 陳玟吟 Chen Wen-Yin (41147003S)
- 施博瀚 Stan Shih (41047034S)

The checkpoint used Claude Code. OpenAI Codex assisted with the final
simulation changes, experiment execution, analysis, tests, figures and
document drafts. Review the measurements and presentation as a group
before submitting. Generated outputs stay in the ignored `results/` tree.
