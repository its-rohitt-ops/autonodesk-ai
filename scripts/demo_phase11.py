"""Phase 11 demo script — approval gate and escalation (P11-5).

Runs two demo tickets end-to-end against a live backend:

* **CD-1002** (refund) — the workflow classifies it as ``billing`` with
  high risk (deterministic rule floor) and a ``create_refund_request`` action
  that needs approval.  Because the plan has gated actions, the graph routes
  to ``human_approval`` regardless of risk level; the script approves it and
  the workflow resumes to execute the refund.
* **CD-1005** (security breach) — the workflow classifies it as ``security``
  with high risk and no gated actions; the graph routes directly to
  ``escalation`` and the ticket is handed to a human team.

Prerequisites:

1. The backend is running (``uvicorn backend.app.main:app`` or
   ``python -m uvicorn backend.app.main:app --port 8000``).
2. ``DEMO_MODE=true`` so the seed data loads and ``/demo-login`` works.
3. The database has been seeded (the app bootstraps on startup when empty).

Usage::

    python scripts/demo_phase11.py
    python scripts/demo_phase11.py --base-url http://localhost:8000
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

import requests

DEFAULT_BASE_URL = "http://localhost:8000"


def _login(base_url: str, email: str = "sam.agent@clouddesk.demo") -> str:
    """Get a demo JWT for the agent role."""
    resp = requests.post(
        f"{base_url}/api/v1/auth/demo-login",
        json={"email": email, "role": "agent"},
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _wait_for_run(base_url: str, token: str, ticket_ref: str, timeout: int = 30) -> dict[str, Any]:
    """Poll the workflow status until it is no longer ``running``.

    Returns the workflow data dict.  A ``waiting_on_approval`` status is also
    terminal for this poll — it means the graph paused at ``human_approval`` and
    the demo needs to approve it next.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = requests.get(
            f"{base_url}/api/v1/tickets/{ticket_ref}/workflow",
            headers=_headers(token),
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            status = data.get("status", "")
            if status not in ("queued", "running"):
                return data
        time.sleep(1)
    raise TimeoutError(f"workflow for {ticket_ref} did not finish in {timeout}s")


def _demo_cd1002(base_url: str, token: str) -> None:
    """CD-1002: refund → approval gate → approve → execute."""
    print("\n=== CD-1002: Refund request (approval gate) ===")
    print("Running the workflow for CD-1002...")

    resp = requests.post(
        f"{base_url}/api/v1/tickets/CD-1002/run",
        headers=_headers(token),
        timeout=10,
    )
    resp.raise_for_status()
    run_data = resp.json()
    print(f"  Run started: workflow_id={run_data.get('workflow_id', '?')}")

    # Wait for the workflow to pause (waiting_on_approval) or finish.
    print("  Waiting for the workflow to reach a decision point...")
    wf = _wait_for_run(base_url, token, "CD-1002")
    wf_status = wf.get("status", "?")
    print(f"  Workflow status: {wf_status}")

    if wf_status == "waiting_on_approval":
        # Find the pending approval request via the approvals list endpoint.
        print("  Workflow is paused for approval. Finding the approval request...")
        list_resp = requests.get(
            f"{base_url}/api/v1/approvals",
            headers=_headers(token),
            params={"ticket_id": "CD-1002", "status": "pending"},
            timeout=10,
        )
        if list_resp.status_code == 200:
            approvals = list_resp.json().get("approvals", [])
            flat_ids = [a["id"] for a in approvals]
        else:
            flat_ids = []

        if flat_ids:
            approval_id = flat_ids[0]
            print(f"  Approving request {approval_id}...")
            approve_resp = requests.post(
                f"{base_url}/api/v1/approvals/{approval_id}/approve",
                headers=_headers(token),
                json={"note": "Confirmed the refund is legitimate (demo)"},
                timeout=10,
            )
            approve_resp.raise_for_status()
            print(f"  Approved: {approve_resp.json()}")

            # Wait for the resumed workflow to finish.
            print("  Waiting for the resumed workflow to complete...")
            wf2 = _wait_for_run(base_url, token, "CD-1002", timeout=30)
            print(f"  Final workflow status: {wf2.get('status', '?')}")
        else:
            print("  No approval request ids found in events; skipping approval.")
    else:
        print(f"  Workflow did not pause for approval (status={wf_status}); skipping approve step.")

    print("  CD-1002 demo complete.")


def _demo_cd1005(base_url: str, token: str) -> None:
    """CD-1005: security breach → escalation (no approval needed)."""
    print("\n=== CD-1005: Security breach (escalation) ===")
    print("Running the workflow for CD-1005...")

    resp = requests.post(
        f"{base_url}/api/v1/tickets/CD-1005/run",
        headers=_headers(token),
        timeout=10,
    )
    resp.raise_for_status()
    run_data = resp.json()
    print(f"  Run started: workflow_id={run_data.get('workflow_id', '?')}")

    print("  Waiting for the workflow to complete...")
    wf = _wait_for_run(base_url, token, "CD-1005")
    wf_status = wf.get("status", "?")
    print(f"  Final workflow status: {wf_status}")

    # Check the ticket status — it should be "escalated".
    ticket_resp = requests.get(
        f"{base_url}/api/v1/tickets/CD-1005",
        headers=_headers(token),
        timeout=10,
    )
    if ticket_resp.status_code == 200:
        ticket = ticket_resp.json()
        print(f"  Ticket status: {ticket.get('status', '?')}")
        print(f"  Ticket category: {ticket.get('category', '?')}")

    print("  CD-1005 demo complete.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 11 demo: approval gate + escalation")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Backend base URL")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")

    print(f"Phase 11 demo — {base_url}")
    print("Logging in as sam.agent@clouddesk.demo (agent role)...")
    token = _login(base_url)
    print("  Token acquired.")

    try:
        _demo_cd1002(base_url, token)
        _demo_cd1005(base_url, token)
    except requests.ConnectionError:
        print(f"\nERROR: Cannot connect to {base_url}. Is the backend running?", file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1

    print("\n=== Phase 11 demo complete ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())