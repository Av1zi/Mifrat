#!/usr/bin/env python3
"""Bounded local static baseline for site/dist, not a production capacity test."""
import http.client
import math
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DIST = Path(__file__).resolve().parents[1] / "dist"
ROUTES = {
    "/": "index.html",
    "/data/site/index.json": "data/site/index.json",
    "/data/site/cpu.json": "data/site/cpu.json",
    "/data/site/meta.json": "data/site/meta.json",
}
PATHS = tuple(ROUTES)
MAX_REQUESTS = 96
TIMEOUT_S = 2.0
WARM_REPEATS = 5
BURST_WORKERS = 4
BURST_ROUNDS = 6
WARM_P95_MS = 250.0
BURST_P95_MS = 1000.0
RECOVERY_MS = 250.0

class SmokeFailure(RuntimeError):
    pass

def load_expected_payloads():
    root = DIST.resolve()
    expected = {}
    for path, rel in ROUTES.items():
        target = (root / rel).resolve()
        if root not in target.parents or not target.is_file():
            raise SmokeFailure(f"invalid static asset {path}")
        try:
            payload = target.read_bytes()
        except OSError:
            raise SmokeFailure(f"unreadable static asset {path}") from None
        if not payload:
            raise SmokeFailure(f"empty static asset {path}")
        expected[path] = payload
    return expected

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def log_message(self, *args):
        pass

class Measurer:
    def __init__(self, port):
        self.port = port
        self.lock = threading.Lock()
        self.requests = 0
        self.active = 0
        self.peak = 0
        self.timeouts = 0

    def get(self, path):
        with self.lock:
            if self.requests >= MAX_REQUESTS:
                raise SmokeFailure("request limit reached")
            self.requests += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=TIMEOUT_S
        )
        start = time.perf_counter()
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            response = conn.getresponse()
            body = response.read()
            elapsed_ms = (time.perf_counter() - start) * 1000
            return response.status, body, elapsed_ms
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            with self.lock:
                if isinstance(exc, TimeoutError):
                    self.timeouts += 1
            raise SmokeFailure(
                f"request failed {path} {type(exc).__name__}"
            ) from None
        finally:
            conn.close()
            with self.lock:
                self.active -= 1

def checked(measurer, path, expected):
    status, body, ms = measurer.get(path)
    if status != 200 or body != expected[path]:
        raise SmokeFailure(
            f"mismatch {path} status={status} bytes={len(body)} "
            f"expected_bytes={len(expected[path])}"
        )
    return ms

def p95(values):
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)]

def main():
    started = time.perf_counter()
    tracemalloc.start()
    server = None
    measurer = None
    expected = {}
    cold_ms = {}
    warm = []
    burst = []
    recovery_ms = None
    failure = None
    try:
        expected = load_expected_payloads()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        measurer = Measurer(server.server_address[1])
        for path in PATHS:
            status, body, ms = measurer.get(path)
            cold_ms[path] = ms
            if status != 200 or body != expected[path]:
                raise SmokeFailure(
                    f"cold mismatch {path} status={status} bytes={len(body)} "
                    f"expected_bytes={len(expected[path])}"
                )
        for _ in range(WARM_REPEATS):
            for path in PATHS:
                warm.append(checked(measurer, path, expected))
        with ThreadPoolExecutor(max_workers=BURST_WORKERS) as pool:
            for _ in range(BURST_ROUNDS):
                burst.extend(
                    pool.map(
                        lambda path: checked(measurer, path, expected), PATHS
                    )
                )
        recovery_ms = checked(measurer, "/", expected)
        if recovery_ms > RECOVERY_MS:
            raise SmokeFailure("recovery threshold exceeded")
        if p95(warm) > WARM_P95_MS or p95(burst) > BURST_P95_MS:
            raise SmokeFailure("p95 threshold exceeded")
    except SmokeFailure as exc:
        failure = str(exc)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        elapsed = time.perf_counter() - started
    requests = measurer.requests if measurer else 0
    timeouts = measurer.timeouts if measurer else 0
    peak_concurrency = measurer.peak if measurer else 0
    print("Local static baseline only. Not a production capacity measurement.")
    print(
        f"requests={requests} timeouts={timeouts} "
        f"peak_concurrency={peak_concurrency} elapsed_s={elapsed:.3f} "
        f"peak_traced_memory_kib={peak / 1024:.1f}"
    )
    expected_sizes = " ".join(
        f"{path}={len(expected[path])}"
        for path in PATHS
        if path in expected
    )
    print(f"payload_bytes {expected_sizes}")
    cold_latencies = " ".join(
        f"{path}={cold_ms[path]:.2f}"
        for path in PATHS
        if path in cold_ms
    )
    print(f"cold_ms {cold_latencies}")
    if warm and burst:
        print(
            f"warm_p95_ms={p95(warm):.2f} limit_ms={WARM_P95_MS:.1f} "
            f"burst_p95_ms={p95(burst):.2f} limit_ms={BURST_P95_MS:.1f}"
        )
    if recovery_ms is not None:
        print(f"recovery_ms={recovery_ms:.2f} limit_ms={RECOVERY_MS:.1f}")
    print(f"FAIL {failure}" if failure else "PASS local static smoke thresholds")
    return 1 if failure else 0

if __name__ == "__main__":
    raise SystemExit(main())
