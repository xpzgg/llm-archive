#!/usr/bin/env python3
"""Small PCP test-side helpers: strict result validation, CSV, token-ID requests.

No model output accuracy evaluation. The shell scripts own launch/benchmark flow.
"""

import csv
import datetime
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time
import urllib.error
import urllib.request


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def integer(value, name, minimum=1):
    if not str(value).isascii() or not str(value).isdigit() or int(value) < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}: {value!r}")
    return int(value)


def config():
    server = read(os.environ["SERVER_RECORD"])
    req = server["requested"]
    if req["MODE"] not in ("xlite", "native-eager", "native-production"):
        raise ValueError(
            "SERVER_RECORD must come from the current start_single_xlite.sh"
        )
    concurrency = integer(os.environ["CONCURRENCY"], "CONCURRENCY")
    if concurrency > integer(req["MAX_NUM_SEQS"], "server MAX_NUM_SEQS"):
        raise ValueError(
            "CONCURRENCY exceeds recorded MAX_NUM_SEQS; change server MAX_NUM_SEQS and restart first"
        )
    for key in (
        "ROUNDS",
        "LONG_NUM_PROMPTS",
        "DEFAULT_SAMPLES",
        "OUTPUT_LEN",
        "REQUEST_TIMEOUT",
        "CELL_TIMEOUT",
    ):
        integer(os.environ[key], key)
    for key in ("WARMUPS", "SEED"):
        integer(os.environ[key], key, 0)
    if os.environ.get("NUM_PROMPTS"):
        integer(os.environ["NUM_PROMPTS"], "NUM_PROMPTS")
    lengths = [integer(s, "input length") for s in os.environ["LENGTHS"].split()]
    if not lengths or len(lengths) != len(set(lengths)):
        raise ValueError("LENGTHS must be a nonempty list of distinct lengths")
    output = int(os.environ["OUTPUT_LEN"])
    if max(lengths) + output > int(req["MAX_MODEL_LEN"]):
        raise ValueError("input + output exceeds recorded MAX_MODEL_LEN")
    mode = os.environ["MODE"]
    if "decode" in mode and output < 2:
        raise ValueError("Decode requires OUTPUT_LEN >= 2")
    if mode == "boundary" and (
        concurrency != 1
        or int(os.environ["ROUNDS"]) != 1
        or int(os.environ["WARMUPS"]) != 0
    ):
        raise ValueError(
            "boundary is a sequential functional check: C1, ROUNDS=1, WARMUPS=0"
        )
    if mode.startswith("perf-"):
        if "--profiler-config" in server["command"]:
            raise ValueError(
                "Performance runs require a server restarted without PROFILE_DIR"
            )
        if os.environ.get("ASCEND_LAUNCH_BLOCKING", "0") != "0":
            raise ValueError("Unset ASCEND_LAUNCH_BLOCKING for performance runs")
    for key in ("MODEL", "PORT"):
        if os.environ.get(key) and os.environ[key] != req[key]:
            raise ValueError(
                f"{key} differs from SERVER_RECORD; use the record from the running server"
            )
    print(req["MODE"], req["MODEL"], req["PORT"], sep="\n")


def manifest():
    keys = (
        "MODE",
        "CONCURRENCY",
        "ROUNDS",
        "WARMUPS",
        "NUM_PROMPTS",
        "LONG_NUM_PROMPTS",
        "DEFAULT_SAMPLES",
        "OUTPUT_LEN",
        "LENGTHS",
        "SEED",
        "CELL_TIMEOUT",
        "REQUEST_TIMEOUT",
    )
    print(
        json.dumps(
            dict(
                created=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                parameters={k: os.environ[k] for k in keys},
                server_record=read(os.environ["SERVER_RECORD"]),
                coverage="Request success/length checks only. PCP branch coverage needs trace review.",
            ),
            indent=2,
        )
    )


def expect(path, phase, round_, length, output, count, concurrency):
    write(
        path,
        dict(
            phase=phase,
            round=int(round_),
            input_tokens=int(length),
            output_tokens=int(output),
            requested=int(count),
            concurrency=int(concurrency),
        ),
    )


def inspect(expected_path):
    expected = read(expected_path)
    stem = str(expected_path).removesuffix(".expected.json")
    problems = []
    data = {}
    try:
        rc = int(Path(stem + ".exit-code").read_text())
        if rc:
            problems.append(f"command exit={rc}")
    except (OSError, ValueError):
        problems.append("missing/invalid command exit code")
    try:
        data = read(stem + ".json")
        if not isinstance(data, dict):
            raise ValueError("JSON result is not an object")
        count = expected["requested"]
        if data.get("completed") != count or data.get("failed") != 0:
            problems.append(
                f"completed/failed={data.get('completed')}/{data.get('failed')}, expected {count}/0"
            )
        for field, target in (
            ("input_lens", expected["input_tokens"]),
            ("output_lens", expected["output_tokens"]),
        ):
            values = data.get(field)
            if not isinstance(values, list) or len(values) != count:
                problems.append(
                    f"{field} missing or wrong count; require --save-detailed (CLI/schema mismatch)"
                )
            elif any(type(v) is not int or v != target for v in values):
                problems.append(
                    f"{field} differs from requested {target}: {values[:12]}"
                )
        for field, target in (
            ("total_input_tokens", count * expected["input_tokens"]),
            ("total_output_tokens", count * expected["output_tokens"]),
        ):
            if data.get(field) != target:
                problems.append(f"{field}={data.get(field)}, expected {target}")
        if any(data.get("errors", [])):
            problems.append("request errors present; inspect raw JSON/log")
    except (OSError, ValueError, TypeError) as error:
        problems.append(f"result unavailable/invalid: {error}")
        if not isinstance(data, dict):
            data = {}
    status = dict(status="FAIL" if problems else "PASS", errors=problems)
    write(stem + ".validation.json", status)
    return expected, data, status


METRICS = [
    f"{stat}_{metric}_ms"
    for metric in ("ttft", "tpot", "itl", "e2el")
    for stat in ("mean", "median")
]
METRICS += [
    "p99_ttft_ms",
    "p99_tpot_ms",
    "request_throughput",
    "output_throughput",
    "total_token_throughput",
    "duration",
]


def metric(data, key, expected):
    if expected["output_tokens"] == 1 and ("tpot" in key or "itl" in key):
        return "N/A"
    value = data.get(key)
    return value if isinstance(value, (int, float)) and math.isfinite(value) else "N/A"


def summary(directory):
    directory = Path(directory)
    server_mode = read(directory / "server.json")["requested"]["MODE"]
    rows = []
    # Never glob all JSON: vLLM also writes *.pytorch.json; warmups are separate.
    for path in sorted((directory / "measured").glob("*.expected.json")):
        expected, data, status = inspect(path)
        row = dict(
            server_mode=server_mode,
            test_mode=os.environ["MODE"],
            **expected,
            completed=data.get("completed", "N/A"),
            failed=data.get("failed", "N/A"),
            status=status["status"],
            error="; ".join(status["errors"]),
            result_file=path.name.replace(".expected", ""),
        )
        row.update({key: metric(data, key, expected) for key in METRICS})
        rows.append(row)
    rows.sort(key=lambda row: (row["round"], row["input_tokens"], row["output_tokens"], row["concurrency"]))
    fields = [
        "server_mode",
        "test_mode",
        "phase",
        "round",
        "input_tokens",
        "output_tokens",
        "requested",
        "concurrency",
        "completed",
        "failed",
        "status",
        "error",
        *METRICS,
        "result_file",
    ]
    with (directory / "summary.csv").open("w", newline="") as output:
        writer = csv.DictWriter(output, fields)
        writer.writeheader()
        writer.writerows(rows)
    def display(value):
        return f"{value:.2f}" if isinstance(value, (int, float)) else str(value)

    rounds = {row["round"] for row in rows}
    show_tpot = any(row["output_tokens"] > 1 for row in rows)
    current_round = None
    for row in rows:
        if row["round"] != current_round:
            current_round = row["round"]
            if len(rounds) > 1:
                print(f"\nRound {current_round}")
            header = "\nTokens   Success/Failed   Mean TTFT(ms)   Median TTFT(ms)   P99 TTFT(ms)"
            if show_tpot:
                header += "   Mean TPOT(ms)   Median TPOT(ms)   P99 TPOT(ms)"
            print(header)
        counts = f"{row['completed']}/{row['failed']}"
        line = (f"{row['input_tokens']:6d}   {counts:>14}   "
                f"{display(row['mean_ttft_ms']):>13}   {display(row['median_ttft_ms']):>15}   "
                f"{display(row['p99_ttft_ms']):>12}")
        if show_tpot:
            line += (f"   {display(row['mean_tpot_ms']):>13}   "
                     f"{display(row['median_tpot_ms']):>15}   {display(row['p99_tpot_ms']):>12}")
        print(line)
        if row["status"] == "FAIL":
            print(f"  FAIL: {row['error']}")
    return 1 if any(row["status"] == "FAIL" for row in rows) else 0


def boundary(directory):
    from transformers import AutoTokenizer

    directory = Path(directory)
    req = read(directory / "server.json")["requested"]
    tok = AutoTokenizer.from_pretrained(req["MODEL"], trust_remote_code=True)
    token = next(
        t
        for t in tok.encode("测试北京", add_special_tokens=False)
        if t not in tok.all_special_ids
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    count = int(os.environ["NUM_PROMPTS"] or os.environ["DEFAULT_SAMPLES"])
    timeout = int(os.environ["REQUEST_TIMEOUT"])
    for length in map(int, os.environ["LENGTHS"].split()):
        stem = directory / "measured" / f"r1_in{length}_out1_c1"
        expected_path = Path(str(stem) + ".expected.json")
        expect(expected_path, "measured", 1, length, 1, count, 1)
        data = dict(
            completed=0,
            failed=0,
            input_lens=[],
            output_lens=[],
            errors=[],
            responses=[],
            latencies_ms=[],
            length_source="server usage; token-ID prompt, no chat template",
        )
        for _ in range(count):
            payload = dict(
                model="glm-52",
                prompt=[token] * length,
                max_tokens=1,
                temperature=0,
                ignore_eos=True,
            )
            request = urllib.request.Request(
                f"http://127.0.0.1:{req['PORT']}/v1/completions",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            start = time.perf_counter()
            try:
                with opener.open(request, timeout=timeout) as response:
                    result = json.load(response)
                data["responses"].append(result)
                usage = result["usage"]
                data["input_lens"].append(usage["prompt_tokens"])
                data["output_lens"].append(usage["completion_tokens"])
                data["completed"] += 1
                data["errors"].append("")
            except (OSError, ValueError, KeyError, TypeError) as error:
                detail = (
                    error.read().decode(errors="replace")
                    if isinstance(error, urllib.error.HTTPError)
                    else str(error)
                )
                data["failed"] += 1
                data["errors"].append(detail)
            data["latencies_ms"].append((time.perf_counter() - start) * 1000)
        data["total_input_tokens"] = sum(data["input_lens"])
        data["total_output_tokens"] = sum(data["output_lens"])
        # Nonstreaming client measures E2E, not TTFT or ITL.
        data["mean_e2el_ms"] = statistics.mean(data["latencies_ms"])
        data["median_e2el_ms"] = statistics.median(data["latencies_ms"])
        write(str(stem) + ".json", data)
        Path(str(stem) + ".exit-code").write_text("0\n")
        _, _, status = inspect(expected_path)
        print(f"boundary {length}: {status['status']}", flush=True)
        if status["status"] != "PASS":
            raise ValueError("; ".join(status["errors"]))


def main():
    command, *args = sys.argv[1:]
    if command == "config":
        config()
    elif command == "manifest":
        manifest()
    elif command == "expect":
        expect(*args)
    elif command == "validate":
        _, _, status = inspect(args[0])
        if status["status"] != "PASS":
            raise ValueError("; ".join(status["errors"]))
    elif command == "summary":
        return summary(args[0])
    elif command == "boundary":
        boundary(args[0])
    else:
        raise ValueError(f"Unknown command: {command}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, StopIteration) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
