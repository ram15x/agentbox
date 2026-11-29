"""Day-1 raw payload capture. Registered as a Claude Code hook command for MANY events; writes the hook's stdin JSON,
untouched, as one line of captures/raw.jsonl (plus a timestamp and how long this process took), then exits 0.

Collector rules (handoff section 5): fast, fail-open, silent. It never prints to stdout/stderr, never exits non-zero, never
raises. If the capture directory is unwritable it silently drops the event (set AGENTBOX_CAPTURE_ERRLOG to see why).
Nothing here is the final collector; it exists only to see what a real session sends. captures/ is gitignored because it
holds prompts and code."""

import json
import os
import sys
import time


def main() -> None:
    t0 = time.perf_counter()
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw) if raw.strip() else None
        ok = True
    except Exception:
        payload, ok = raw, False  # keep the bytes even if it is not JSON
    d = os.environ.get("AGENTBOX_CAPTURE_DIR") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "captures"
    )
    os.makedirs(d, exist_ok=True)
    rec = {"captured_at": time.time(), "json_ok": ok, "argv": sys.argv[1:], "payload": payload}
    rec["capture_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    with open(os.path.join(d, "raw.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:  # fail-open: nothing may escape
        log = os.environ.get("AGENTBOX_CAPTURE_ERRLOG")
        if log:
            try:
                open(log, "a").write(f"{time.time()} {type(e).__name__}: {e}\n")
            except Exception:
                pass
    sys.exit(0)
