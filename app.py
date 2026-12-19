import io
import logging
import os
import subprocess
from pathlib import Path

import joblib
import numpy as np
from flask import Flask, Request, Response, jsonify, render_template, request, stream_with_context
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import RequestEntityTooLarge

from catalog import public_catalog
from detector import analyze
import jobs
import reports
from url_security import UnsafeURL, destination_preview, parse_url
from website import scan_website
from vision import ocr_image, ocr_lines, prepare_image, qr_values

ROOT = Path(__file__).resolve().parent
logging.basicConfig(level=os.environ.get("DARK_PATTERN_LOG_LEVEL", "INFO").upper())
Image.MAX_IMAGE_PIXELS = 20_000_000
app = Flask(__name__)
class MemoryUploadRequest(Request):
    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        return io.BytesIO()


app.request_class = MemoryUploadRequest
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
trusted_hosts = os.environ.get("TRUSTED_HOSTS", "")
app.config["TRUSTED_HOSTS"] = [host.strip() for host in trusted_hosts.split(",") if host.strip()] or None
app.json.sort_keys = False
slots = jobs.scan_slot
model = joblib.load(ROOT / "models/text_model.joblib")
visual_model = joblib.load(ROOT / "models/visual_model.joblib")
CORS_ORIGINS = {origin.strip().rstrip("/") for origin in os.environ.get("CORS_ORIGINS", "").split(",") if origin.strip()}


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/catalog")
def catalog():
    return jsonify(public_catalog())


@app.get("/api/health")
def health():
    return jsonify(status="ready", model="local text and visual classifiers", ocr="local English",
                   website_scanner="Playwright Chromium")


@app.before_request
def same_origin_writes():
    if request.method == "OPTIONS":
        return "", 204
    origin = request.headers.get("Origin", "").rstrip("/")
    if request.method in {"POST", "DELETE", "PUT", "PATCH"}:
        if origin and origin != request.host_url.rstrip("/") and origin not in CORS_ORIGINS:
            return jsonify(error="Cross-origin requests are not allowed."), 403


@app.after_request
def cors_headers(response):
    origin = request.headers.get("Origin", "").rstrip("/")
    if origin and origin in CORS_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Last-Event-ID"
        response.headers["Vary"] = "Origin"
    return response


@app.get("/api/models")
def model_info():
    import json
    return jsonify(text=json.loads((ROOT / "models/text_metrics.json").read_text(encoding="utf-8")),
                   visual=json.loads((ROOT / "models/visual_metrics.json").read_text(encoding="utf-8")),
                   manifest=json.loads((ROOT / "models/manifest.json").read_text(encoding="utf-8"))
                   if (ROOT / "models/manifest.json").exists() else None,
                   website="Shared calibrated text classifier on DOM text; visual model on rendered screenshots.")


@app.errorhandler(RequestEntityTooLarge)
def too_large(_):
    return jsonify(error="Image exceeds the 10 MB limit."), 413


@app.post("/api/analyze")
@app.post("/api/screenshot")
@app.post("/api/qr")
def analyze_upload():
    upload = request.files.get("image")
    if not upload or not upload.filename:
        return jsonify(error="Choose an image to analyze."), 400
    try:
        with Image.open(upload.stream) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                return jsonify(error="Use a PNG, JPG or WebP image."), 400
            if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                return jsonify(error="Image exceeds the 20 megapixel limit."), 400
            rgb = np.array(ImageOps.exif_transpose(image).convert("RGB"))
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return jsonify(error="This image could not be read safely."), 400
    rgb = prepare_image(rgb)
    if not slots.acquire(blocking=False):
        return jsonify(error="The detector is busy. Please try again shortly."), 503
    slot_held = True
    try:
        codes = qr_values(rgb)
        if request.path == "/api/qr":
            result = {"findings": [], "unassessed": [], "text_lines": 0}
            result = add_codes(result, codes, rgb)
            urls = []
            for code in result["qr_codes"]:
                if code["payload_type"] == "website URL":
                    try:
                        urls.append(parse_url(code["text"]))
                    except UnsafeURL as exc:
                        code["destination"] = {"valid": False, "url": None, "note": str(exc), "flags": ["blocked"]}
            urls = list(dict.fromkeys(urls))
            if len(urls) > 1:
                return jsonify(error="This image contains multiple website QR codes. Upload one QR code at a time."), 422
            if urls:
                target = urls[0]
                # Release this upload slot before queueing: the browser job acquires the same semaphore.
                slots.release()
                slot_held = False
                def task(progress):
                    scanned = scan_website(target, model, visual_model, progress)
                    scanned["qr_codes"] = result["qr_codes"]
                    scanned["scan_source"] = "QR"
                    return scanned
                key = jobs.start_task(task, "Website", require_pages=True)
                if not key:
                    return jsonify(error="The detector is busy. Please try again shortly."), 503
                return jsonify(job_id=key, scan_source="QR", destination=target), 202
            result["scan_source"] = "QR"
            return jsonify(reports.remember(result, "QR"))
        result = analyze_screenshot_rgb(rgb, lambda *_args, **_kwargs: None)
        return jsonify(reports.remember(result, "Screenshot"))
    except subprocess.TimeoutExpired:
        return jsonify(error="OCR timed out. Try a smaller screenshot."), 504
    except (ValueError, OSError):
        app.logger.exception("Local analysis failed")
        return jsonify(error="Analysis failed. Check the local installation."), 503
    finally:
        if slot_held:
            slots.release()


def analyze_screenshot_rgb(rgb, progress):
    progress("Checking QR codes")
    codes = qr_values(rgb)
    progress("Extracting screenshot text with local OCR")
    buf = io.BytesIO()
    Image.fromarray(ocr_image(rgb)).save(buf, format="PNG")
    proc = subprocess.run(["node", str(ROOT / "ocr.cjs")], input=buf.getvalue(),
                          capture_output=True, timeout=75, cwd=ROOT, check=False)
    if proc.returncode:
        raise OSError("Local OCR failed. Check the Node.js dependencies.")
    import json
    data = json.loads(proc.stdout)
    lines = ocr_lines(data.get("tsv"))
    progress("Running text and visual classification", text_lines=len(lines))
    result = analyze(rgb, lines, model, codes, visual_model)
    result["text_lines"] = len(lines)
    result["ocr_language"] = "English"
    progress("Validating findings", findings_found=len(result.get("findings", [])))
    return add_codes(result, codes, rgb)


@app.post("/api/screenshot/scan")
def screenshot_scan():
    upload = request.files.get("image")
    if not upload or not upload.filename:
        return jsonify(error="Choose an image to analyze."), 400
    content = upload.stream.read(app.config["MAX_CONTENT_LENGTH"] + 1)
    if len(content) > app.config["MAX_CONTENT_LENGTH"]:
        return jsonify(error="Image exceeds the 10 MB limit."), 413
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                return jsonify(error="Use a PNG, JPG or WebP image."), 400
            if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                return jsonify(error="Image exceeds the 20 megapixel limit."), 400
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return jsonify(error="This image could not be read safely."), 400

    def task(progress):
        progress("Preprocessing screenshot")
        try:
            with Image.open(io.BytesIO(content)) as image:
                rgb = np.array(ImageOps.exif_transpose(image).convert("RGB"))
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise jobs.ScanInputError("This image could not be read safely.") from exc
        return analyze_screenshot_rgb(prepare_image(rgb), progress)

    key = jobs.start_task(task, "Screenshot")
    if not key:
        return jsonify(error="The detector is busy. Please try again shortly."), 503
    return jsonify(job_id=key), 202


def add_codes(result, codes, rgb):
    import re
    height, width = rgb.shape[:2]
    result.update({"width": width, "height": height, "qr_codes": []})
    for q in codes:
        x, y, w, h = q["box"]
        text = q["text"]
        is_web = bool(re.match(
            r"^(?:https?://\S+|www\.\S+|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}(?::\d+)?(?:[/?#]|$))",
            text, re.I))
        normalized = "https://" + text if re.match(r"^www\.", text, re.I) else text
        destination = destination_preview(normalized) if is_web else None
        if destination and re.match(r"^www\.", text, re.I):
            destination["note"] += " HTTPS was assumed for this www address."
        result["qr_codes"].append({"text": text, "destination": destination,
                                  "payload_type": "website URL" if is_web else "non-URL data",
                                  "box": [x/width, y/height, w/width, h/height]})
    return result

@app.post("/api/url/scan")
def url_scan():
    data = request.get_json(silent=True) or {}
    try:
        url = parse_url(data.get("url"))
    except (UnsafeURL, AttributeError) as exc:
        return jsonify(error=str(exc) if isinstance(exc, UnsafeURL) else "Provide a URL."), 400
    key = jobs.start(url, lambda target, progress: scan_website(target, model, visual_model, progress))
    if not key:
        return jsonify(error="The detector is busy with another scan. Wait for it to finish and try again."), 503
    return jsonify(job_id=key), 202


@app.get("/api/jobs/<key>")
def job_status(key):
    job = jobs.get(key)
    return (jsonify(job), 200) if job else (jsonify(error="The scan was interrupted before a report was saved. The backend may have restarted or the scan expired; wait for the scanner to recover and try again."), 404)


@app.get("/api/jobs/<key>/events")
def job_events(key):
    if not jobs.get(key):
        return jsonify(error="The scan was interrupted before a report was saved. The backend may have restarted or the scan expired; try again."), 404
    try:
        last_id = max(0, int(request.headers.get("Last-Event-ID", "0")))
    except ValueError:
        last_id = 0
    response = Response(stream_with_context(jobs.events(key, last_id)), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-cache, no-transform"
    response.headers["X-Accel-Buffering"] = "no"
    return response


@app.get("/api/history")
def history_list():
    return jsonify(reports.list_history())


@app.post("/api/history")
def history_save():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or not isinstance(data.get("report_id"), str):
        return jsonify(error="Provide a report ID."), 400
    if not reports.save(data["report_id"]):
        return jsonify(error="Report expired or unavailable."), 404
    return jsonify(saved=True), 201


@app.get("/api/history/<key>")
def history_get(key):
    report = reports.get_history(key)
    return (jsonify(report), 200) if report else (jsonify(error="Report not found."), 404)


@app.delete("/api/history/<key>")
def history_delete(key):
    if not reports.delete_history(key):
        return jsonify(error="Report not found."), 404
    return jsonify(deleted=True)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), threaded=True)


