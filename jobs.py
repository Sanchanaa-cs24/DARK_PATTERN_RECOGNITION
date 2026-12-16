"""Bounded in-process jobs for long-running local browser scans."""
import threading
import time
import uuid
import logging
from concurrent.futures import ThreadPoolExecutor

from reports import remember
from url_security import BrowserUnavailable, UnsafeURL

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="website-scan")
scan_slot = threading.BoundedSemaphore(1)
_lock = threading.Lock()
_jobs = {}
logger = logging.getLogger(__name__)


class ScanIncompleteError(RuntimeError):
    """A public page could not be inspected; message is safe to show to users."""


def start(url, scan):
    with _lock:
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
        _jobs[key] = {"status": "queued", "stage": "Queued", "created": now}
    def progress(stage, **details):
        with _lock:
            _jobs[key].update(status="running", stage=stage, **details)
    def run():
        try:
            result = scan(url, progress)
            if not result.get("pages"):
                details = result.get("errors") or ["No page could be inspected."]
                raise ScanIncompleteError(" ".join(details))
            report = remember(result, "Website")
            with _lock:
                _jobs[key].update(status="complete", stage="Report ready", report=report)
        except (UnsafeURL, BrowserUnavailable) as exc:
            logger.warning("Website scan rejected or browser unavailable: %s", exc)
            with _lock:
                _jobs[key].update(status="failed", stage="Scan stopped", error=str(exc))
        except ScanIncompleteError as exc:
            logger.warning("Website scan could not inspect its start page: %s", exc)
            with _lock:
                _jobs[key].update(status="failed", stage="Scan stopped", error=str(exc))
        except Exception:
            # Browser and networking errors can contain machine paths or internal details.
            logger.exception("Website scan failed")
            with _lock:
                _jobs[key].update(status="failed", stage="Scan stopped",
                                  error="The browser scan could not complete. Check server logs for the failure stage, browser installation, or public URL access.")
        finally:
            scan_slot.release()
    _pool.submit(run)
    return key


def get(key):
    with _lock:
        job = _jobs.get(key)
        return {k: v for k, v in job.items() if k != "created"} if job else None
