"""Small load test: many parallel requests against a running API, to compare changes.

    python scripts/load_test.py http://127.0.0.1:8010 --requests 400 --workers 10
"""

from __future__ import annotations

import argparse
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PATHS = ["/jobs", "/jobs?skill=aws", "/jobs?country=chile&min_score=30", "/skills/top", "/skills/missing"]


def hit(url: str) -> tuple[float, int, int]:
    start = time.perf_counter()
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310 (local URL given on the command line)
        body = resp.read()
        return time.perf_counter() - start, resp.status, len(body)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("base", help="e.g. http://127.0.0.1:8010")
    ap.add_argument("--requests", type=int, default=400)
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()
    urls = [args.base.rstrip("/") + PATHS[i % len(PATHS)] for i in range(args.requests)]

    start = time.perf_counter()
    with ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(hit, urls))
    total = time.perf_counter() - start

    times = sorted(r[0] * 1000 for r in results)
    errors = sum(1 for r in results if r[1] != 200)
    print(f"{args.requests} requests, {args.workers} in parallel, {errors} errors")
    print(f"throughput: {args.requests / total:.0f} req/s   total: {total:.2f} s")
    print(f"latency ms: median {statistics.median(times):.1f}   p95 {times[int(len(times) * 0.95) - 1]:.1f}"
          f"   max {times[-1]:.1f}")
    print(f"response size: {sum(r[2] for r in results) / len(results) / 1024:.1f} KiB on average")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
