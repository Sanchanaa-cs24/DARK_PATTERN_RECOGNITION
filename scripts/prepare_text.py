"""Restore the exact published text dataset and its repository license."""
import hashlib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data"
COMMIT = "85ea9df31928d5ad6ea0b106316b441c201adbbe"
BASE = "https://raw.githubusercontent.com/yamanalab/ec-darkpattern/" + COMMIT + "/"
SHA256 = "bd7bc7d93f5bf08591b10886d7aa3a7ba8ac266f5ce8206c00cd4daf7868508a"

if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    data = urllib.request.urlopen(BASE + "dataset/dataset.tsv", timeout=60).read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit("Dataset checksum mismatch.")
    (ROOT / "ecommerce.tsv").write_bytes(data)
    (ROOT / "LICENSE-ec-darkpattern.txt").write_bytes(
        urllib.request.urlopen(BASE + "LICENSE", timeout=60).read())
    print("Verified", ROOT / "ecommerce.tsv")
