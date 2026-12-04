"""Append a research note from a JSON file to data/research.json and print its id.

Note JSON: {"title": str, "summary": str, "market_view": {"stocks": str, "crypto": str},
            "findings": [{"headline": str, "detail": str, "impact": "positive|negative|neutral",
                          "symbols": [str], "sources": [url]}],
            "category_updates": [{"symbol": str, "tags": [str], "why": str}],   # optional
            "decisions": str}
"""
import json
import sys

from common import load, save, now_iso

REQUIRED = ("title", "summary", "findings", "decisions")


def main():
    note = json.load(open(sys.argv[1], encoding="utf-8"))
    for k in REQUIRED:
        if not note.get(k):
            sys.exit(f"missing {k}")
    for f in note["findings"]:
        if not f.get("sources"):
            sys.exit(f"finding without sources: {f.get('headline')}")
    notes = load("research.json", [])
    note["id"] = f"R{len(notes) + 1:04d}"
    note["ts"] = now_iso()
    notes.append(note)
    save("research.json", notes)
    print(note["id"])


if __name__ == "__main__":
    main()
