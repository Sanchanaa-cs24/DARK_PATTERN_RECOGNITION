"""Bounded, read-only rendered website inspection using the shared text model."""
import base64
import heapq
import io
import logging
import os
import re
import json
import subprocess
import time
import urllib.robotparser
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

import numpy as np
import cv2
from PIL import Image

from catalog import CAPABILITIES, CATALOG
from detector import analyze
from reports import utc_now
from url_security import BrowserUnavailable, UnsafeURL, parse_url, public_proxy, validate_public
from vision import ocr_image, ocr_lines

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)
if (ROOT / ".browser-cache").is_dir():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".browser-cache"))
DOM_SCRIPT = (ROOT / "dom_extract.js").read_text(encoding="utf-8")
MAX_PAGES = 4
MAX_DEPTH = 2
MAX_SECONDS = 90
OCR_FALLBACK_STATE_LIMIT = 3
OCR_FALLBACK_TIMEOUT = 8
VIEWPORT = {"width": 1280, "height": 900}
BLOCK_PATH = re.compile(r"(^|[/_.-])(logout|log-out|signout|sign-out|login|log-in|signin|sign-in|delete|remove|purchase|pay|payment|subscribe|unsubscribe|checkout|confirm|submit|accept|cancel|reset)([/_.-]|$)", re.I)
RELEVANT = re.compile(r"\b(pricing|prices|plans|products?|shop|subscriptions?|membership|privacy|cookies?|terms|help|faq|account)\b", re.I)
LOGIN = re.compile(r"\b(log ?in|sign ?in|register|sign ?up)\b", re.I)
OPTIONAL = re.compile(r"\b(marketing|newsletter|promotions?|offers?|tracking|analytics|advertis\w*|personaliz\w*)\b", re.I)
ACCEPT = re.compile(r"^(accept all|allow all|agree|accept cookies)\b", re.I)
DECLINE = re.compile(r"^(reject all|deny all|decline|reject cookies|refuse all|necessary only)\b", re.I)


def origin(url):
    p = urlsplit(url)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


def navigable(url):
    p = urlsplit(url)
    safe_keys = {"q", "search", "page", "page_no", "page_size", "category", "category_id",
                 "lang", "locale", "sort", "sort_by", "id", "goods_id", "sku_id",
                 "item_id", "product_id", "spu_id", "variant", "currency", "keyword"}
    return (not BLOCK_PATH.search(p.path) and
            all(k.lower() in safe_keys and len(v) <= 100 for k, v in parse_qsl(p.query)))


def check_navigation(event, dest, allowed_url, allowed_origin, main_frame, nav_requests):
    if event.get("frameId") != main_frame or not allowed_url:
        raise UnsafeURL("Navigation blocked.")
    parent = event.get("redirectedRequestId")
    if parent:
        hops = nav_requests.get(parent, 99) + 1
    else:
        if dest != allowed_url:
            raise UnsafeURL("Unexpected navigation.")
        hops = 0
    if hops > 5 or not navigable(dest):
        raise UnsafeURL("Redirect blocked.")
    if allowed_origin and origin(dest) != allowed_origin:
        raise UnsafeURL("Cross-origin navigation blocked.")
    nav_requests[event["requestId"]] = hops


def discover(links, base):
    candidates, skipped = [], []
    seen = set()
    for link in links:
        try:
            url = parse_url(urljoin(base, link.get("href", "")))
        except (UnsafeURL, ValueError):
            continue
        if origin(url) != origin(base) or url in seen or url == base:
            continue
        seen.add(url)
        text = link.get("text", "")[:100]
        if LOGIN.search(text):
            skipped.append({"url": url, "reason": "Account access requires sign-in or registration."})
        elif navigable(url):
            path_words = urlsplit(url).path.replace("-", " ").replace("/", " ")
            score = 3 if RELEVANT.search(text + " " + path_words) else 1
            candidates.append((score, url))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [url for _, url in candidates[:100]], skipped[:12]


def _scan_limits():
    def bounded(name, default, low, high):
        try:
            return max(low, min(high, int(os.environ.get(name, default))))
        except (TypeError, ValueError):
            return default
    return (bounded("DARK_PATTERN_MAX_PAGES", MAX_PAGES, 1, MAX_PAGES),
            bounded("DARK_PATTERN_MAX_DEPTH", MAX_DEPTH, 0, MAX_DEPTH),
            bounded("DARK_PATTERN_MAX_SECONDS", MAX_SECONDS, 30, MAX_SECONDS))


def _sitemap_urls(xml_text, base, cap=200):
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    urls = []
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == "loc" and node.text:
            try:
                candidate = parse_url(urljoin(base, node.text.strip()))
                if origin(candidate) == origin(base) and navigable(candidate):
                    urls.append(candidate)
            except (UnsafeURL, ValueError):
                continue
            if len(urls) >= cap:
                break
    return list(dict.fromkeys(urls))


def observed_rules(items, width, height):
    findings = []
    for item in items:
        text = item.get("text", "")
        if item.get("type") == "checkbox" and item.get("checked") and item.get("optional") and OPTIONAL.search(text):
            findings.append(rule_finding("Preselection", text, item["box"], width, height,
                "An optional-looking control was checked when first inspected. Its default state may have been set by the page."))
    accepts = [i for i in items if ACCEPT.search(i.get("text", "")) and i["tag"] in {"button", "a"}]
    declines = [i for i in items if DECLINE.search(i.get("text", "")) and i["tag"] in {"button", "a"}]
    for a in accepts[:4]:
        for d in declines[:4]:
            ax, ay, aw, ah = a["box"]
            dx, dy, dw, dh = d["box"]
            if abs(ay-dy) < height * .25 and aw*ah >= 2 * max(1, dw*dh):
                findings.append(rule_finding("Visual Interference", a["text"] + " / " + d["text"], d["box"],
                    width, height, "The accept control occupies at least twice the area of the decline control. Review the choice layout."))
    return findings


def rule_finding(category, text, box, width, height, reason):
    x, y, w, h = box
    return {"category": category, "status": "Observed control", "severity": CATALOG[category][3],
            "text": text[:300], "reason": reason, "advice": CATALOG[category][2], "score": None,
            "source": "DOM rule", "score_type": "none",
            "box": [max(0, x)/width, max(0, y)/height, min(w, width-max(0, x))/width,
                    min(h, height-max(0, y))/height]}


def ocr_page_lines(rgb):
    """Run bounded local OCR on a 2x image and return boxes in source pixels."""
    scale = 2
    gray = ocr_image(rgb)
    enlarged = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    ocr_input = io.BytesIO()
    Image.fromarray(enlarged).save(ocr_input, format="PNG")
    ocr_env = os.environ.copy()
    ocr_env["DARK_PATTERN_OCR_PAGE_SEGMENT_MODE"] = "11"
    proc = subprocess.run(["node", str(ROOT / "ocr.cjs")], input=ocr_input.getvalue(),
                          capture_output=True, timeout=OCR_FALLBACK_TIMEOUT, cwd=ROOT, env=ocr_env, check=False)
    if proc.returncode:
        raise RuntimeError("Local OCR subprocess returned a nonzero exit status.")
    result = json.loads(proc.stdout)
    recognized = ocr_lines(result.get("tsv"))
    for line in recognized:
        line["box"] = [round(value / scale) for value in line["box"]]
    return recognized


def inspect_state(page, text_model, visual_model, phase, index, url, ocr_budget=None):
    dom = page.evaluate(DOM_SCRIPT)
    raw = None
    rgb = None
    try:
        raw = page.screenshot(type="jpeg", quality=70, timeout=8000, animations="disabled")
        with Image.open(io.BytesIO(raw)) as image:
            rgb = np.array(image.convert("RGB"))
        height, width = rgb.shape[:2]
    except Exception as exc:
        viewport = getattr(page, "viewport_size", None) or page.evaluate(
            "() => ({width: innerWidth, height: innerHeight})") or VIEWPORT
        width, height = int(viewport["width"]), int(viewport["height"])
        logger.warning("website_screenshot_failed page=%d host=%s error=%s; continuing with DOM text",
                       index + 1, urlsplit(url).hostname, type(exc).__name__)
    lines = []
    text_chars = 0
    text_items = 0
    control_counts = {"buttons": 0, "links": 0, "inputs": 0, "checkboxes": 0, "labels": 0}
    for item in dom["items"]:
        tag = item.get("tag")
        if tag == "button": control_counts["buttons"] += 1
        if tag == "a": control_counts["links"] += 1
        if tag in {"input", "select", "textarea"}: control_counts["inputs"] += 1
        if tag == "input" and item.get("type") in {"checkbox", "radio"}: control_counts["checkboxes"] += 1
        if tag == "label": control_counts["labels"] += 1
        x, y, w, h = item["box"]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(width, x+w), min(height, y+h)
        if item["text"] and not item.get("occluded") and x1 > x0 and y1 > y0:
            lines.append({"text": item["text"], "box": [x0, y0, x1-x0, y1-y0]})
            text_chars += len(item["text"])
            text_items += 1
    text_node_items = 0
    # Storefronts often render prices, stock labels and promotional copy in
    # generic spans/divs. Always supplement semantic extraction with visible
    # text nodes so these signals reach the same local model on every site.
    seen_text = {re.sub(r"\s+", " ", line["text"]).strip().casefold() for line in lines}
    for item in dom.get("textNodes", []):
        normalized = re.sub(r"\s+", " ", item["text"]).strip().casefold()
        if not normalized or normalized in seen_text:
            continue
        lines.append(item)
        seen_text.add(normalized)
        text_chars += len(item["text"])
        text_items += 1
        text_node_items += 1
    result = analyze(rgb, lines, text_model, [], visual_model if rgb is not None else None,
                     frame_size=(width, height))
    findings = result["findings"] + observed_rules([i for i in dom["items"] if not i.get("occluded")], width, height)
    if text_node_items:
        for finding in result["findings"]:
            finding["source"] = "DOM text-node fallback/supplement + " + finding.get("source", "Text model")
    ocr_text_chars = 0
    ocr_error = None
    if rgb is not None and text_chars < 80 and ocr_budget is not None and ocr_budget[0] > 0:
        ocr_budget[0] -= 1
        try:
            # Low-text browser states are scanned visually so labels drawn or
            # exposed outside the selected DOM elements can still be evidence.
            recognized = ocr_page_lines(rgb)
            ocr_text_chars = sum(len(line["text"]) for line in recognized)
            if recognized:
                ocr_analysis = analyze(rgb, recognized, text_model, [], visual_model)
                for finding in ocr_analysis["findings"]:
                    finding["source"] = "OCR text + " + finding.get("source", "Text model")
                findings.extend(ocr_analysis["findings"])
                result["observations"].extend(ocr_analysis["observations"])
                text_chars += ocr_text_chars
                text_items += len(recognized)
        except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError) as exc:
            ocr_error = "OCR fallback could not read this page."
            logger.warning("website_ocr_failed page=%d host=%s error=%s", index + 1,
                           urlsplit(url).hostname, type(exc).__name__)
    for finding in findings:
        finding.update(page_index=index, page_url=url, phase=phase)
    model_candidate_count = sum(len(re.findall(r"\w+", line["text"])) >= 3 for line in lines)
    prompts = [{"text": i["text"], "box": i["box"]} for i in dom["items"]
               if (i["tag"] == "dialog" or i["role"] == "dialog") and not i.get("occluded")
               and OPTIONAL.search(i["text"]) and len(i["text"]) >= 12]
    logger.info("website_extract phase=%s page=%d host=%s elements=%d text_items=%d text_chars=%d text_node_fallback=%d ocr_text_chars=%d controls=%s findings=%d observations=%d",
                phase, index + 1, urlsplit(url).hostname, len(dom["items"]), text_items, text_chars,
                text_node_items, ocr_text_chars, control_counts, len(findings), len(result["observations"]))
    return {"url": url, "title": dom["title"], "phase": phase,
            "image": base64.b64encode(raw).decode() if raw is not None else None,
            "image_error": "Rendered screenshot unavailable; URL analysis used visible DOM text only." if raw is None else None,
            "element_count": len(dom["items"]), "text_items": text_items, "text_chars": text_chars,
            "model_candidate_count": model_candidate_count,
            "dom_text_chars": text_chars - ocr_text_chars, "ocr_text_chars": ocr_text_chars,
            "text_node_fallback_items": text_node_items,
            "ocr_text_items": max(0, text_items - len(lines)), "ocr_error": ocr_error,
            "controls": control_counts, "login_wall": dom["hasPassword"],
            "captcha": dom["captcha"],
            "occluded_count": sum(bool(i.get("occluded")) for i in dom["items"]),
            "observations": result["observations"], "_prompts": prompts}, findings, dom["links"]


def repeated_prompts(pages):
    seen, findings = {}, []
    for index, page in enumerate(pages):
        for prompt in page.pop("_prompts", []):
            key = re.sub(r"\s+", " ", prompt["text"]).casefold()
            if key in seen and seen[key][0] != page["url"]:
                if not seen[key][1]:
                    f = rule_finding("Nagging", prompt["text"], prompt["box"], VIEWPORT["width"],
                        VIEWPORT["height"], "The same promotional dialog appeared on multiple pages. It may be a persistent prompt.")
                    f.update(page_index=index, page_url=page["url"], phase=page["phase"])
                    findings.append(f)
                    seen[key] = (page["url"], True)
            else:
                seen.setdefault(key, (page["url"], False))
    return findings


def scan_website(url, text_model, visual_model, progress):
    from playwright.sync_api import sync_playwright, Error as PlaywrightError
    def update_progress(stage, **details):
        try:
            progress(stage, **details)
        except TypeError:
            # Preserve the original one-argument progress callback API.
            progress(stage)
    max_pages, max_depth, max_seconds = _scan_limits()
    # Failed sitemap entries do not increment pages_scanned. Bound attempts as
    # well as successful pages so a site with a large or broken sitemap cannot
    # monopolize the single scan worker.
    max_attempts = max_pages * 3
    deadline = time.monotonic() + max_seconds
    update_progress("Validating URL")
    url = validate_public(url)
    if not navigable(url):
        raise UnsafeURL("Action URLs and URLs with query parameters are not scanned. Use a public page URL.")
    pages, findings, interactions, skipped, errors = [], [], [], [], []
    requested, discovered, robots_blocked = set(), {url}, set()
    pages_scanned = 0
    pages_attempted = 0
    ocr_budget = [OCR_FALLBACK_STATE_LIMIT]
    max_depth_reached = 0
    sitemap_found = False
    sitemap_count = 0
    page_limit_reached = time_limit_reached = False
    allowed_nav = {"url": None, "origin": None}
    requests = [0]
    with public_proxy() as proxy, sync_playwright() as pw:
        chromium = pw.chromium
        launch = {"headless": True, "chromium_sandbox": True,
                  "proxy": {"server": proxy, "bypass": "<-loopback>"},
                  "args": ["--disable-quic", "--disable-background-networking", "--disable-extensions",
                           "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                           "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]}
        if not Path(chromium.executable_path).exists():
            launch["channel"] = "chrome"
        try:
            browser = chromium.launch(**launch)
        except PlaywrightError as exc:
            raise BrowserUnavailable("Chromium could not start with its sandbox enabled. Install Playwright Chromium and run on a host that supports Chromium sandboxing.") from exc
        try:
            context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, accept_downloads=False,
                                          service_workers="block", permissions=[])
            page = context.new_page()
            context.on("page", lambda new: new.close())
            # CDP pauses each request, including redirect hops. Playwright route
            # handlers alone do not reliably receive every redirected URL.
            context.add_init_script("""(() => {
              const blocked = () => { throw new Error('Disabled during inspection'); };
              for (const name of ['WebSocket','Worker','SharedWorker','EventSource']) {
                try { Object.defineProperty(window, name, {value:blocked, configurable:false}); } catch (_) {}
              }
              try { navigator.sendBeacon = () => false; } catch (_) {}
              document.addEventListener('submit', e => { e.preventDefault(); e.stopImmediatePropagation(); }, true);
              HTMLFormElement.prototype.submit = blocked;
              HTMLFormElement.prototype.requestSubmit = blocked;
            })()""")
            cdp = context.new_cdp_session(page)
            main_frame = cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
            nav_requests = {}
            def paused(event):
                request_id = event["requestId"]
                req = event["request"]
                requests[0] += 1
                try:
                    dest = parse_url(req["url"])
                    if requests[0] > 250 or time.monotonic() > deadline or req["method"] not in {"GET", "HEAD"} or event.get("resourceType") in {"Image", "Media", "Font"}:
                        raise UnsafeURL("Request limit or method blocked.")
                    if event.get("resourceType") == "Document":
                        check_navigation(event, dest, allowed_nav["url"], allowed_nav["origin"],
                                         main_frame, nav_requests)
                    cdp.send("Fetch.continueRequest", {"requestId": request_id})
                except (UnsafeURL, ValueError, PlaywrightError):
                    try:
                        cdp.send("Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"})
                    except PlaywrightError:
                        pass
            cdp.on("Fetch.requestPaused", paused)
            cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
            queue, sequence = [], 0
            heapq.heappush(queue, (0, sequence, 0, url))
            robots = None
            while queue and pages_scanned < max_pages and pages_attempted < max_attempts and time.monotonic() < deadline:
                _, _, depth, target = heapq.heappop(queue)
                max_depth_reached = max(max_depth_reached, depth)
                if target in requested:
                    continue
                requested.add(target)
                pages_attempted += 1
                update_progress("Connecting to website" if not pages_scanned else "Loading an additional page",
                         pages_discovered=len(discovered), pages_scanned=pages_scanned,
                         pages_attempted=pages_attempted,
                         page_limit=max_pages, depth=depth, findings_found=len(findings),
                         skipped_pages=len(skipped))
                allowed_nav["url"] = target
                try:
                    response = page.goto(target, wait_until="domcontentloaded", timeout=15000)
                    # Allow a bounded hydration window for client-rendered
                    # storefronts without waiting indefinitely on trackers.
                    try:
                        page.wait_for_load_state("networkidle", timeout=1200)
                    except PlaywrightError:
                        pass
                    page.wait_for_timeout(300)
                    allowed_nav["url"] = None
                    final_url = parse_url(page.url)
                    if response and response.status >= 400:
                        skipped.append({"url": target, "reason": "HTTP status " + str(response.status)})
                        if not pages and target == url:
                            errors.append("The start page returned HTTP " + str(response.status) + ".")
                        continue
                    if not allowed_nav["origin"]:
                        allowed_nav["origin"] = origin(final_url)
                        # Read the site's public crawl guidance and sitemap through
                        # the same origin-pinned, GET-only browser session.
                        for guidance_path in ("/robots.txt",):
                            guidance_url = urljoin(final_url, guidance_path)
                            allowed_nav["url"] = guidance_url
                            try:
                                guidance_response = page.goto(guidance_url, wait_until="domcontentloaded", timeout=8000)
                                if guidance_response and guidance_response.status < 400:
                                    body = page.locator("body").inner_text(timeout=2000)[:65536]
                                    robots = urllib.robotparser.RobotFileParser()
                                    robots.set_url(guidance_url)
                                    robots.parse(body.splitlines())
                                    sitemap_locations = robots.site_maps() or []
                                else:
                                    sitemap_locations = []
                            except (PlaywrightError, ValueError, UnsafeURL):
                                sitemap_locations = []
                            sitemap_locations = (sitemap_locations + [urljoin(final_url, "/sitemap.xml")])[:3]
                            for sitemap_url in dict.fromkeys(sitemap_locations):
                                try:
                                    sitemap_url = parse_url(sitemap_url)
                                    if origin(sitemap_url) != allowed_nav["origin"] or not navigable(sitemap_url):
                                        continue
                                    allowed_nav["url"] = sitemap_url
                                    sitemap_response = page.goto(sitemap_url, wait_until="domcontentloaded", timeout=8000)
                                    if not sitemap_response or sitemap_response.status >= 400:
                                        continue
                                    xml_text = sitemap_response.body()[:1_000_000].decode("utf-8", errors="replace")
                                    found_urls = _sitemap_urls(xml_text, final_url)
                                    if found_urls:
                                        sitemap_found = True
                                    for sitemap_page in found_urls:
                                        discovered.add(sitemap_page)
                                        if robots and not robots.can_fetch("*", sitemap_page):
                                            robots_blocked.add(sitemap_page)
                                            continue
                                        if sitemap_page not in requested and len(queue) < 500:
                                            sequence += 1
                                            heapq.heappush(queue, (1, sequence, 1, sitemap_page))
                                    sitemap_count += len(found_urls)
                                except (PlaywrightError, ValueError, UnsafeURL):
                                    continue
                            allowed_nav["url"] = None
                            # Return to the page being assessed after reading metadata.
                            allowed_nav["url"] = target
                            response = page.goto(target, wait_until="domcontentloaded", timeout=15000)
                            try:
                                page.wait_for_load_state("networkidle", timeout=1200)
                            except PlaywrightError:
                                pass
                            page.wait_for_timeout(300)
                            final_url = parse_url(page.url)
                            allowed_nav["url"] = None
                    progress("Extracting visible text and interface elements")
                    index = len(pages)
                    state, found, links = inspect_state(page, text_model, visual_model, "Initial page" if not pages else "Additional page", index, final_url, ocr_budget)
                    pages.append(state)
                    pages_scanned += 1
                    findings.extend(found)
                    if state.get("ocr_error"):
                        errors.append(state["ocr_error"])
                    if state["login_wall"]:
                        skipped.append({"url": final_url, "reason": "A password field is present. No credentials were entered."})
                    if state["captcha"]:
                        skipped.append({"url": final_url, "reason": "A CAPTCHA was detected. No further interaction was attempted."})
                        continue
                    more, inaccessible = discover(links, final_url)
                    skipped.extend(inaccessible)
                    update_progress("Discovering relevant pages", pages_discovered=len(discovered),
                                    pages_scanned=pages_scanned, pages_attempted=pages_attempted,
                                    findings_found=len(findings),
                                    skipped_pages=len(skipped))
                    if depth < max_depth:
                        for link in more:
                            discovered.add(link)
                            if robots and not robots.can_fetch("*", link):
                                robots_blocked.add(link)
                                continue
                            if link not in requested and not any(item[3] == link for item in queue) and len(queue) < 500:
                                sequence += 1
                                priority = 0 if RELEVANT.search(link) else 2
                                heapq.heappush(queue, (priority, sequence, depth + 1, link))
                    update_progress("Classifying page content and checking visual signals",
                             pages_discovered=len(discovered), pages_scanned=pages_scanned,
                             pages_attempted=pages_attempted,
                             page_limit=max_pages, depth=depth, findings_found=len(findings),
                             finding_categories=sorted({f["category"] for f in findings}),
                             skipped_pages=len(skipped))
                    # Expand only native disclosure widgets. No forms or buttons are submitted.
                    expanded = page.evaluate("""() => {
                      const nodes = Array.from(document.querySelectorAll('details:not([open])'))
                        .filter(e => {const r=e.getBoundingClientRect(); return r.width && r.height && r.top >= 0 && r.top < innerHeight;}).slice(0,2);
                      for (const n of nodes) n.open = true;
                      return nodes.length;
                    }""")
                    if expanded:
                        interactions.append({"url": final_url, "action": "Expanded " + str(expanded) + " visible native disclosure(s)."})
                        update_progress("Inspecting expanded disclosures")
                        state, found, _ = inspect_state(page, text_model, visual_model, "Expanded disclosures", len(pages), final_url, ocr_budget)
                        pages.append(state)
                        findings.extend(found)
                        if state.get("ocr_error"):
                            errors.append(state["ocr_error"])
                    scrolled = page.evaluate("""() => {
                      const before = scrollY;
                      window.scrollTo({top: before + innerHeight * .85, behavior: 'instant'});
                      return scrollY - before;
                    }""")
                    if scrolled > 100:
                        interactions.append({"url": final_url, "action": "Scrolled one viewport."})
                        update_progress("Inspecting lower page content")
                        state, found, _ = inspect_state(page, text_model, visual_model, "Scrolled page", len(pages), final_url, ocr_budget)
                        pages.append(state)
                        findings.extend(found)
                        if state.get("ocr_error"):
                            errors.append(state["ocr_error"])
                except (PlaywrightError, UnsafeURL, ValueError, OSError) as exc:
                    skipped.append({"url": target, "reason": "Page could not be loaded or inspected within the scan limits."})
                    logger.warning("website_page_failed page=%d host=%s error=%s", pages_scanned + 1,
                                   urlsplit(target).hostname, type(exc).__name__)
                    if not pages and target == url:
                        errors.append("The start page could not be loaded or inspected. The site may block automated browsers or be temporarily unreachable.")
                finally:
                    allowed_nav["url"] = None
            page_limit_reached = bool(queue and pages_scanned >= max_pages)
            attempt_limit_reached = bool(queue and pages_attempted >= max_attempts)
            time_limit_reached = bool(queue and time.monotonic() >= deadline)
            if queue:
                skipped.extend({"url": item[3], "reason": "Outside the page or time limit."} for item in queue[:30])
            skipped.extend({"url": x, "reason": "Disallowed by the site's robots.txt."} for x in sorted(robots_blocked)[:30])
            context.close()
        finally:
            browser.close()
    update_progress("Preparing report", pages_discovered=len(discovered), pages_scanned=pages_scanned,
                    findings_found=len(findings), finding_categories=sorted({f["category"] for f in findings}),
                    skipped_pages=len(skipped))
    findings.extend(repeated_prompts(pages))
    if not pages:
        if not errors:
            errors.append("No public page could be inspected. Check that the URL is reachable without sign-in.")
    unassessed = [{"category": name, "status": "Cannot determine", "reason": "Requires additional evidence. " + cap[1]}
                  for name, cap in CAPABILITIES.items()
                  if name not in {f["category"] for f in findings}]
    crawl = {"pages_discovered": len(discovered), "pages_scanned": pages_scanned,
             "pages_attempted": pages_attempted, "max_page_attempts": max_attempts,
             "pages_inaccessible": len([x for x in skipped if "status" in x.get("reason", "") or "loaded" in x.get("reason", "")]),
             "pages_skipped": len(skipped), "max_pages": max_pages, "max_depth": max_depth,
             "max_depth_reached": max_depth_reached,
             "max_seconds": max_seconds, "page_limit_reached": page_limit_reached,
             "ocr_fallback_states": OCR_FALLBACK_STATE_LIMIT - ocr_budget[0],
             "ocr_fallback_state_limit": OCR_FALLBACK_STATE_LIMIT,
             "time_limit_reached": time_limit_reached, "attempt_limit_reached": attempt_limit_reached,
             "robots_txt_found": robots is not None,
             "robots_rules_honored": robots is not None, "robots_blocked": len(robots_blocked),
             "sitemap_found": sitemap_found, "sitemap_urls_discovered": sitemap_count}
    return {"url": url, "pages": pages, "findings": findings[:60], "interactions": interactions,
            "crawl": crawl,
            "unassessed": unassessed,
            "inaccessible": skipped[:20], "errors": errors, "scan_date": utc_now(),
            "limitations": ["Public pages only; no forms, purchases, sign-in or consent choices are submitted.",
                            "Up to two viewports per page and visible native disclosures are inspected.",
                            f"Low-text page states receive upscaled local OCR, capped at {OCR_FALLBACK_STATE_LIMIT} states ({OCR_FALLBACK_TIMEOUT}s per state); OCR confidence is separate from text-model scores.",
                            "POST requests, frames and WebSockets are blocked; dynamic content may be incomplete.",
                            "Text scores are trained on e-commerce snippets. Rules describe observations, not intent.",
                            "No claim is made about hidden checkout, billing or cancellation flows."]}

