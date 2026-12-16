"""Evaluate saved artifacts on the original held-out splits without fitting."""
import argparse
import csv
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cv2
import joblib
import numpy as np
from sklearn.metrics import (accuracy_score, confusion_matrix, log_loss,
                             precision_recall_fscore_support)
from sklearn.model_selection import GroupShuffleSplit, StratifiedGroupKFold
from scripts.train_text import CLASSES
from scripts.train_visual import dhash, duplicate_groups, evaluate
from vision import VISUAL_LABELS, screen_vector


def text_test():
    with (ROOT / "data/ecommerce.tsv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    seen = {}
    for row in rows:
        key = re.sub(r"\s+", " ", row["text"]).strip().casefold()
        if key and row["Pattern Category"] in CLASSES:
            seen.setdefault(key, []).append(row)
    clean = [v[0] for v in seen.values() if len({r["Pattern Category"] for r in v}) == 1]
    x = np.array([r["text"] for r in clean], dtype=object)
    y = np.array([r["Pattern Category"] for r in clean])
    groups = np.array([r["page_id"] for r in clean])
    _, test = next(StratifiedGroupKFold(5, shuffle=True, random_state=42).split(x, y, groups))
    model = joblib.load(ROOT / "models/text_model.joblib")
    p = model.predict_proba(x[test].tolist())
    labels = list(model.classes_)
    pred = np.array(labels)[p.argmax(axis=1)]
    precision, recall, f1, _ = precision_recall_fscore_support(y[test], pred, labels=labels, zero_division=0)
    onehot = np.array([[int(t == c) for c in labels] for t in y[test]])
    return {"count": len(test), "accuracy": accuracy_score(y[test], pred),
            "log_loss": log_loss(y[test], p, labels=labels),
            "multiclass_brier": np.mean(np.sum((p-onehot)**2, axis=1)),
            "confusion_matrix": confusion_matrix(y[test], pred, labels=labels).tolist(),
            "per_class": {str(c): {"precision": precision[i], "recall": recall[i], "f1": f1[i]}
                          for i, c in enumerate(labels)}}


def visual_test(folder):
    labels = json.loads((folder / "groundtrue.json").read_text(encoding="utf-8"))
    x, y, hashes = [], [], []
    names = list(VISUAL_LABELS)
    with zipfile.ZipFile(folder / "ContextRico-DP.zip") as z:
        for entry in sorted(z.namelist()):
            name = Path(entry).name
            if name not in labels:
                continue
            bgr = cv2.imdecode(np.frombuffer(z.read(entry), np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                continue
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            x.append(screen_vector(rgb))
            y.append([int(bool(set(labels[name]["labels"]) & VISUAL_LABELS[n])) for n in names])
            hashes.append(dhash(rgb))
    x, y, groups = np.array(x), np.array(y), duplicate_groups(hashes)
    _, test = next(GroupShuffleSplit(1, test_size=.2, random_state=42).split(x, y, groups))
    saved = joblib.load(ROOT / "models/visual_model.joblib")
    return evaluate(y[test], saved["model"].predict_proba(x[test]), np.array(saved["thresholds"]), names)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--visual-data", type=Path, help="Folder containing the original visual archive and labels")
    parser.add_argument("--output", type=Path, help="Write evaluation JSON to this path")
    args = parser.parse_args()
    result = {"text": text_test()}
    if args.visual_data:
        result["visual"] = visual_test(args.visual_data)
    output = json.dumps(result, indent=2, default=lambda x: float(x))
    if args.output:
        args.output.write_text(output, encoding="utf-8")
        print("Wrote", args.output)
    else:
        print(output)
