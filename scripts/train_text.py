"""Train on the published e-commerce annotations; split by page before fitting."""
import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, precision_recall_fscore_support
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA256 = "bd7bc7d93f5bf08591b10886d7aa3a7ba8ac266f5ce8206c00cd4daf7868508a"
CLASSES = {"Not Dark Pattern", "Scarcity", "Social Proof", "Urgency", "Misdirection"}
SEED = 42


def make_pipeline(estimator):
    return Pipeline([
        ("features", FeatureUnion([
            ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=2)),
            ("characters", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5),
                                          min_df=2, sublinear_tf=True)),
        ])),
        ("classifier", estimator),
    ])


def metrics(y, pred, labels):
    p, r, f, _ = precision_recall_fscore_support(
        y, pred, labels=labels, average="macro", zero_division=0)
    return {"accuracy": float(accuracy_score(y, pred)), "macro_precision": float(p),
            "macro_recall": float(r), "macro_f1": float(f),
            "labels": labels, "confusion_matrix": confusion_matrix(y, pred, labels=labels).tolist()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=ROOT / "data/ecommerce.tsv")
    parser.add_argument("--out", type=Path, default=ROOT / "models")
    parser.add_argument("--allow-custom-data", action="store_true")
    parser.add_argument("--classes", help="Comma-separated labels for a reviewed custom TSV")
    args = parser.parse_args()
    data_hash = hashlib.sha256(args.data.read_bytes()).hexdigest()
    if data_hash != SOURCE_SHA256 and not args.allow_custom_data:
        raise SystemExit("Dataset checksum differs from the documented release.")
    classes = set(args.classes.split(",")) if args.classes else CLASSES
    if args.classes and not args.allow_custom_data:
        raise SystemExit("Custom classes require --allow-custom-data.")
    with args.data.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    # Remove repeated text globally before grouping to avoid duplicate leakage.
    seen = {}
    for row in rows:
        key = re.sub(r"\s+", " ", row["text"]).strip().casefold()
        if key and row["Pattern Category"] in classes:
            seen.setdefault(key, []).append(row)
    clean = [v[0] for v in seen.values()
             if len({r["Pattern Category"] for r in v}) == 1]
    x = np.array([r["text"] for r in clean], dtype=object)
    y = np.array([r["Pattern Category"] for r in clean])
    groups = np.array([r["page_id"] for r in clean])
    trainval, test = next(StratifiedGroupKFold(5, shuffle=True, random_state=SEED).split(x, y, groups))
    a, b = next(StratifiedGroupKFold(4, shuffle=True, random_state=SEED).split(
        x[trainval], y[trainval], groups[trainval]))
    train, val = trainval[a], trainval[b]
    assert not (set(groups[train]) & set(groups[val]) or set(groups[trainval]) & set(groups[test]))
    candidates = {
        "logistic_regression": make_pipeline(LogisticRegression(
            max_iter=2000, class_weight="balanced", random_state=SEED)),
        "linear_svm": make_pipeline(LinearSVC(class_weight="balanced", random_state=SEED)),
    }
    labels = sorted(set(y.tolist()))
    scores = {}
    for name, model in candidates.items():
        model.fit(x[train].tolist(), y[train])
        scores[name] = metrics(y[val], model.predict(x[val].tolist()), labels)
    selected = max(scores, key=lambda name: scores[name]["macro_f1"])
    model = candidates[selected]
    if selected == "linear_svm":
        folds = list(StratifiedGroupKFold(3, shuffle=True, random_state=SEED).split(
            x[trainval], y[trainval], groups[trainval]))
        model = CalibratedClassifierCV(model, cv=folds, method="sigmoid")
    model.fit(x[trainval].tolist(), y[trainval])
    test_scores = metrics(y[test], model.predict(x[test].tolist()), labels)
    args.out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, args.out / "text_model.joblib", compress=3)
    report = {"selected": selected, "selection_metric": "validation macro F1",
              "dataset_sha256": data_hash, "seed": SEED,
              "split": "page_id grouped stratified folds; exact text deduplicated",
              "counts": {"train": len(train), "validation": len(val), "test": len(test)},
              "validation": scores, "test": test_scores,
              "excluded_categories": sorted({r["Pattern Category"] for r in rows} - classes)}
    (args.out / "text_metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
