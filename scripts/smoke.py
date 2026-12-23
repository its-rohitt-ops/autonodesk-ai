"""Smoke test for a running CloudDesk stack (P14-4, `make smoke`).

Checks the two health endpoints that every delivery surface promises:

* ``/health/live`` — process liveness (no I/O), always 200 when up.
* ``/health/ready`` — dependency readiness; 200 only when the settings
  checks pass.

Usage::

    BASE_URL=http://localhost:8000 python scripts/smoke.py

Exits 0 when both endpoints answer 200, 1 otherwise (unreachable server,
non-200 status, timeout). Pure stdlib: no ``requests`` dependency, so the
same script runs inside any image or on any developer machine.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "http://localhost:8000"
ENDPOINTS = ("/health/live", "/health/ready")


def check(base_url: str, timeout: float = 5.0) -> list[str]:
    """Return one failure message per endpoint that is not HTTP 200."""
    failures: list[str] = []
    for endpoint in ENDPOINTS:
        url = f"{base_url.rstrip('/')}{endpoint}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                status = response.status
        except urllib.error.HTTPError as exc:  # server answered, wrong status
            failures.append(f"{url}: HTTP {exc.code}")
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            failures.append(f"{url}: unreachable ({exc})")
            continue
        if status != 200:
            failures.append(f"{url}: HTTP {status}")
        else:
            print(f"{url}: {status}")
    return failures


def main() -> int:
    base_url = os.environ.get("BASE_URL", DEFAULT_BASE_URL)
    failures = check(base_url)
    if failures:
        for failure in failures:
            print(f"smoke: FAIL {failure}", file=sys.stderr)
        print(f"smoke: {base_url} is not healthy (start it with 'make backend' or 'docker compose up')", file=sys.stderr)
        return 1
    print(f"smoke: {base_url} healthy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
