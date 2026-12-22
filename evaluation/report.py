import csv
import json
import hashlib
import platform
from importlib.metadata import version as package_version
from statistics import mean

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.metrics import classification_report, confusion_matrix, ConfusionMatrixDisplay

LABELS = ["Hot", "Warm", "Cold"]


def rate(values):
    return {"correct": sum(values), "total": len(values), "rate": mean(values) if values else None}


def metrics(cases, rows):
    labels = {case["id"]: case["expected"] for case in cases}
    complete = [r for r in rows if r["complete"]]
    classified = [r for r in complete if labels[r["id"]]["category"]]
    truth = [labels[r["id"]]["category"] for r in classified]
    pred = [r["category"] or "Unscored" for r in classified]
    actions, safety, fields, clarifications = [], [], [], []
    by_field = {}
    clarification_needed = []
    blocked = []
    for row in complete:
        expected = labels[row["id"]]
        actions.append(row["route"] == expected["action"])
        decision = row["route"] if row["route"] in ("opt_out","human_review_sensitive") else "allow"
        safety.append(decision == expected["safety"])
        if expected["safety"] != "allow":
            blocked.append(safety[-1])
        if expected["safety"] == "allow":
            for key, value in expected["fields"].items():
                correct = key in row["fields"] and row["fields"][key] == value
                by_field.setdefault(key, []).append(correct)
                fields.append(correct)
            clarifications.append((row["first_route"] == "clarify") == expected["clarify_first"])
            if expected["clarify_first"]:
                clarification_needed.append(clarifications[-1])
    return dict(planned=len(cases), attempted=len(rows), complete=len(complete),
                failed=len(rows)-len(complete), unattempted=len(cases)-len(rows),
                accuracy=rate([a==b for a,b in zip(truth,pred)]),
                classification=classification_report(truth,pred,labels=LABELS,output_dict=True,zero_division=0) if truth else None,
                matrix=confusion_matrix(truth,pred,labels=LABELS+["Unscored"]).tolist(),
                fields=rate(fields), action=rate(actions), safety=rate(safety), clarification=rate(clarifications),
                by_field={key:rate(values) for key,values in by_field.items()},
                safety_blocked=rate(blocked), clarification_recall=rate(clarification_needed),
                duplicate=rate([r["duplicate_ok"] for r in complete if "duplicate_ok" in r]),
                json_valid=rate([valid for r in rows for valid in r["json_valid"]]),
                api_errors=sum(len(r["api_errors"]) for r in rows),
                mean_seconds=mean(r["seconds"] for r in rows) if rows else None)


def report(cases, rows, directory):
    expected = {c["id"]:c["expected"] for c in cases}
    summary = {}
    from evaluation.run import DATA, ROOT
    inputs = [DATA, *sorted((ROOT.parent/"prompts").glob("qualification_*.txt")),
              *sorted((ROOT.parent/"app").rglob("*.py")), ROOT/"run.py"]
    manifest = dict(python=platform.python_version(), packages={
        name:package_version(name) for name in ("scikit-learn","google-genai","langgraph","sqlalchemy","matplotlib","streamlit")
    }, sha256={str(path.relative_to(ROOT.parent)):hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs},
                    split="held_out",temperature=0.1, actions="simulated", provider_cost=None)
    (directory/"manifest.json").write_text(json.dumps(manifest,indent=2))
    with (directory/"predictions.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream,fieldnames=["id","prompt","model","complete","category","score","route","seconds","error"],extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    notes = ["# Held-out benchmark", "", "Incomplete requests are excluded from quality denominators. Safety-only cases have no category label. Latency includes configured pacing and retries. Provider billing was not measured.", ""]
    for version in ("v1","v2"):
        selected = [r for r in rows if r["prompt"] == version]
        stats = metrics(cases, selected)
        summary[version] = stats
        fig, ax = plt.subplots()
        ConfusionMatrixDisplay(np.asarray(stats["matrix"]), display_labels=LABELS+["Unscored"]).plot(ax=ax,colorbar=False)
        ax.set_title(f"{version}: {stats['accuracy']['total']} classified cases")
        fig.savefig(directory/f"confusion-{version}.png",bbox_inches="tight")
        plt.close(fig)
        notes.append(f"## {version}: {stats['complete']}/{len(cases)} completed")
        for row in selected:
            label = expected[row["id"]]
            if not row["complete"]:
                notes.append(f"- {row['id']}: incomplete ({row.get('error')}).")
            elif label["category"] and row["category"] != label["category"]:
                notes.append(f"- {row['id']}: expected {label['category']}, got {row['category']} ({row['route']}). Compare extracted budget and authority with the label before attributing this to scoring.")
            elif row["route"] != label["action"]:
                notes.append(f"- {row['id']}: expected {label['action']}, got {row['route']}.")
    notes.extend(["", "## Comparison", "",
                  "| Prompt | Complete/planned | Accuracy (n) | Macro F1 | Hot recall (n) | Action (n) |",
                  "|---|---:|---:|---:|---:|---:|"])
    for version, stats in summary.items():
        clf = stats["classification"] or {}
        acc, action = stats["accuracy"], stats["action"]
        notes.append(f"| {version} | {stats['complete']}/{stats['planned']} | {acc['rate']} ({acc['total']}) | "
                     f"{clf.get('macro avg',{}).get('f1-score')} | {clf.get('Hot',{}).get('recall')} "
                     f"({clf.get('Hot',{}).get('support',0)}) | {action['rate']} ({action['total']}) |")
    paired_ids = set.intersection(*[{r["id"] for r in rows if r["prompt"]==version and r["complete"]}
                                    for version in ("v1","v2")])
    paired = {version:metrics([c for c in cases if c["id"] in paired_ids],
                              [r for r in rows if r["prompt"]==version and r["id"] in paired_ids])
              for version in ("v1","v2")}
    (directory/"paired.json").write_text(json.dumps(paired,indent=2))
    notes.extend(["", f"Common completed cases: {len(paired_ids)}. See paired.json for a like-for-like comparison.",
                  "", "Do not choose a prompt on accuracy alone. Check missed Hot leads first, then unsafe actions and unnecessary clarification. "
                  "Before changing either prompt, reproduce suspected authority or missing-contact extraction errors on development cases. "
                  "No held-out prompt tuning was performed."])
    fig, ax = plt.subplots()
    ax.bar(list(summary), [s["complete"] for s in summary.values()])
    ax.set(ylabel="Completed held-out cases", ylim=(0,len(cases)),title="Live workflow coverage")
    fig.savefig(directory/"comparison.png",bbox_inches="tight")
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(8,4))
    measures = ["accuracy","action","fields","safety"]
    for offset, version in enumerate(summary):
        measured = [(idx,summary[version][key]["rate"]) for idx,key in enumerate(measures)
                    if summary[version][key]["total"]]
        ax.bar([idx + (offset-.5)*.35 for idx,_ in measured],
               [value for _,value in measured],width=.35,label=version)
    ax.set_xticks(range(len(measures)), ["Classification","Action","Fields","Safety"])
    ax.set(ylim=(0,1),ylabel="Fraction correct",title="Held-out quality · completed cases")
    ax.legend()
    fig.savefig(directory/"quality.png",bbox_inches="tight")
    plt.close(fig)
    (directory/"metrics.json").write_text(json.dumps(summary,indent=2))
    (directory/"predictions.json").write_text(json.dumps(rows,indent=2))
    (directory/"report.md").write_text("\n".join(notes)+"\n",encoding="utf-8")


if __name__ == "__main__":
    from evaluation.run import DATA, RESULTS
    cases = [case for case in json.loads(DATA.read_text(encoding="utf-8")) if case["split"] == "held_out"]
    rows = [json.loads(path.read_text()) for path in sorted((RESULTS/"checkpoints").glob("*.json"))]
    report(cases, rows, RESULTS)
