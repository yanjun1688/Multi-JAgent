"""Read-only smoke checks for a running DeskFlow instance.

Usage:
    python deploy/smoke_test.py --base-url http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import sys

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="DeskFlow read-only smoke checks")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765", help="Running DeskFlow base URL")
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    checks: list[tuple[str, bool, str]] = []

    try:
        with httpx.Client(base_url=base_url, timeout=5.0, follow_redirects=True) as client:
            response = client.get("/api/health")
            payload = response.json() if response.status_code == 200 else {}
            checks.append(("health", response.status_code == 200 and payload.get("status") == "ok", f"HTTP {response.status_code}"))

            response = client.get("/")
            checks.append(
                (
                    "ui",
                    response.status_code == 200
                    and "text/html" in response.headers.get("content-type", "")
                    and 'id="app"' in response.text,
                    f"HTTP {response.status_code}",
                )
            )

            response = client.get("/api/tickets")
            tickets = response.json() if response.status_code == 200 else []
            checks.append(("tickets", response.status_code == 200 and isinstance(tickets, list), f"{len(tickets)} tickets"))

            response = client.get("/api/stats")
            stats = response.json() if response.status_code == 200 else {}
            checks.append(
                (
                    "stats",
                    response.status_code == 200 and stats.get("total") == len(tickets),
                    f"total={stats.get('total')}",
                )
            )

            response = client.get("/openapi.json")
            paths = response.json().get("paths", {}) if response.status_code == 200 else {}
            checks.append(("openapi", response.status_code == 200 and "/api/tickets" in paths, f"{len(paths)} paths"))
    except (httpx.HTTPError, ValueError) as exc:
        print(f"FAIL  connection: {type(exc).__name__}: {exc}")
        return 1

    failed = 0
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<9} {detail}")
        failed += 0 if ok else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
