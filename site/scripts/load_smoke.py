#!/usr/bin/env python3
"""Bounded local static baseline for site/dist, not a production capacity test."""
import http.client, math, threading, time, tracemalloc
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
MAX_REQUESTS, TIMEOUT_S = 96, 2.0
WARM_REPEATS, BURST_WORKERS, BURST_ROUNDS = 5, 4, 6
WARM_P95_MS, BURST_P95_MS = 250.0, 1000.0

class SmokeFailure(RuntimeError): pass

def validate_routes():
    root = DIST.resolve()
    for path, rel in ROUTES.items():
        target = (root / rel).resolve()
        if root not in target.parents or not target.is_file():
            raise SmokeFailure(f"invalid static asset {path}")

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)
    def log_message(self, *args): pass

class Measurer:
    def __init__(self, port):
        self.port, self.lock = port, threading.Lock()
        self.requests = self.active = self.peak = self.timeouts = 0
    def get(self, path):
        with self.lock:
            if self.requests >= MAX_REQUESTS:
                raise SmokeFailure("request limit reached")
            self.requests += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=TIMEOUT_S)
        start = time.perf_counter()
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            resp = conn.getresponse()
            return resp.status, resp.read(), (time.perf_counter() - start) * 1000
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            with self.lock:
                self.timeouts += isinstance(exc, TimeoutError)
            raise SmokeFailure(f"request failed {path} {type(exc).__name__}") from None
        finally:
            conn.close()
            with self.lock:
                self.active -= 1

def checked(m, path, cold):
    status, body, ms = m.get(path)
    if status != 200 or body != cold[path]:
        raise SmokeFailure(f"mismatch {path} status={status} bytes={len(body)}")
    return ms

def p95(values):
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)]

def main():
    started = time.perf_counter()
    tracemalloc.start()
    server = m = None
    cold, warm, burst, recovery_ms, failure = {}, [], [], None, None
    try:
        validate_routes()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        m = Measurer(server.server_address[1])
        for path in PATHS:
            status, body, _ = m.get(path)
            if status != 200 or not body:
                raise SmokeFailure(f"cold check failed {path} status={status} bytes={len(body)}")
            cold[path] = body
        for _ in range(WARM_REPEATS):
            for path in PATHS:
                warm.append(checked(m, path, cold))
        with ThreadPoolExecutor(max_workers=BURST_WORKERS) as pool:
            for _ in range(BURST_ROUNDS):
                burst.extend(pool.map(lambda path: checked(m, path, cold), PATHS))
        recovery_ms = checked(m, "/", cold)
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
    print("Local static baseline only. Not a production capacity measurement.")
    print(f"requests={m.requests if m else 0} timeouts={m.timeouts if m else 0} "
          f"peak_concurrency={m.peak if m else 0} elapsed_s={elapsed:.3f} "
          f"peak_traced_memory_kib={peak / 1024:.1f}")
    print("payload_bytes " + " ".join(f"{p}={len(cold[p])}" for p in PATHS if p in cold))
    if warm and burst:
        print(f"warm_p95_ms={p95(warm):.2f} limit_ms={WARM_P95_MS:.1f} "
              f"burst_p95_ms={p95(burst):.2f} limit_ms={BURST_P95_MS:.1f}")
    if recovery_ms is not None:
        print(f"recovery_ms={recovery_ms:.2f}")
    print(f"FAIL {failure}" if failure else "PASS local static smoke thresholds")
    return 1 if failure else 0

if __name__ == "__main__":
    raise SystemExit(main())
