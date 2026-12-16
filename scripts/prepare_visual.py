"""Download the attributed ContextRico-DP archive and corrected labels."""
import hashlib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data/raw"
FILES = {
    "ContextRico-DP.zip": "b86ab8780d325c320d078bad90603757",
    "groundtrue.json": "73ca3644c308864eea9dc63ca87e200f",
}

if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        dest = ROOT / name
        if not dest.exists() or hashlib.md5(dest.read_bytes()).hexdigest() != expected:
            urllib.request.urlretrieve(
                "https://zenodo.org/records/15036779/files/" + name + "?download=1", dest)
        if hashlib.md5(dest.read_bytes()).hexdigest() != expected:
            raise SystemExit("Checksum mismatch: " + name)
        print("Verified", dest)
