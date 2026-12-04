"""Append a weekly review from a JSON file to data/reviews.json.

Review JSON: {"week": "2026-W49", "period": {"from": iso, "to": iso}, "headline": str,
  "tldr": str,   # REQUIRED: 1-3 plain sentences, max 320 characters, shown at the top of the page
  "stats": {...output of weekly_stats.py...}, "successes": [str], "failures": [str],
  "lessons": [str], "next_week": [str], "body_markdown": str}
"""
import json
import sys

from common import load, save, now_iso


def main():
    rv = json.load(open(sys.argv[1], encoding="utf-8"))
    for k in ("week", "headline", "tldr", "successes", "failures", "lessons"):
        if k not in rv:
            sys.exit(f"missing {k}")
    if len(rv["tldr"]) > 320:
        sys.exit("tldr is too long; keep it to 320 characters (1-3 sentences)")
    reviews = [r for r in load("reviews.json", []) if r["week"] != rv["week"]]
    rv["ts"] = now_iso()
    reviews.append(rv)
    save("reviews.json", reviews)
    print("saved review", rv["week"])


if __name__ == "__main__":
    main()
