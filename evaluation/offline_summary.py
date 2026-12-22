"""Rebuild partial analytics without altering checkpoints or prior outputs."""
import json
from evaluation.run import DATA, RESULTS
from evaluation.report import report


def main():
    cases = [case for case in json.loads(DATA.read_text(encoding="utf-8")) if case["split"] == "held_out"]
    rows = [json.loads(path.read_text()) for path in sorted((RESULTS/"checkpoints").glob("*.json"))]
    partial = RESULTS/"partial"
    partial.mkdir(exist_ok=True)
    report(cases, rows, partial)
    path = partial/"report.md"
    path.write_text("# Preliminary results (partial coverage)\n\n"+path.read_text(encoding="utf-8"), encoding="utf-8")


if __name__ == "__main__":
    main()
