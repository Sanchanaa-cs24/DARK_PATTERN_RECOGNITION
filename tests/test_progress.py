import json
import io
import time
import uuid

import jobs
from PIL import Image


def test_job_events_send_current_and_terminal_progress():
    key = "test-" + uuid.uuid4().hex
    with jobs._changed:
        jobs._jobs[key] = {
            "status": "running", "stage": "Extracting text", "created": time.monotonic(),
            "version": 1, "elapsed_seconds": 0.1, "pages_scanned": 1,
        }
    stream = jobs.events(key, after=0, heartbeat=0.01)
    assert next(stream).startswith("retry:")
    first = next(stream)
    assert first.startswith("id: 1\n")
    assert json.loads(first.split("data: ", 1)[1]) == {
        "status": "running", "stage": "Extracting text", "version": 1,
        "elapsed_seconds": 0.1, "pages_scanned": 1,
    }
    with jobs._changed:
        jobs._jobs[key].update(status="complete", stage="Report ready", version=2,
                               report={"findings": []})
        jobs._changed.notify_all()
    final = next(stream)
    assert final.startswith("id: 2\n")
    assert '"status":"complete"' in final
    stream.close()
    with jobs._changed:
        jobs._jobs.pop(key, None)


def test_screenshot_scan_endpoint_queues_async_analysis(monkeypatch):
    import app

    queued = {}

    def start_task(task, kind):
        queued["task"] = task
        queued["kind"] = kind
        return "job-test"

    monkeypatch.setattr(app.jobs, "start_task", start_task)
    image = Image.new("RGB", (32, 32), "white")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    response = app.app.test_client().post(
        "/api/screenshot/scan",
        data={"image": (io.BytesIO(stream.getvalue()), "sample.png")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 202
    assert response.json["job_id"] == "job-test"
    assert queued["kind"] == "Screenshot"


def test_sse_endpoint_allows_cross_origin_reconnect_header(monkeypatch):
    import app

    origin = "https://scanner.example"
    monkeypatch.setattr(app, "CORS_ORIGINS", {origin})
    monkeypatch.setattr(app.jobs, "get", lambda _key: {"status": "running"})
    monkeypatch.setattr(app.jobs, "events", lambda _key, _last_id: iter(["retry: 2000\n\n"]))
    response = app.app.test_client().get(
        "/api/jobs/job-test/events",
        headers={"Origin": origin, "Last-Event-ID": "2"},
    )
    assert response.status_code == 200
    assert response.mimetype == "text/event-stream"
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert "Last-Event-ID" in response.headers["Access-Control-Allow-Headers"]


