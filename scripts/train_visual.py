"""Train a whole-screen multilabel visual classifier on ContextRico-DP."""
import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cv2
import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                             precision_recall_fscore_support)
from sklearn.model_selection import GroupShuffleSplit
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from vision import VISUAL_LABELS, screen_vector

ROOT = Path(__file__).resolve().parents[1]


def dhash(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    a = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    return int.from_bytes(np.packbits(a[:, 1:] > a[:, :-1]).tobytes(), "big")


def duplicate_groups(hashes):
    parent = list(range(len(hashes)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(hashes):
        for j in range(i):
            if (a ^ hashes[j]).bit_count() <= 4:
                parent[root(i)] = root(j)
    return np.array([root(i) for i in range(len(hashes))])


def evaluate(y, p, thresholds, names):
    pred = p >= thresholds
    precision, recall, f1, _ = precision_recall_fscore_support(y, pred, average=None, zero_division=0)
    return {"exact_match_accuracy": float(accuracy_score(y, pred)),
            "macro_precision": float(np.mean(precision)), "macro_recall": float(np.mean(recall)),
            "macro_f1": float(np.mean(f1)), "per_class": {
                n: {"precision": float(precision[i]), "recall": float(recall[i]),
                    "f1": float(f1[i]), "confusion_matrix": confusion_matrix(y[:, i], pred[:, i], labels=[0, 1]).tolist()}
                for i, n in enumerate(names)}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--out", type=Path, default=ROOT / "models")
    parser.add_argument("--allow-custom-data", action="store_true")
    parser.add_argument("--labels", type=Path, help="JSON mapping catalog categories to annotation label arrays")
    args = parser.parse_args()
    archive = args.data / "ContextRico-DP.zip"
    annotations = args.data / "groundtrue.json"
    for path, md5 in [(archive, "b86ab8780d325c320d078bad90603757"),
                      (annotations, "73ca3644c308864eea9dc63ca87e200f")]:
        if not args.allow_custom_data and hashlib.md5(path.read_bytes()).hexdigest() != md5:
            raise SystemExit("Unexpected dataset checksum: " + str(path))
    labels = json.loads(annotations.read_text(encoding="utf-8"))
    mapping = VISUAL_LABELS
    if args.labels:
        if not args.allow_custom_data:
            raise SystemExit("Custom label mappings require --allow-custom-data.")
        from catalog import CATALOG
        mapping = {k: set(v) for k, v in json.loads(args.labels.read_text(encoding="utf-8")).items()}
        if not mapping or not set(mapping).issubset(CATALOG):
            raise SystemExit("Visual categories must be registered in the catalog.")
    names = list(mapping)
    features, targets, hashes = [], [], []
    with zipfile.ZipFile(archive) as z:
        for entry in sorted(z.namelist()):
            name = Path(entry).name
            if name not in labels:
                continue
            image = cv2.imdecode(np.frombuffer(z.read(entry), np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                continue
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            features.append(screen_vector(rgb))
            targets.append([int(bool(set(labels[name]["labels"]) & mapping[n])) for n in names])
            hashes.append(dhash(rgb))
    x, y, groups = np.array(features), np.array(targets), duplicate_groups(hashes)
    trainval, test = next(GroupShuffleSplit(1, test_size=.2, random_state=42).split(x, y, groups))
    a, b = next(GroupShuffleSplit(1, test_size=.25, random_state=43).split(
        x[trainval], y[trainval], groups[trainval]))
    train, val = trainval[a], trainval[b]
    def make_model(c):
        return make_pipeline(StandardScaler(), OneVsRestClassifier(LogisticRegression(
            C=c, class_weight="balanced", max_iter=1000, solver="liblinear", random_state=42)))
    scores, models = {}, {}
    for c in [.01, .1]:
        model = make_model(c)
        model.fit(x[train], y[train])
        models[c] = model
        scores[c] = evaluate(y[val], model.predict_proba(x[val]), np.full(len(names), .65), names)
    selected = max(scores, key=lambda c: scores[c]["macro_f1"])
    model = models[selected]
    probs = model.predict_proba(x[val])
    thresholds = []
    for i in range(len(names)):
        choices = []
        for t in np.arange(.55, .96, .05):
            p, r, f, _ = precision_recall_fscore_support(
                y[val, i], probs[:, i] >= t, average="binary", zero_division=0)
            if p >= .65 and (probs[:, i] >= t).sum() >= 5:
                choices.append((f, float(t)))
        thresholds.append(max(choices)[1] if choices else 1.01)
    # Keep the validation-selected model fixed so thresholds remain comparable.
    report = {"source": "https://doi.org/10.5281/zenodo.15036779", "seed": 42,
              "split": "grouped by near-duplicate dHash; app identity unavailable",
              "counts": {"train": len(train), "validation": len(val), "test": len(test)},
              "selected_C": selected, "thresholds": dict(zip(names, thresholds)),
              "validation_candidates": {str(k): v for k, v in scores.items()},
              "test": evaluate(y[test], model.predict_proba(x[test]), np.array(thresholds), names)}
    args.out.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "names": names, "thresholds": thresholds},
                args.out / "visual_model.joblib", compress=3)
    (args.out / "visual_metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
