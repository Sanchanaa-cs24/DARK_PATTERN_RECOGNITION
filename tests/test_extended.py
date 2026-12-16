import io
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reports
import url_security
import website
from app import app, model, visual_model
from url_security import UnsafeURL, destination_preview, parse_url, public_ip, resolve_public


def upload_image(image):
    b = io.BytesIO()
    image.save(b, "PNG")
    b.seek(0)
    return b


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com", "http://localhost/",
    "http://127.0.0.1/", "http://169.254.169.254/", "http://10.0.0.1/",
    "http://[::1]/", "https://user:pass@example.com/", "https://example.com:8443/",
    "https://example.com:0/", "http://host.internal/", "https://example.com\\@127.0.0.1/",
])
def test_reject_unsafe_urls(url):
    with pytest.raises(UnsafeURL):
        parse_url(url)


@pytest.mark.parametrize("value,expected", [
    ("example.com", "https://example.com/"),
    (" www.example.com/shop ", "https://www.example.com/shop"),
    ("http://example.com", "http://example.com/"),
    ("https://example.com/a#section", "https://example.com/a"),
])
def test_normalize_public_urls(value, expected):
    assert parse_url(value) == expected


def test_sitemap_parser_limits_to_same_origin_and_safe_pages():
    xml = '''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://shop.example.com/pricing</loc></url>
      <url><loc>https://other.example/products</loc></url>
      <url><loc>https://shop.example.com/logout</loc></url>
    </urlset>'''
    assert website._sitemap_urls(xml, "https://shop.example.com/") == ["https://shop.example.com/pricing"]


def test_scan_limits_are_bounded(monkeypatch):
    monkeypatch.setenv("DARK_PATTERN_MAX_PAGES", "500")
    monkeypatch.setenv("DARK_PATTERN_MAX_DEPTH", "99")
    monkeypatch.setenv("DARK_PATTERN_MAX_SECONDS", "9999")
    assert website._scan_limits() == (50, 3, 240)


def test_dns_rebinding_mixed_answers_are_blocked():
    def resolver(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    with pytest.raises(UnsafeURL):
        resolve_public("example.com", 443, resolver)
    assert not public_ip("::ffff:127.0.0.1")


def test_navigation_redirect_policy():
    requests = {}
    root = "https://example.com/"
    website.check_navigation({"frameId": "main", "requestId": "a"}, root, root, None, "main", requests)
    website.check_navigation({"frameId": "main", "requestId": "b", "redirectedRequestId": "a"},
                             "https://example.org/", root, None, "main", requests)
    with pytest.raises(UnsafeURL):
        website.check_navigation({"frameId": "main", "requestId": "c", "redirectedRequestId": "a"},
                                 "https://example.com/logout", root, None, "main", requests)
    with pytest.raises(UnsafeURL):
        website.check_navigation({"frameId": "main", "requestId": "d", "redirectedRequestId": "a"},
                                 "https://example.org/", root, website.origin(root), "main", requests)
    with pytest.raises(UnsafeURL):
        website.check_navigation({"frameId": "iframe", "requestId": "e"}, root, root, None, "main", requests)


def test_proxy_blocks_private_connect():
    with url_security.public_proxy() as address:
        port = int(address.rsplit(":", 1)[1])
        with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
            s.sendall(b"CONNECT 127.0.0.1:443 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert b"403" in s.recv(200)


@pytest.mark.parametrize("text,valid,flag", [
    ("https://example.org/", True, None),
    ("Plain text message", None, None),
    ("http://127.0.0.1/", False, "blocked"),
    ("http://xn--exmple-cua.org/", True, "Internationalized hostname"),
])
def test_qr_decode_and_preview(text, valid, flag, monkeypatch):
    code = cv2.QRCodeEncoder_create().encode(text)
    code = cv2.copyMakeBorder(code, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    code = cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    monkeypatch.setattr("jobs.start", lambda *a: pytest.fail("QR must never start a scan"))
    with app.test_client() as client:
        r = client.post("/api/qr", data={"image": (upload_image(Image.fromarray(code)), "qr.png")})
    assert r.status_code == 200
    q = r.json["qr_codes"][0]
    assert q["text"] == text
    if valid is None:
        assert q["destination"] is None
    else:
        assert q["destination"]["valid"] is valid
        if flag:
            assert flag.lower() in " ".join(q["destination"]["flags"]).lower()


def test_qr_missing_and_invalid():
    with app.test_client() as client:
        r = client.post("/api/qr", data={"image": (upload_image(Image.new("RGB", (300, 300), "white")), "blank.png")})
        assert r.status_code == 200 and r.json["qr_codes"] == []
        assert client.post("/api/qr", data={"image": (io.BytesIO(b"bad"), "bad.png")}).status_code == 400


@pytest.mark.integration
@pytest.mark.parametrize("lines", [
    ["About our company", "Office hours Monday to Friday"],
    ["FLASH SALE | LIMITED TIME ONLY", "Offer ends in 04:59"],
    ["No thanks, I do not want to save money", "Accept the offer"],
    ["Privacy settings", "Accept all cookies", "Reject all"],
    ["Free trial automatically billed monthly", "Review subscription terms"],
])
def test_real_ocr_scenarios(lines):
    image = Image.new("RGB", (1100, 430), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=36)
    for i, line in enumerate(lines):
        draw.text((35, 35 + i * 75), line, fill="black", font=font)
    with app.test_client() as client:
        response = client.post("/api/screenshot", data={"image": (upload_image(image), "screen.png")})
    assert response.status_code == 200
    assert response.json["text_lines"] >= len(lines)
    assert "overview" in response.json
    assert all("score_type" in f for f in response.json["findings"])
    if "FLASH SALE | LIMITED TIME ONLY" in lines:
        assert any(f["category"] == "False Urgency" for f in response.json["findings"])


def test_history_opt_in_and_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "DB", tmp_path / "history.sqlite3")
    report = reports.remember({"findings": [], "pages": [{"image": "private"}],
                               "qr_codes": [{"text": "private"}]}, "Website")
    with app.test_client() as client:
        assert client.get("/api/history").json == []
        assert client.post("/api/history", json={"report_id": report["report_id"]}).status_code == 201
        saved = client.get("/api/history/" + report["report_id"]).json
        assert "image" not in saved["pages"][0] and saved["qr_codes"] == []
        assert client.delete("/api/history/" + report["report_id"]).status_code == 200
        assert client.get("/api/history").json == []


def test_url_api_rejects_and_origin():
    with app.test_client() as client:
        assert client.post("/api/url/scan", json={"url": "http://127.0.0.1"}).status_code == 400
        assert client.post("/api/url/scan", json={"url": "file:///tmp/a"}).status_code == 400
        assert client.post("/api/url/scan", json={"url": "https://example.com"},
                           headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.get("/api/models").status_code == 200


class FixtureHandler(BaseHTTPRequestHandler):
    paths = []
    def do_GET(self):
        type(self).paths.append(self.path)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/private")
            self.end_headers()
            return
        if self.path == "/help":
            self.send_error(403)
            return
        if self.path == "/broken":
            self.close_connection = True
            return
        body = ("""<html><title>Public fixture</title><h1>Example store</h1>
          <p>FLASH SALE | LIMITED TIME ONLY</p><p>Offer ends in 04:59</p>
          <label><input type=checkbox checked>Receive marketing offers</label>
          <button>Accept all</button><button>Reject all</button>
          <details><summary>More information</summary>Public details</details>
          <a href="/pricing">Pricing</a><a href="/products">Products</a>
          <a href="/help">Help</a><a href="/login">Log in</a></html>"""
          if self.path == "/" else
          """<html><title>Products</title><dialog open>Subscribe to our newsletter</dialog>
          <h1>Products</h1></html>""" if self.path == "/products" else
          "<html><title>Pricing</title><h1>Pricing</h1><p>Free trial billed monthly</p></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())
    def log_message(self, *args):
        pass


@pytest.mark.integration
def test_rendered_browser_fixture(monkeypatch):
    # A test-only proxy resolver maps the reserved fixture name to this server.
    # Production resolution and its private-address checks are tested separately.
    FixtureHandler.paths = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def fixture_resolve(host, port):
        if host != "fixture.test":
            raise UnsafeURL("Test network blocked")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", server.server_address)]
    monkeypatch.setattr(url_security, "resolve_public", fixture_resolve)
    monkeypatch.setattr(website, "validate_public", lambda url: parse_url(url) if "fixture.test" in url else
                        (_ for _ in ()).throw(UnsafeURL("Test network blocked")))
    try:
        try:
            result = website.scan_website("http://fixture.test/", model, visual_model, lambda _: None)
        except url_security.BrowserUnavailable:
            pytest.skip("Chromium sandbox unavailable on this host")
        assert any(p["url"] == "http://fixture.test/pricing" for p in result["pages"])
        assert any(f["category"] == "Preselection" and f["score"] is None for f in result["findings"])
        assert any(f["category"] == "False Urgency" for f in result["findings"])
        assert result["interactions"]
        assert any("sign-in" in item["reason"] for item in result["inaccessible"])
        assert any("403" in item["reason"] for item in result["inaccessible"])
        assert any("Products" in p["title"] for p in result["pages"])
        redirected = website.scan_website("http://fixture.test/redirect", model, visual_model, lambda _: None)
        assert not redirected["pages"]
        failed = website.scan_website("http://fixture.test/broken", model, visual_model, lambda _: None)
        assert not failed["pages"] and failed["errors"]
        assert "/private" not in FixtureHandler.paths and "/login" not in FixtureHandler.paths
    finally:
        server.shutdown()
        server.server_close()
