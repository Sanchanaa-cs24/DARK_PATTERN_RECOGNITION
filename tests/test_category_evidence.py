"""Positive and negative evidence checks for supported category paths."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import model, visual_model
from detector import analyze
from website import observed_rules


def scan_text(text):
    line = {"text": text, "box": [20, 20, 760, 36]}
    return analyze(None, [line], model, [], frame_size=(900, 600))


def categories(result):
    return {finding["category"] for finding in result["findings"]}


def test_urgency_and_scarcity_are_separate_and_require_relevant_evidence():
    urgent = scan_text("Hurry! Countdown timer: offer ends in 04:59. Buy now.")
    assert "False Urgency" in categories(urgent)
    assert "Fake Scarcity" not in categories(urgent)

    scarce = scan_text("Only 2 left in stock, buy now!")
    finding = next(f for f in scarce["findings"] if f["category"] == "Fake Scarcity")
    assert finding["text"] == "Only 2 left in stock, buy now!"
    assert finding["source"] == "Text model"
    assert finding["score_type"] == "calibrated_text_signal"
    assert "inventory" in finding["reason"].lower() or "stock" in finding["reason"].lower()

    ordinary_deadline = scan_text("Seasonal sale ends Friday. Prices are shown upfront.")
    verified_stock = scan_text("Inventory count updated today: 24 units are available.")
    assert not categories(ordinary_deadline)
    assert "Fake Scarcity" not in categories(verified_stock)


def test_social_proof_requires_activity_claim_not_review_count():
    result = scan_text("1,200 people are viewing this product right now!")
    finding = next(f for f in result["findings"] if f["category"] == "Social Proof Manipulation")
    assert "1,200 people" in finding["text"]
    assert finding["score"] is not None
    assert not categories(scan_text("Based on 1,200 verified customer reviews."))


def test_confirmshaming_and_trick_question_rules_use_specific_copy():
    guilt = scan_text("No thanks, I hate saving money.")
    assert "Confirmshaming" in categories(guilt)
    assert "Misdirection" not in categories(guilt)
    assert not categories(scan_text("No thanks. You can continue without the optional offer."))

    double_negative = scan_text("Do not uncheck this box if you do not want marketing email.")
    assert "Trick Questions" in categories(double_negative)
    assert not categories(scan_text("Subscribe to marketing email (optional)."))


def test_hidden_cost_and_continuity_rules_reject_transparent_terms():
    fees = scan_text("An unexpected additional handling fee appears at checkout.")
    assert "Hidden Costs" in categories(fees)
    assert not categories(scan_text("Shipping and taxes are included in the price shown."))

    renewal = scan_text("Free trial renews automatically and is billed monthly.")
    assert "Forced Continuity" in categories(renewal)
    assert "Subscription Traps" not in categories(renewal)
    assert "Forced Continuity" not in categories(
        scan_text("Free trial ends Friday and will not renew automatically.")
    )


def test_privacy_rule_requires_coercive_permission_request():
    coercive = scan_text("You must allow access to your contacts to continue.")
    assert "Privacy Zuckering" in categories(coercive)
    assert not categories(scan_text("Contacts access is optional and off by default."))


def test_preselection_and_visual_interference_use_observed_dom_geometry():
    checked = [{"tag": "input", "type": "checkbox", "checked": True, "optional": True,
                "text": "Receive marketing offers", "box": [20, 20, 20, 20]}]
    unchecked = [{"tag": "input", "type": "checkbox", "checked": False, "optional": True,
                  "text": "Receive marketing offers", "box": [20, 20, 20, 20]}]
    assert "Preselection" in {f["category"] for f in observed_rules(checked, 900, 600)}
    assert "Preselection" not in {f["category"] for f in observed_rules(unchecked, 900, 600)}

    unequal = [
        {"tag": "button", "text": "Accept all", "box": [20, 20, 300, 60]},
        {"tag": "button", "text": "Reject all", "box": [350, 20, 90, 30]},
    ]
    balanced = [
        {"tag": "button", "text": "Accept all", "box": [20, 20, 140, 40]},
        {"tag": "button", "text": "Reject all", "box": [180, 20, 140, 40]},
    ]
    assert "Visual Interference" in {f["category"] for f in observed_rules(unequal, 900, 600)}
    assert not observed_rules(balanced, 900, 600)


def test_flow_dependent_and_unimplemented_categories_are_not_guessed_from_copy():
    examples = {
        "Sneaking": "An extra protection plan was added to the cart without consent.",
        "Obstruction": "The cancel subscription link is hard to find.",
        "Bait and Switch": "The button promised a free plan but opened a paid checkout.",
        "Disguised Ads": "An unlabeled advertisement appears among ordinary articles.",
        "Misdirection": "The page draws attention away from the important terms.",
    }
    for category, text in examples.items():
        result = scan_text(text)
        assert category not in categories(result), (category, result["findings"])


def test_screenshot_text_path_does_not_default_ordinary_copy_to_urgency():
    image = np.full((480, 900, 3), 255, dtype=np.uint8)
    urgent = "Hurry! Countdown timer: offer ends in 04:59. Buy now."
    ordinary = "Seasonal sale ends Friday. Prices are shown upfront."
    positive = analyze(image, [{"text": urgent, "box": [20, 20, 760, 36]}],
                       model, [], visual_model)
    negative = analyze(image, [{"text": ordinary, "box": [20, 20, 760, 36]}],
                       model, [], visual_model)
    assert "False Urgency" in categories(positive)
    assert not categories(negative)


