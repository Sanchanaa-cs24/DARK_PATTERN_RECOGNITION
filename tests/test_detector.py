import io
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import app
from detector import candidate_lines, contextual_categories
from vision import ocr_lines, qr_values, screen_vector


def png_bytes(image):
    stream = io.BytesIO()
    image.save(stream, "PNG")
    stream.seek(0)
    return stream


def test_tsv_without_header():
    tsv = "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t95\tOffer\n"
    tsv += "5\t1\t1\t1\t1\t2\t45\t20\t40\t12\t90\tends\n"
    lines = ocr_lines(tsv)
    assert lines[0]["text"] == "Offer ends"
    assert lines[0]["box"] == [10, 20, 75, 12]
    assert list(candidate_lines(lines))[0][0] == "Offer ends"


def test_context_requires_multiple_cues():
    assert "Forced Continuity" not in contextual_categories("Free shipping")
    assert "Forced Continuity" in contextual_categories("Free trial automatically billed monthly")


def test_visual_vector_and_qr():
    code = cv2.QRCodeEncoder_create().encode("https://example.org")
    code = cv2.copyMakeBorder(code, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    code = cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    rgb = cv2.cvtColor(code, cv2.COLOR_GRAY2RGB)
    assert qr_values(rgb)[0]["text"] == "https://example.org"
    assert screen_vector(rgb).shape == screen_vector(rgb[:100, :100]).shape


def test_api_validation():
    with app.test_client() as client:
        assert client.get("/api/health").json["status"] == "ready"
        home = client.get("/").get_data(as_text=True)
        assert 'id="website-cta"' in home and "Scan a website URL" in home
        assert 'data-mode="website"' in home and 'id="url-form"' in home
        assert len(client.get("/api/catalog").json) == 17
        assert client.post("/api/analyze").status_code == 400
        assert client.post("/api/analyze", data={"image": (io.BytesIO(b"bad"), "bad.png")}).status_code == 400
        gif = io.BytesIO()
        Image.new("RGB", (50, 50)).save(gif, "GIF")
        gif.seek(0)
        assert client.post("/api/analyze", data={"image": (gif, "bad.gif")}).status_code == 400


@pytest.mark.integration
def test_local_ocr_and_prediction():
    image = Image.new("RGB", (1000, 400), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=38)
    draw.text((50, 60), "FLASH SALE | LIMITED TIME ONLY", fill="black", font=font)
    draw.text((50, 130), "Offer ends in 04:59", fill="black", font=font)
    with app.test_client() as client:
        response = client.post("/api/analyze", data={"image": (png_bytes(image), "test.png")})
    assert response.status_code == 200, response.json
    assert response.json["text_lines"] >= 2
    assert any(f["category"] == "False Urgency" for f in response.json["findings"])
    assert all(0 <= n <= 1 for f in response.json["findings"] for n in f["box"])
