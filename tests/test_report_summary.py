import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reports


def test_observations_are_not_hidden_under_inconclusive():
    report = {"findings": [], "pages": [{"observations": [
        {"kind": "Scarcity claim", "text": "Only 2 items left", "score": 0.91}
    ]}]}

    reports.summarize(report)

    assert report["overview"]["risk"] == "Signals to review"
    assert report["overview"]["findings"] == 0
    assert report["overview"]["observations"] == 1


def test_successful_website_scan_without_signals_is_not_inconclusive():
    report = {"findings": [], "pages": [{"observations": [], "text_chars": 240,
                                            "model_candidate_count": 4, "element_count": 12}],
              "crawl": {"pages_scanned": 1, "pages_discovered": 4},
              "scan_type": "Website"}

    reports.summarize(report)

    assert report["overview"]["risk"] == "No patterns detected"
    assert report["overview"]["outcome"] == "No patterns detected"
    assert report["overview"]["pages_inspected"] == 1
    assert report["overview"]["observations"] == 0


def test_website_with_no_readable_text_is_inconclusive():
    report = {"findings": [], "pages": [{"observations": [], "text_chars": 0}],
              "crawl": {"pages_scanned": 1}, "scan_type": "Website"}

    reports.summarize(report)

    assert report["overview"]["outcome"] == "Inconclusive"


def test_website_with_text_but_no_model_eligible_snippet_is_inconclusive():
    report = {"findings": [], "pages": [{"observations": [], "text_chars": 22,
                                            "model_candidate_count": 0}],
              "crawl": {"pages_scanned": 1}, "scan_type": "Website"}

    reports.summarize(report)

    assert report["overview"]["outcome"] == "Inconclusive"


def test_failed_empty_scan_is_inconclusive():
    report = {"findings": [], "pages": [], "errors": ["No page could be inspected."],
              "crawl": {"pages_scanned": 0}, "scan_type": "Website"}

    reports.summarize(report)

    assert report["overview"]["outcome"] == "Inconclusive"
