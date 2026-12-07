"""SPIKE S2: what does the browser receive for a Maps search?

Opens each search URL in headed real Chrome, logs every request/response,
saves the embedded APP_INITIALIZATION_STATE payload and every ``)]}'``-prefixed
XHR body under captures/<city>_headed/, and scrolls the feed (<=12 steps).

Budget: 1 browser navigation per city (hard-enforced by budget.py; total
limit 14 navigations across all spikes). Usage:

    uv run --with playwright --with httpx s2_browser_capture.py austin [dhaka]
"""
import json
import sys

from budget import Budget
from mapsbrowser import capture

if __name__ == "__main__":
    budget = Budget.load()
    for city in sys.argv[1:] or ["austin"]:
        s = capture(city, "headed", "s2", budget)
        print(json.dumps({k: v for k, v in s.items() if not k.startswith("_")}, indent=1))
    print(f"budget: nav {budget.nav_count}, http {budget.http_count}")
