"""Append a weekly review from a JSON file to data/reviews.json.

Review JSON: {"week": "2026-W49", "period": {"from": iso, "to": iso}, "headline": str,
  "stats": {...output of weekly_stats.py...}, "successes": [str], "failures": [str],
  "lessons": [str], "next_week": [str], "body_markdown": str}
"""
import json
import sys

from common import load, save, now_iso


def main():
    rv = json.load(open(sys.argv[1], encoding="utf-8"))
    for k in ("week", "headline", "successes", "failures", "lessons"):
        if k not in rv:
            sys.exit(f"missing {k}")
    reviews = [r for r in load("reviews.json", []) if r["week"] != rv["week"]]
    rv["ts"] = now_iso()
    reviews.append(rv)
    save("reviews.json", reviews)
    print("saved review", rv["week"])


if __name__ == "__main__":
    main()
