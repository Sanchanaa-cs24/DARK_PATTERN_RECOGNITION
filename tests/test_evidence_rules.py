import io
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from detector import analyze


class NeutralModel:
    classes_ = ["Not Dark Pattern", "Urgency"]

    def predict_proba(self, texts):
        return np.tile([0.99, 0.01], (len(texts), 1))


def test_contextual_rules_are_separate_from_model_scores():
    rgb = np.full((200, 700, 3), 255, dtype=np.uint8)
    lines = [{"text": "Free trial automatically billed monthly", "box": [20, 20, 400, 30]}]
    findings = analyze(rgb, lines, NeutralModel(), [])["findings"]
    assert {"Forced Continuity", "Subscription Traps"} <= {f["category"] for f in findings}
    assert all(f["score"] is None and f["score_type"] == "none" for f in findings)


def test_measured_unbalanced_choice_controls():
    image = Image.new("RGB", (900, 350), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=26)
    draw.rectangle((30, 50, 440, 130), fill="#234baf")
    draw.rectangle((520, 60, 700, 120), outline="#222222", width=3)
    lines = []
    for position, text, color in [((70, 70), "Accept all", "white"), ((535, 75), "Reject all", "black")]:
        draw.text(position, text, fill=color, font=font)
        x, y, right, bottom = draw.textbbox(position, text, font=font)
        lines.append({"text": text, "box": [x, y, right-x, bottom-y]})
    findings = analyze(np.array(image), lines, NeutralModel(), [])["findings"]
    assert any(f["category"] == "Visual Interference" and f["source"] == "Layout rule" for f in findings)


@pytest.mark.integration
def test_real_ocr_context_and_consent_layout():
    from app import app

    font = ImageFont.load_default(size=30)
    cases = [
        ("No thanks, I do not want to save money", {"Confirmshaming"}),
        ("Free trial automatically billed monthly", {"Forced Continuity", "Subscription Traps"}),
    ]
    with app.test_client() as client:
        for text, expected in cases:
            image = Image.new("RGB", (1050, 250), "white")
            ImageDraw.Draw(image).text((35, 50), text, font=font, fill="black")
            data = io.BytesIO()
            image.save(data, "PNG")
            data.seek(0)
            response = client.post("/api/screenshot", data={"image": (data, "test.png")})
            assert response.status_code == 200
            assert expected <= {f["category"] for f in response.json["findings"]}

        image = Image.new("RGB", (1000, 320), "white")
        draw = ImageDraw.Draw(image)
        draw.text((30, 20), "Privacy settings", font=font, fill="black")
        draw.rectangle((30, 100, 440, 180), fill="#234baf")
        draw.rectangle((520, 110, 700, 170), outline="#222222", width=3)
        draw.text((65, 120), "Accept all", font=font, fill="white")
        draw.text((530, 120), "Reject all", font=font, fill="black")
        data = io.BytesIO()
        image.save(data, "PNG")
        data.seek(0)
        response = client.post("/api/screenshot", data={"image": (data, "consent.png")})
        assert response.status_code == 200
        assert any(f["category"] == "Visual Interference" and f["source"] == "Layout rule"
                   for f in response.json["findings"])
