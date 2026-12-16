"""Controlled text cases exercise existing inference without changing model thresholds."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import io

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import model, visual_model
from detector import analyze
from website import inspect_state, ocr_page_lines


def analyze_text(text):
    image = np.full((480, 900, 3), 245, dtype=np.uint8)
    return analyze(image, [{"text": text, "box": [24, 24, 700, 50]}], model, [], visual_model)


def test_clear_urgency_copy_is_reported_as_a_potential_with_evidence():
    result = analyze_text("Hurry! Offer ends today. Only 2 left.")

    finding = next(item for item in result["findings"] if item["category"] == "False Urgency")
    assert finding["status"] == "Potential"
    assert finding["text"] == "Hurry! Offer ends today. Only 2 left."
    assert finding["score_type"] == "calibrated_text_signal"


def test_transparent_pricing_and_subscription_copy_is_not_flagged():
    result = analyze_text("Prices include shipping and taxes. Subscription is $10 monthly; cancel any time in your account.")

    assert result["findings"] == []
    assert result["observations"] == []


def test_ordinary_promotion_is_cautious_and_does_not_claim_deception():
    result = analyze_text("Seasonal sale ends Friday. Prices are shown upfront and the discount is 20%.")

    urgency = [item for item in result["findings"] if item["category"] == "False Urgency"]
    assert urgency
    assert all(item["status"] == "Potential" for item in urgency)
    assert all("authenticity" in item["reason"].lower() for item in urgency)


def test_upscaled_page_ocr_recovers_small_visible_copy_with_original_coordinates():
    image = Image.new("RGB", (1280, 900), "white")
    ImageDraw.Draw(image).text((420, 100), "Hurry! Offer ends today. Only 2 left.",
                               fill="black", font=ImageFont.load_default(size=14))

    lines = ocr_page_lines(np.asarray(image))

    line = next(item for item in lines if "Offer ends today" in item["text"])
    assert line["box"][0] < 1280 and line["box"][1] < 900


def test_dom_text_node_fallback_reaches_classifier_and_keeps_page_evidence():
    image = io.BytesIO()
    Image.new("RGB", (900, 480), "white").save(image, format="PNG")

    class SparseDOMPage:
        def evaluate(self, _script):
            return {"title": "Fixture", "items": [], "textNodes": [{
                "text": "Hurry! Offer ends today. Only 2 left.", "box": [40, 40, 500, 28]
            }], "links": [], "hasPassword": False, "captcha": False}

        def screenshot(self, **_kwargs):
            return image.getvalue()

    _, findings, _ = inspect_state(SparseDOMPage(), model, visual_model,
                                   "Initial page", 0, "https://fixture.test/", [0])

    finding = next(item for item in findings if item["category"] == "False Urgency")
    assert finding["page_url"] == "https://fixture.test/"
    assert finding["source"].startswith("DOM text-node fallback")


def test_url_text_detection_does_not_require_a_screenshot():
    class DOMOnlyPage:
        viewport_size = {"width": 900, "height": 480}

        def evaluate(self, _script):
            return {"title": "DOM only", "items": [], "textNodes": [{
                "text": "Hurry! Offer ends today. Only 2 left.", "box": [40, 40, 500, 28]
            }], "links": [], "hasPassword": False, "captcha": False}

        def screenshot(self, **_kwargs):
            raise RuntimeError("Screenshot capture unavailable")

    page, findings, _ = inspect_state(DOMOnlyPage(), model, visual_model,
                                      "Initial page", 0, "https://fixture.test/", [0])

    finding = next(item for item in findings if item["category"] == "False Urgency")
    assert finding["page_url"] == "https://fixture.test/"
    assert page["image"] is None
    assert "DOM text only" in page["image_error"]
