"""Bounded in-process jobs for long-running local browser scans."""
import threading
import time
import uuid
import logging
import json
from concurrent.futures import ThreadPoolExecutor

from reports import remember
from url_security import BrowserUnavailable, UnsafeURL

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="website-scan")
scan_slot = threading.BoundedSemaphore(1)
_lock = threading.Lock()
_changed = threading.Condition(_lock)
_jobs = {}
logger = logging.getLogger(__name__)


class ScanIncompleteError(RuntimeError):
    """A public page could not be inspected; message is safe to show to users."""


class ScanInputError(ValueError):
    """Invalid user-supplied input with a safe message for the UI."""


def _publish(key, **updates):
    with _changed:
        job = _jobs.get(key)
        if not job:
            return
        job.update(updates)
        job["version"] = job.get("version", 0) + 1
        job["elapsed_seconds"] = round(time.monotonic() - job["created"], 1)
        _changed.notify_all()


def start_task(task, kind, require_pages=False):
    with _changed:
        now = time.monotonic()
        for key in list(_jobs):
            if _jobs[key]["status"] in {"complete", "failed"} and now - _jobs[key]["created"] > 1800:
                del _jobs[key]
        if any(j["status"] in {"queued", "running"} for j in _jobs.values()) or not scan_slot.acquire(blocking=False):
            return None
        if len(_jobs) >= 20:
            finished = [k for k, j in _jobs.items() if j["status"] in {"complete", "failed"}]
            if finished:
                del _jobs[min(finished, key=lambda k: _jobs[k]["created"])]
        key = uuid.uuid4().hex
        _jobs[key] = {"status": "queued", "stage": "Queued", "created": now,
                      "version": 0, "elapsed_seconds": 0.0}
    def progress(stage, **details):
        _publish(key, status="running", stage=stage, **details)
    def run():
        try:
            result = task(progress)
            if require_pages and not result.get("pages"):
                details = result.get("errors") or ["No page could be inspected."]
                raise ScanIncompleteError(" ".join(details))
            report = remember(result, kind)
            _publish(key, status="complete", stage="Report ready", report=report)
        except ScanInputError as exc:
            _publish(key, status="failed", stage="Scan stopped", error=str(exc))
        except (UnsafeURL, BrowserUnavailable) as exc:
            logger.warning("Website scan rejected or browser unavailable: %s", exc)
            _publish(key, status="failed", stage="Scan stopped", error=str(exc))
        except ScanIncompleteError as exc:
            logger.warning("Website scan could not inspect its start page: %s", exc)
            _publish(key, status="failed", stage="Scan stopped", error=str(exc))
        except Exception:
            # Browser and networking errors can contain machine paths or internal details.
            logger.exception("Background %s analysis failed", kind.lower())
            _publish(key, status="failed", stage="Scan stopped",
                     error="The browser scan could not complete. Check server logs for the failure stage, browser installation, or public URL access." if require_pages else "Image analysis could not complete. Check the server logs and try another image.")
        finally:
            scan_slot.release()
    _pool.submit(run)
    return key


def start(url, scan):
    return start_task(lambda progress: scan(url, progress), "Website", require_pages=True)


def events(key, after=0, heartbeat=15):
    cursor = max(0, int(after))
    yield "retry: 2000\n: connected\n\n"
    while True:
        with _changed:
            job = _jobs.get(key)
            if not job:
                return
            if job.get("version", 0) <= cursor:
                _changed.wait(timeout=heartbeat)
                job = _jobs.get(key)
            if not job:
                return
            version = job.get("version", 0)
            if version <= cursor:
                payload = None
                terminal = False
            else:
                cursor = version
                payload = {k: v for k, v in job.items() if k != "created"}
                terminal = job["status"] in {"complete", "failed"}
        if payload is None:
            yield ": keepalive\n\n"
            continue
        yield f"id: {cursor}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"
        if terminal:
            return


def get(key):
    with _lock:
        job = _jobs.get(key)
        if not job:
            return None
        result = {k: v for k, v in job.items() if k != "created"}
        result["elapsed_seconds"] = round(time.monotonic() - job["created"], 1)
        return result

