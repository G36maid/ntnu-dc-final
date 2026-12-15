"""Small, isolated contracts for the matrix, simulator and resumable sweep."""

import csv
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from statistics import fmean, stdev

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "analysis"))
from comparisons import paired_rows, paired_summary, write_evidence
from metrics import MIXED, Case, Run, cases, load_runs, read_run, tables, trace

BINARY = os.environ.get("FAIRNESS_BINARY")


class DesignTests(unittest.TestCase):
    def test_matrix_size_and_crossing(self):
        for name, size in (("checkpoint", 14), ("demo", 2), ("final", 720)):
            self.assertEqual(len({c.name for c in cases(name)}), size)
        final = cases("final")
        self.assertEqual({c.ratio for c in final}, {1, 2, 4, 8})
        self.assertEqual({c.bdp for c in final}, {0.25, 0.5, 1, 2, 4})
        for position in range(3):
            for algo in ("reno", "cubic", "bbr"):
                self.assertEqual(sum(c.algos.split("+")[position] == algo for c in final), 240)
        self.assertTrue(set(cases("demo")) <= set(final))

    def test_aggregate_per_run_fairness(self):
        case = Case("reno", "fifo")

        def run(seed, value):
            return Run(Path("."), seed, {"config": case.name}, {"jain": value}, {})

        first, second = run(1, 1 / 3), run(2, 1)
        rows, summary = tables({case: [first, second]})
        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(summary[0]["jain_mean"], fmean([1 / 3, 1]))
        self.assertAlmostEqual(summary[0]["jain_std"], stdev([1 / 3, 1]))
        self.assertIsNone(tables({case: [first]})[1][0]["jain_std"])

    def test_paired_differences(self):
        r = paired_summary([0.5, 0.7, 0.6], [0.6, 0.8, 0.7])
        self.assertAlmostEqual(r["delta_mean"], 0.1)
        self.assertAlmostEqual(r["delta_sd"], 0)
        self.assertGreater(r["fifo_sd"], 0)
        self.assertIsNone(paired_summary([0.5], [0.7])["delta_sd"])
        with self.assertRaises(ValueError):
            paired_summary([0.4, 0.6], [0.9])

    def test_mixed_orders_are_averaged_inside_runs(self):
        # Give each assignment a distinct effect. The two independent
        # differences below should be 0.025 and 0.050, one per RNG run.
        study = {}
        for case in cases("final"):
            order = MIXED.index(case.algo) if case.algo in MIXED else 0
            settings = {
                "algos": case.algos, "sim_time_s": 60,
                "queue_pkts": math.ceil(case.bdp * 1250 * case.rtts[-1] / 1448),
                **{f"rtt_f{i}_ms": v for i, v in enumerate(case.rtts)},
            }
            study[case] = []
            for seed in (1, 2):
                delta = seed * order / 100 if case.queue == "fqcodel" else 0
                metrics = {
                    "jain": 0.6 + delta, "min_share": 0.1, "edge_share_gap": 0.5,
                    "total_mbps": 9, "loss_pct": 0, "delay_ms": 50, "queue_mean_pkts": 1,
                    "queue_empty_fraction": 0, "queue_empty_after_10s": 0, "pending_ip_packets": 0,
                    **{f"share_f{i}": s for i, s in enumerate((0.1, 0.3, 0.6))},
                    **{f"delay_f{i}_ms": v / 2 + 10 for i, v in enumerate(case.rtts)},
                }
                counters = {f"start_f{i}_s": 1 + seed / 100 for i in range(3)}
                counters.update({f"rx_f{i}_packets": 1 for i in range(3)})
                study[case].append(Run(Path(case.name), seed, settings, metrics, counters))
        study[Case("reno", "fqcodel")][1].counters["rx_f2_packets"] = 0
        rows = paired_rows(study)
        self.assertFalse(any(r["metric"] == "delay_above_propagation_ms" for r in rows
                             if r["group"] == "reno" and r["traffic"] == "bulk" and
                             r["buffer_bdp"] == 1 and r["rtt_ratio"] == 4))
        selected = {r["metric"]: r for r in rows if r["group"] == "mixed" and
                    r["traffic"] == "bulk" and r["buffer_bdp"] == 1 and r["rtt_ratio"] == 4}
        jain = selected["jain"]
        self.assertEqual((jain["orders_per_seed"], jain["seeds"]), (6, 2))
        self.assertAlmostEqual(jain["delta_mean"], 0.0375)
        self.assertAlmostEqual(jain["delta_sd"], stdev([0.025, 0.05]))
        self.assertAlmostEqual(selected["share_bbr"]["fifo_mean"], 1 / 3)
        self.assertAlmostEqual(selected["delay_above_propagation_ms"]["fifo_mean"], 10)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "documents require"):
                write_evidence(Path(tmp), study, rows)
            self.assertFalse((Path(tmp) / "evidence.tex").exists())
        study[Case(MIXED[0], "fifo")][0].counters["start_f1_s"] += 0.02
        with self.assertRaisesRegex(ValueError, "unmatched"):
            paired_rows(study)


@unittest.skipUnless(BINARY, "run make test to include the ns-3 integration tests")
class IntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="fairness test ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def invoke(self, *args, success=True):
        result = subprocess.run(args, text=True, capture_output=True, cwd=self.root, timeout=120)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout

    def test_reject_invalid_scenarios(self):
        for option in ("--flows=0", "--flows=9", "--algos=reno,,bbr", "--algos=bogus",
                       "--pacing=false", "--traffic=unknown", "--delaysMs=-1",
                       "--bufferBdp=0", "--seed=0", "--simTime=2", "--startJitterMs=-1"):
            with self.subTest(option=option):
                self.invoke(BINARY, option, success=False)
        self.assertFalse((self.root / "meta.csv").exists())

    def test_onoff_and_fractional_delays(self):
        case = Case("bbr+cubic+reno", "fqcodel", "onoff", (22, 31, 44), 0.25)
        def simulate(seed):
            out = self.root / f"s{seed}"
            self.invoke(BINARY, "--traffic=onoff", "--qdisc=fqcodel", "--algos=bbr,cubic,reno",
                        "--delaysMs=5,7.25,10.5", "--bufferBdp=0.25", "--startJitterMs=100",
                        "--simTime=12", f"--seed={seed}", f"--outDir={out}", f"--tag={case.name}-s{seed}")
            return read_run(out, case, seed, 12)
        run = simulate(1)
        self.assertEqual(run.settings["queue_pkts"], 10)
        self.assertEqual(run.settings["window_s"], 10)
        t, q = trace(run.path / "queue.csv", "queue_pkts")
        self.assertEqual(run.metrics["queue_peak_pkts"], max(q[(1 <= t) & (t < 11)]))
        self.assertNotEqual(run.counters["start_f0_s"], simulate(2).counters["start_f0_s"])
        self.assertTrue(0 < run.metrics["total_mbps"] <= 10)
        for i in range(3):
            t, x = trace(run.path / f"inflight-f{i}.csv", "inflight_bytes")
            self.assertEqual(len(t), 1200)
            self.assertGreater(x.max(), 0)
        with (run.path / "flows.csv").open() as f:
            flows = list(csv.DictReader(f))
        for row in flows:
            expected = 100 * int(row["lostPackets"]) / int(row["txPackets"])
            self.assertAlmostEqual(float(row["lossPct"]), expected)
        self.assertTrue(any(not float(row["lossPct"]).is_integer() for row in flows))
        payload = [int(row["payloadBytes"]) for row in flows]
        self.assertAlmostEqual(run.metrics["jain"], sum(payload)**2 / (3 * sum(x*x for x in payload)))
        self.assertAlmostEqual(run.metrics["total_mbps"], sum(payload) * 8 / 1e7)
        self.assertTrue(all(int(r["payloadBytes"]) < int(r["rxBytes"]) for r in flows))
        # A reordered CSV must preserve flow identity. A changed metric must fail.
        def write_rows():
            with (run.path / "flows.csv").open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(flows[0]))
                writer.writeheader()
                writer.writerows(reversed(flows))
        write_rows()
        self.assertEqual(read_run(run.path, case, 1, 12).metrics, run.metrics)
        flows[0]["goodputMbps"] = "nan"
        write_rows()
        with self.assertRaises(ValueError):
            read_run(run.path, case, 1, 12)

    def test_resume_and_failure(self):
        sweep = self.root / "demo sweep"
        runner = str(ROOT / "scripts/run-sweep.sh")
        def execute(duration, program=BINARY, success=True):
            return self.invoke("bash", runner, program, str(sweep), "--matrix", "demo",
                               "--par", "1", "--sim-time", str(duration), success=success)
        self.assertEqual(execute(8).count("done  "), 2)
        _, study = load_runs(sweep, "demo", [1], 8)
        fifo, fq = (rs[0] for rs in study.values())
        for i in range(3):
            self.assertEqual(fifo.counters[f"start_f{i}_s"], fq.counters[f"start_f{i}_s"])
        self.assertEqual(execute(8).count("skip  "), 2)
        trace_file = fifo.path / "rtt-f1.csv"
        original = trace_file.read_bytes()
        trace_file.write_bytes(original[:100])
        with self.assertRaises(ValueError):
            load_runs(sweep, "demo", [1], 8)
        resumed = execute(8)
        self.assertEqual((resumed.count("skip  "), resumed.count("done  ")), (1, 1))
        self.assertEqual(trace_file.read_bytes(), original)
        self.assertEqual(execute(9).count("done  "), 2)
        with self.assertRaises(ValueError):
            load_runs(sweep, "demo", [1], 8)
        with self.assertRaises(ValueError):
            load_runs(sweep, "demo", [1, 2], 9)
        execute(9, "/bin/false", success=False)
        self.assertEqual(execute(9).count("skip  "), 2)
        self.assertTrue(math.isfinite(fifo.metrics["jain"]))
