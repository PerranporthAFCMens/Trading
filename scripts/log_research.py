"""Append a research note from a JSON file to data/research.json and print its id.

Note JSON: {"title": str,                      # short headline, under ~90 characters
            "tldr": str,                       # REQUIRED: 1-3 plain sentences, max 320 characters.
                                               # What happened, what it means, what we did.
            "stance": {"stocks": "bullish|neutral|bearish", "crypto": "bullish|neutral|bearish"},
            "summary": str,                    # a short paragraph of context, max ~600 characters
            "market_view": {"stocks": str, "crypto": str},   # one or two sentences each
            "findings": [{"headline": str,     # the finding in one line; it is what readers see
                          "detail": str,       # one or two sentences, shown only when expanded
                          "impact": "positive|negative|neutral",
                          "symbols": [str], "sources": [url]}],
            "category_updates": [{"symbol": str, "tags": [str], "why": str}],   # optional
            "decisions": str}                  # one or two sentences

The website shows the TL;DR, stance gauges and finding headlines up front and hides the
rest behind "more", so keep the TL;DR self-contained and every headline informative.
"""
import json
import sys

from common import load, save, now_iso

REQUIRED = ("title", "tldr", "summary", "findings", "decisions")
STANCES = ("bullish", "neutral", "bearish")
TLDR_MAX = 320


def main():
    note = json.load(open(sys.argv[1], encoding="utf-8"))
    for k in REQUIRED:
        if not note.get(k):
            sys.exit(f"missing {k}")
    if len(note["tldr"]) > TLDR_MAX:
        sys.exit(f"tldr is {len(note['tldr'])} characters; keep it to {TLDR_MAX} (1-3 sentences)")
    for k, v in (note.get("stance") or {}).items():
        if k not in ("stocks", "crypto") or v not in STANCES:
            sys.exit(f"stance must be {{'stocks'|'crypto': {'|'.join(STANCES)}}}, got {k}: {v}")
    for f in note["findings"]:
        if not f.get("sources"):
            sys.exit(f"finding without sources: {f.get('headline')}")
        if f.get("impact") not in ("positive", "negative", "neutral"):
            sys.exit(f"finding impact must be positive, negative or neutral: {f.get('headline')}")
    notes = load("research.json", [])
    note["id"] = f"R{len(notes) + 1:04d}"
    note["ts"] = now_iso()
    notes.append(note)
    save("research.json", notes)
    print(note["id"])


if __name__ == "__main__":
    main()
