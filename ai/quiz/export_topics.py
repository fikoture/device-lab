"""Refresh topics.json from the StartOver lesson tracker (00_program/takip.csv).

Usage:  python3 export_topics.py /path/to/StartOver/00_program/takip.csv
Only topics already taught ("goruldu" or "kapi_gecti") go into the quiz, so a question never uses a tool
that was not taught yet.
"""
import csv
import json
import os
import sys

# Topics whose tracker name lists more than was actually taught. The quiz must stay inside this note.
LIMITS = {
    "S07": "arrow function + map ONLY. filter and reduce are NOT taught yet.",
    "T20": "sum, min, max on lists. default= is NOT taught.",
    "K09": "list comprehension with optional if. Dict/set comprehension NOT taught.",
}
CONCEPT_ONLY = {"S13", "S14"}  # async/await and import/export do not fit a one-file runnable exercise
LANG = {"A": "python", "A3": "python", "S": "ts", "P": "concept", "B": "concept", "E": "concept", "F": "concept"}

def main(path: str) -> None:
    out = []
    for r in csv.DictReader(open(path, encoding="utf-8")):
        if r["durum"] not in ("goruldu", "kapi_gecti"):
            continue
        out.append({"id": r["id"], "name": r["ad"], "line": r["hat"], "lang": "concept" if r["id"] in CONCEPT_ONLY else LANG.get(r["hat"], "concept"),
                    "status": r["durum"], "limit": LIMITS.get(r["id"], ""),
                    "last_ok": r.get("son_dogru", ""), "reps": int(r.get("tekrar_no") or 0)})
    dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "topics.json")
    json.dump(out, open(dest, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{len(out)} topics -> {dest}")

if __name__ == "__main__":
    main(sys.argv[1])
