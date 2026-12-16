"""Model-led screening with explicit limits on what a screenshot can establish."""
import re

from catalog import CAPABILITIES, CATALOG
from vision import choice_regions, screen_vector, visual_features

MODEL_MAP = {"Urgency": "False Urgency", "Scarcity": "Fake Scarcity",
             "Social Proof": "Social Proof Manipulation"}
FLOW_LIMITS = {"Roach Motel", "Bait and Switch", "Obstruction", "Sneaking", "Hidden Costs"}


def matches(pattern, text):
    return bool(re.search(pattern, text, re.I))


def contextual_categories(text):
    """High-specificity textual cues. They signal review, not verified deception."""
    text = re.sub(r"\s+", " ", text).strip()
    low = text.casefold()
    found = []
    if (matches(r"\b(no thanks|decline|skip this|rather not)\b", low) and
            matches(r"\b(hate|selfish|don't care|do not care|miss out|lose your|waste your|bad person)\b", low)):
        found.append("Confirmshaming")
    if (matches(r"\b(unexpected|extra|additional|added)\b.{0,55}\b(fee|charge|surcharge|handling|service fee)\b", low) and
            matches(r"\b(check ?out|cart|final total|after (?:you )?(?:add|continue|pay))\b", low) and
            not matches(r"\b(no extra|no additional|included|shown upfront|included in the total)\b", low)):
        found.append("Hidden Costs")
    trial = matches(r"\b(free trial|trial period|introductory offer)\b", low)
    auto_paid = matches(r"\b(renews? automatically|automatically renews?|auto.?renew\w*|will be charged|billed monthly|then \$\d)\b", low)
    explicit_no_renew = matches(r"\b(will not|won't|does not|doesn't|never)\b.{0,35}\b(renew|auto.?renew|charge|bill)\b|\b(no automatic renewal|will not be charged)\b", low)
    if trial and auto_paid and not explicit_no_renew:
        found.append("Forced Continuity")
    data_request = matches(r"\b(share|access|collect|allow|permission)\b", low) and matches(
        r"\b(contacts|location|personal data|photos|camera|microphone|tracking)\b", low)
    coerced = matches(r"\b(required to continue|must allow|mandatory|in order to proceed|to continue you must)\b", low)
    transparent = matches(r"\b(optional|not required|off by default|you can skip|only if you choose|won't be shared)\b", low)
    if data_request and coerced and not transparent:
        found.append("Privacy Zuckering")
    if matches(r"\b(do not uncheck|don't uncheck|unless you uncheck|not to opt out)\b", low) and matches(
            r"\b(marketing|promotional|advertising|email|consent|subscribe)\b", low):
        found.append("Trick Questions")
    urgency = matches(r"\b(hurry|act now|last chance|countdown|timer|expires? in|ends? in|only \d{1,2}:\d{2}|limited time only)\b", low)
    genuine = matches(r"\b(no timer|no countdown|valid until|ends on the advertised date|deadline is fixed)\b", low)
    if urgency and not genuine:
        found.append("False Urgency")
    return found


def model_evidence(category, text):
    """Prevent a broad model class from being attached to unrelated copy."""
    if category == "False Urgency":
        return matches(r"\b(hurry|act now|last chance|countdown|timer|expires? in|ends? in|limited time only)\b", text)
    if category == "Fake Scarcity":
        return matches(r"\b(only\s+\d{1,5}\s+(?:left|remaining|available)|(?:low|limited|last)\s+(?:stock|items?|units?|pieces?)|few\s+(?:left|remaining|in stock)|selling fast)\b", text)
    if category == "Social Proof Manipulation":
        return matches(r"\b\d[\d,.]*\s+(?:people|shoppers|customers)\s+(?:are\s+)?(?:viewing|watching|buying)|bought by \d|selling fast|trending now|\d[\d,.]*\s+people bought\b", text)
    return False



def candidate_lines(lines):
    for i, line in enumerate(lines):
        if len(re.findall(r"\w+", line["text"])) < 2:
            continue
        yield line["text"], line["box"]
        # Adjacent lines can form a sentence split by OCR.
        if i + 1 < len(lines):
            other = lines[i + 1]
            x, y, w, h = line["box"]
            a, b, c, d = other["box"]
            if 0 <= b - (y + h) <= 2 * max(h, d) and abs(a - x) < max(4 * h, 30):
                left, top = min(x, a), min(y, b)
                right, bottom = max(x + w, a + c), max(y + h, b + d)
                yield line["text"] + " " + other["text"], [left, top, right - left, bottom - top]


def analyze(rgb, lines, model, qr, visual_model=None, frame_size=None):
    if rgb is None:
        if not frame_size or len(frame_size) != 2:
            raise ValueError("frame_size is required when image pixels are unavailable")
        width, height = frame_size
    else:
        height, width = rgb.shape[:2]
    labels = list(model.classes_)
    candidates = list(candidate_lines(lines))
    # A decoded QR is treated as text only. No destination is opened.
    for code in qr:
        if not matches(r"^(https?://|www\.|mailto:|tel:)", code["text"]):
            candidates.append((code["text"], code["box"]))
    findings, observations = [], []
    max_dark = 0.0
    for start in range(0, len(candidates), 128):
        batch = candidates[start:start + 128]
        probabilities = model.predict_proba([t for t, _ in batch])
        for (text, box), probs in zip(batch, probabilities):
            # Explicit stock language is an observation, not verified scarcity.
            if matches(r"\b(?:only\s+\d{1,5}\s+(?:left|remaining|available)|(?:low|limited|last)\s+(?:stock|items?|units?|pieces?)|selling\s+fast|few\s+(?:left|remaining|in\s+stock))\b", text):
                if not any(o.get("text") == text[:300] for o in observations):
                    observations.append({"kind": "Scarcity wording (claim not verified)", "text": text[:300],
                        "source": "Visible text rule", "box": [box[0]/width, box[1]/height, box[2]/width, box[3]/height]})
            scores = dict(zip(labels, map(float, probs)))
            dark = 1 - scores.get("Not Dark Pattern", 0)
            max_dark = max(max_dark, dark)
            best = max(scores, key=scores.get)
            if best == "Scarcity" and scores[best] >= .70:
                x, y, w, h = box
                observations.append({"kind": "Scarcity claim", "text": text[:300],
                    "score": round(scores[best], 3), "source": "Text model",
                    "box": [x/width, y/height, w/width, h/height]})
            if len(re.findall(r"\w+", text)) < 3:
                continue
            if dark < 0.40:
                # The snippet model may be out of domain for a clear interface cue.
                # Keep this evidence separate and never assign it an ML score.
                for category in contextual_categories(text):
                    findings.append({"category": category, "status": "Potential",
                        "severity": CATALOG[category][3], "text": text[:300], "box": box,
                        "score": None, "reason": "Contextual wording suggests a review. " + CATALOG[category][1],
                        "advice": CATALOG[category][2], "visual": {},
                        "source": "Contextual rule", "score_type": "none"})
                continue
            visual = visual_features(rgb, box) if rgb is not None else {}
            contextual = set(contextual_categories(text))
            categories = list(contextual)
            if best in MODEL_MAP and scores[best] >= 0.58:
                mapped = MODEL_MAP[best]
                if model_evidence(mapped, text):
                    categories.append(mapped)
            for category in set(categories):
                severity = CATALOG[category][3]
                reason = CATALOG[category][1]
                status = "Potential"
                if category == "Misdirection":
                    status = "Visible signal"
                if category == "False Urgency":
                    reason = "Time pressure is visible. Its authenticity requires checking the deadline or timer over time."
                model_supported = category in MODEL_MAP.values() and category == MODEL_MAP.get(best) and model_evidence(category, text)
                score = scores[best] if model_supported else None
                findings.append({"category": category, "status": status, "severity": severity,
                    "text": text[:300], "box": box, "score": round(score, 3) if score is not None else None,
                    "reason": reason, "advice": CATALOG[category][2], "visual": visual,
                    "source": "Text model" if model_supported else "Contextual rule",
                    "prediction": best if model_supported else None,
                    "score_type": "calibrated_text_signal" if model_supported else "none"})

    # Compare the visual weight of explicit choice labels using measured regions.
    accept = [v for v in lines if matches(r"^(accept all|allow all|agree|yes,? (accept|allow))\b", v["text"])] if rgb is not None else []
    decline = [v for v in lines if matches(r"^(reject all|decline|deny|do not accept|no thanks|manage (options|settings))\b", v["text"])] if rgb is not None else []
    choices = accept + decline
    surrounds = choice_regions(rgb, [v["box"] for v in choices]) if accept and decline else []
    for ai, a in enumerate(accept):
        for di, d in enumerate(decline):
            av, dv = visual_features(rgb, a["box"]), visual_features(rgb, d["box"])
            ay, dy = a["box"][1], d["box"][1]
            if abs(ay - dy) > height * .3:
                continue
            ar, dr = surrounds[ai], surrounds[len(accept) + di]
            if not ar or not dr or ar[2] * ar[3] < 2 * dr[2] * dr[3]:
                continue
            findings.append({"category": "Visual Interference", "status": "Visible signal",
                "severity": CATALOG["Visual Interference"][3], "text": a["text"] + " / " + d["text"],
                "box": list(dr), "score": None,
                "reason": "The measured rectangular surround of the accept control is at least twice the area of the decline control.",
                "advice": CATALOG["Visual Interference"][2], "visual": dv,
                "source": "Layout rule", "score_type": "none"})
    if rgb is not None and visual_model and max_dark >= .40:
        probs = visual_model["model"].predict_proba(screen_vector(rgb).reshape(1, -1))[0]
        existing = {f["category"] for f in findings}
        for name, probability, threshold in zip(visual_model["names"], probs, visual_model["thresholds"]):
            if probability >= threshold and name not in existing:
                findings.append({"category": name, "status": "Potential",
                    "severity": CATALOG[name][3], "text": "Whole-screen visual similarity",
                    "box": [0, 0, width, height], "score": round(float(probability), 3),
                    "reason": "The whole-screen visual model found a resemblance to annotated examples. It cannot localize or verify the pattern.",
                    "advice": CATALOG[name][2], "visual": {}, "source": "Whole-screen visual model",
                    "score_type": "uncalibrated_visual_score"})
    # Prefer the highest-scoring non-overlapping evidence for each category.
    unique = []
    for f in sorted(findings, key=lambda v: v["score"] if v["score"] is not None else -1, reverse=True):
        x, y, w, h = f["box"]
        duplicate = False
        for old in unique:
            a, b, c, d = old["box"]
            overlap = max(0, min(x+w, a+c)-max(x, a)) * max(0, min(y+h, b+d)-max(y, b))
            if old["category"] == f["category"] and overlap / max(1, min(w*h, c*d)) > .45:
                duplicate = True
                break
        if not duplicate:
            unique.append(f)
        if len(unique) >= 12:
            break
    for f in unique:
        x, y, w, h = f["box"]
        f["box"] = [round(x/width, 5), round(y/height, 5), round(w/width, 5), round(h/height, 5)]
    assessed = {f["category"] for f in unique}
    unavailable = [{"category": c, "status": "Cannot determine", "reason": "Compare screens or actions to verify this pattern."
                    if c in FLOW_LIMITS else CAPABILITIES[c][0] if CAPABILITIES[c][0] == "Unsupported"
                    else "No sufficient evidence in this image."}
                   for c in CATALOG if c not in assessed]
    return {"findings": unique, "unassessed": unavailable, "observations": observations[:8]}
