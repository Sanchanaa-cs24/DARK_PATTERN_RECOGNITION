"""Record artifact hashes and runtime versions without training."""
import hashlib
import json
from importlib.metadata import version
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
manifest = {
    "schema_version": 1,
    "manifest_created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "runtime": {name: version(name) for name in ("scikit-learn", "numpy", "opencv-python-headless", "playwright")},
    "artifacts": {name: hashlib.sha256((MODELS / name).read_bytes()).hexdigest()
                  for name in ("text_model.joblib", "visual_model.joblib")},
    "training_reports": ["text_metrics.json", "visual_metrics.json"],
}
(MODELS / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print("Wrote", MODELS / "manifest.json")
