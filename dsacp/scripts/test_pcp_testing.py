#!/usr/bin/env python3
"""Host-only regression for test scripts; mock CLI/server, no inference or NPU."""

import csv
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.write_exe(
            "python",
            f"""#!{sys.executable}
import os, sys
if sys.argv[1:3] == ['-m', 'vllm.entrypoints.openai.api_server']:
    sys.exit(0)
os.execv({sys.executable!r}, [{sys.executable!r}] + sys.argv[1:])
""",
        )
        self.write_exe("curl", "#!/bin/sh\nexit 0\n")
        self.write_exe(
            "vllm",
            f"""#!{sys.executable}
import json, os, pathlib, sys
args=sys.argv[1:]
if '--help' in args:
    flags='--backend --base-url --endpoint --model --tokenizer --served-model-name --dataset-name --random-input-len --random-output-len --random-range-ratio --num-prompts --max-concurrency --request-rate --ignore-eos --seed --percentile-metrics --metric-percentiles --save-result --save-detailed --result-dir --result-filename'
    print(flags.replace(os.environ.get('MISSING_FLAG','NO_MISSING_FLAG'),''))
    sys.exit(0)
def arg(name): return args[args.index(name)+1]
n=int(arg('--num-prompts')); i=int(arg('--random-input-len')); o=int(arg('--random-output-len'))
p=pathlib.Path(arg('--result-dir'))/arg('--result-filename')
mode=os.environ.get('MOCK_FAILURE','')
if mode=='exit': sys.exit(9)
r=dict(completed=n,failed=0,total_input_tokens=n*i,total_output_tokens=n*o,input_lens=[i]*n,output_lens=[o]*n,errors=['']*n,mean_ttft_ms=123,median_ttft_ms=120,mean_tpot_ms=10)
if mode=='length': r['output_lens'][0]=o-1
if mode=='input': r['input_lens'][0]=i+1
if mode=='count': r['failed']=1; r['completed']=n-1
if mode=='schema': del r['input_lens']
p.write_text(json.dumps(r))
p.with_suffix('.pytorch.json').write_text('[{{"unrelated":true}}]')
""",
        )
        self.env = {
            k: v
            for k, v in os.environ.items()
            if k
            not in (
                "MODEL",
                "PORT",
                "MODE",
                "LENGTHS",
                "NUM_PROMPTS",
                "LONG_NUM_PROMPTS",
                "ROUNDS",
                "WARMUPS",
                "CONCURRENCY",
                "MAX_NUM_SEQS",
                "OUTPUT_LEN",
                "PROFILE_DIR",
                "ASCEND_LAUNCH_BLOCKING",
                "TP",
                "PCP",
            )
        }
        self.env.update(
            PATH=f"{self.bin}:{os.environ['PATH']}",
            PYTHON=str(self.bin / "python"),
            VLLM_BIN=str(self.bin / "vllm"),
            SERVER_RECORD=str(self.root / "server.json"),
            RESULT_DIR=str(self.root / "results"),
        )
        self.start()

    def write_exe(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def run_script(self, script, mode, **overrides):
        return subprocess.run(
            ["bash", str(SCRIPTS / script), mode],
            cwd=self.root,
            env={**self.env, **overrides},
            capture_output=True,
            text=True,
            timeout=30,
        )

    def start(self, mode="xlite", **overrides):
        result = self.run_script("start_single_xlite.sh", mode, **overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads((self.root / "server.json").read_text())

    def bench(self, mode="smoke", **overrides):
        return self.run_script("bench_single.sh", mode, **overrides)

    def rows(self):
        with (self.root / "results/summary.csv").open() as file:
            return list(csv.DictReader(file))

    def test_actual_server_modes(self):
        for mode in ("xlite", "native-eager", "native-production"):
            record = self.start(mode)
            cmd = record["command"]
            self.assertEqual(cmd[cmd.index("--tensor-parallel-size") + 1], "8")
            self.assertEqual(cmd[cmd.index("--prefill-context-parallel-size") + 1], "2")
            self.assertEqual(cmd[cmd.index("--decode-context-parallel-size") + 1], "1")
            self.assertEqual("--enforce-eager" in cmd, mode != "native-production")
            config = json.loads(cmd[cmd.index("--additional-config") + 1])
            self.assertNotIn("enable_dsa_cp", config)
            self.assertEqual(config["xlite_graph_config"]["enabled"], mode == "xlite")
            self.assertEqual(record["requested"]["HCCL_BUFFSIZE"], "256")
        self.assertNotEqual(
            self.run_script("start_single_xlite.sh", "on").returncode, 0
        )

    def test_smoke_and_no_overwrite(self):
        result = self.bench()
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["requested"], "3")
        self.assertEqual(rows[0]["status"], "PASS")
        self.assertEqual(rows[0]["mean_tpot_ms"], "N/A")
        self.assertEqual(rows[0]["output_throughput"], "N/A")
        self.assertNotEqual(self.bench().returncode, 0)

    def test_perf_split_warmup_and_long_counts(self):
        result = self.bench(
            "perf-prefill", LENGTHS="1024 16384", ROUNDS="3", WARMUPS="2"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows()
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(r["phase"] == "measured" for r in rows))
        self.assertEqual(
            [r["requested"] for r in rows if r["input_tokens"] == "16384"], ["12"] * 3
        )
        self.assertEqual(
            [r["requested"] for r in rows if r["input_tokens"] == "1024"], ["30"] * 3
        )
        self.assertEqual(
            len(list((self.root / "results/warmup").glob("*.expected.json"))), 6
        )

    def test_explicit_samples_decode(self):
        result = self.bench(
            "perf-decode",
            LENGTHS="128",
            ROUNDS="1",
            WARMUPS="0",
            NUM_PROMPTS="2",
            OUTPUT_LEN="8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rows()[0]["requested"], "2")
        self.assertEqual(self.rows()[0]["output_tokens"], "8")

    def test_failures_are_recorded_and_stop(self):
        for failure in ("length", "input", "count", "schema", "exit"):
            with self.subTest(failure=failure):
                directory = self.root / failure
                result = self.bench(
                    "prefill",
                    LENGTHS="1024 2048",
                    RESULT_DIR=str(directory),
                    MOCK_FAILURE=failure,
                )
                self.assertNotEqual(result.returncode, 0)
                with (directory / "summary.csv").open() as file:
                    rows = list(csv.DictReader(file))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["status"], "FAIL")
                self.assertFalse(
                    (directory / "measured/r1_in2048_out1_c1.expected.json").exists()
                )

    def test_warmup_failure_not_in_summary(self):
        result = self.bench("perf-prefill", LENGTHS="1024", MOCK_FAILURE="length")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.rows(), [])
        self.assertTrue(list((self.root / "results/warmup").glob("*.validation.json")))

    def test_guards_before_request(self):
        for mode, params in [
            ("smoke", dict(CONCURRENCY="4")),
            ("smoke", dict(LENGTHS="20000")),
            ("decode", dict(OUTPUT_LEN="1")),
            ("smoke", dict(NUM_PROMPTS="0")),
            ("smoke", dict(ROUNDS="0")),
            ("smoke", dict(LENGTHS="1024 1024")),
        ]:
            result = self.bench(mode, **params)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertFalse((self.root / "results").exists())
        self.start(MAX_NUM_SEQS="4")
        self.assertEqual(self.bench(CONCURRENCY="4").returncode, 0)

    def test_cli_missing_option(self):
        result = self.bench(MISSING_FLAG="--save-detailed")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lacks --save-detailed", result.stderr)
        self.assertEqual(self.rows(), [])

    def test_profile_blocks_performance(self):
        self.start(PROFILE_DIR=str(self.root / "profile"))
        result = self.bench("perf-prefill")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("without PROFILE_DIR", result.stderr)

    def test_exact_boundary_usage_and_error(self):
        spec = importlib.util.spec_from_file_location(
            "pcp_test_utils", SCRIPTS / "pcp_test_utils.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tokenizer = types.SimpleNamespace(
            all_special_ids=[0], encode=lambda *a, **kw: [0, 17]
        )
        transformer = types.SimpleNamespace(
            AutoTokenizer=types.SimpleNamespace(
                from_pretrained=lambda *a, **kw: tokenizer
            )
        )
        for wrong in (False, True):
            directory = self.root / f"boundary{wrong}"
            (directory / "measured").mkdir(parents=True)
            (directory / "server.json").write_text(
                (self.root / "server.json").read_text()
            )

            def open_request(request, timeout):
                payload = json.loads(request.data)
                self.assertEqual(payload["prompt"], [17] * len(payload["prompt"]))
                return io.StringIO(
                    json.dumps(
                        dict(
                            usage=dict(
                                prompt_tokens=len(payload["prompt"]) + int(wrong),
                                completion_tokens=1,
                            )
                        )
                    )
                )

            opener = types.SimpleNamespace(open=open_request)
            with (
                patch.dict(sys.modules, transformers=transformer),
                patch.dict(
                    os.environ, LENGTHS="1 3 5", NUM_PROMPTS="1", REQUEST_TIMEOUT="3"
                ),
                patch.object(
                    module.urllib.request, "build_opener", return_value=opener
                ),
            ):
                if wrong:
                    with self.assertRaises(ValueError):
                        module.boundary(directory)
                else:
                    module.boundary(directory)
                    self.assertEqual(
                        len(list((directory / "measured").glob("*.validation.json"))), 3
                    )


if __name__ == "__main__":
    unittest.main()
