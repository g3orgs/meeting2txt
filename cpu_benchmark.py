"""Short, offline CPU scaling test with a reserved share of available CPUs.

This is a synthetic CPU test, not a prediction of WhisperX throughput. Run it
in its own process: nice/affinity changes must never affect the desktop UI.
"""
import hashlib
import json
import math
import platform
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cpu_limits import available_cpus, limit_transcription, suggested_threads


def cpu_identity():
    model = platform.processor() or platform.machine()
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.partition(":")[0].strip() == "model name":
                model = line.partition(":")[2].strip()
                break
    except OSError:
        pass
    return {"cpus": available_cpus(), "model": model}


def candidates(budget):
    return sorted({1, min(2, budget), max(1, budget // 2), budget})


def recommend(rows, budget):
    valid = [(row["threads"], row["score"]) for row in rows
             if isinstance(row, dict) and type(row.get("threads")) is int and 1 <= row["threads"] <= budget
             and type(row.get("score")) in (int, float) and math.isfinite(row["score"]) and row["score"] > 0]
    if not valid:
        raise ValueError("No valid CPU measurements")
    threshold = max(score for _, score in valid) * .9
    return min(threads for threads, score in valid if score >= threshold)


def valid_result(result, identity):
    try:
        budget = suggested_threads(len(identity["cpus"]))
        return (isinstance(result, dict) and result.get("identity") == identity
                and type(result.get("budget")) is int and result["budget"] == budget
                and type(result.get("recommended")) is int and isinstance(result.get("rows"), list)
                and recommend(result["rows"], budget) == result["recommended"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def measure(threads, seconds=.25):
    # Hashlib releases the GIL for these large buffers, allowing real parallel
    # native computation without importing models or creating child processes.
    data = b"meeting2txt-cpu-test\0" * 32768
    times = {}
    def begin():
        times["start"] = time.perf_counter()
        times["end"] = times["start"] + seconds
    barrier = threading.Barrier(threads + 1, action=begin, timeout=10)
    def work():
        count = 0
        barrier.wait()
        while time.perf_counter() < times["end"]:
            hashlib.sha256(data).digest()
            count += 1
        return count * len(data)
    with ThreadPoolExecutor(max_workers=threads) as pool:
        jobs = [pool.submit(work) for _ in range(threads)]
        barrier.wait()
        amount = sum(job.result() for job in jobs)
    return amount / (time.perf_counter() - times["start"]) / 1_000_000


def run(emit):
    identity = cpu_identity()
    budget = suggested_threads(len(identity["cpus"]))
    limit_transcription(budget)
    choices = candidates(budget)
    rows = []
    for index, threads in enumerate(choices):
        emit({"event": "progress", "threads": threads, "percent": round(index * 100 / len(choices))})
        score = statistics.median(measure(threads) for _ in range(3))
        rows.append({"threads": threads, "score": score})
        time.sleep(.1)
    emit({"event": "result", "identity": identity, "budget": budget, "rows": rows,
          "recommended": recommend(rows, budget)})


if __name__ == "__main__":
    try:
        run(lambda data: print(json.dumps(data), flush=True))
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
