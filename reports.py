"""Shared report metadata and an opt-in, local SQLite history."""
import copy
from contextlib import contextmanager
import json
import os
import sqlite3
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("DARK_PATTERN_DB", ROOT / "instance" / "history.sqlite3"))
_cache = {}
_lock = threading.Lock()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def summarize(report):
    findings = report.get("findings", [])
    observations = list(report.get("observations", []))
    observations.extend(o for page in report.get("pages", [])
                        for o in page.get("observations", []))
    levels = Counter("Medium" if f.get("severity") == "Moderate" else f.get("severity", "Medium")
                     for f in findings)
    categories = Counter(f["category"] for f in findings)
    pages = report.get("pages", [])
    scan_type = report.get("scan_type")
    crawl = report.get("crawl", {})
    visible_text = sum(int(p.get("text_chars", 0) or 0) for p in pages)
    has_inspected_content = bool(pages) and any(int(p.get("model_candidate_count", 0) or 0) > 0 for p in pages)
    if scan_type == "QR":
        outcome = "QR code decoded" if report.get("qr_codes") else "No QR code detected"
    elif findings:
        outcome = "Dark Patterns Detected"
    elif report.get("errors") and not has_inspected_content:
        outcome = "Inconclusive"
    elif scan_type == "Website" and has_inspected_content:
        outcome = "No Dark Patterns Detected"
    elif scan_type == "Screenshot" and report.get("text_lines", 0) > 0:
        outcome = "No Dark Patterns Detected"
    else:
        outcome = "Inconclusive"
    risk = ("High" if levels["High"] else "Medium" if levels["Medium"] else
            "Low" if levels["Low"] else "Signals to review" if observations or findings else outcome)
    report["overview"] = {"risk": risk, "findings": len(findings), "categories": dict(categories),
                          "observations": len(observations),
                          "severity": {k: levels[k] for k in ("High", "Medium", "Low")},
                          "outcome": outcome,
                          "pages_inspected": crawl.get("pages_scanned", len(pages)),
                          "coverage_complete": not (crawl.get("page_limit_reached") or crawl.get("time_limit_reached") or report.get("inaccessible"))}
    return report


def remember(report, scan_type):
    report["scan_type"] = scan_type
    report["scan_date"] = utc_now()
    report["report_id"] = uuid.uuid4().hex
    summarize(report)
    with _lock:
        now = time.monotonic()
        for key in list(_cache):
            if now - _cache[key][0] > 1800:
                del _cache[key]
        if len(_cache) >= 40:
            del _cache[min(_cache, key=lambda k: _cache[k][0])]
        _cache[report["report_id"]] = (now, copy.deepcopy(report))
    return report


def cached(report_id):
    with _lock:
        entry = _cache.get(report_id)
        return copy.deepcopy(entry[1]) if entry and time.monotonic() - entry[0] <= 1800 else None


@contextmanager
def _connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=5)
    conn.execute("CREATE TABLE IF NOT EXISTS scans (id TEXT PRIMARY KEY, kind TEXT NOT NULL, date TEXT NOT NULL, risk TEXT NOT NULL, report TEXT NOT NULL)")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def save(report_id):
    report = cached(report_id)
    if not report:
        return False
    # Never persist screenshots or decoded QR payloads.
    for page in report.get("pages", []):
        page.pop("image", None)
    report.pop("image", None)
    report["qr_codes"] = []
    with _connect() as conn:
        conn.execute("INSERT OR REPLACE INTO scans VALUES (?, ?, ?, ?, ?)",
                     (report_id, report["scan_type"], report["scan_date"], report["overview"]["risk"],
                      json.dumps(report, ensure_ascii=False)))
    return True


def list_history():
    with _connect() as conn:
        return [dict(zip(("id", "scan_type", "scan_date", "risk"), row)) for row in
                conn.execute("SELECT id, kind, date, risk FROM scans ORDER BY date DESC LIMIT 200")]


def get_history(report_id):
    with _connect() as conn:
        row = conn.execute("SELECT report FROM scans WHERE id = ?", (report_id,)).fetchone()
        return json.loads(row[0]) if row else None


def delete_history(report_id):
    with _connect() as conn:
        return conn.execute("DELETE FROM scans WHERE id = ?", (report_id,)).rowcount > 0

