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
from metrics import Case, Run, cases, load_runs, read_run, tables, trace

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
