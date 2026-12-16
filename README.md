# Dark Pattern Detector

A local screening app for screenshots, public websites and QR images. It combines trained text and visual classifiers with clearly labelled observations, a shared evidence dashboard and optional local scan history.

## Free-tier deployment

`vercel.json` builds the existing interface as a static Vercel site. Set the Vercel build environment variable `DPD_API_BASE` to the deployed HTTPS Flask backend. `render.yaml` configures a single Docker web service with the current classifiers, local OCR and sandboxed Playwright Chromium. Set Render `CORS_ORIGINS` to the exact Vercel origin and `TRUSTED_HOSTS` to the Render service host.

The free Render filesystem is ephemeral. The browser saves up to ten reports in that browser's local storage, so saved reports survive backend restarts but are not shared across devices. Website scan jobs remain in process memory and can be lost if the free service restarts during a scan. A durable server-side queue and persistent shared database require a separately configured storage service and may have plan limits or charges.

## Run locally

The included models were built and tested with Python 3.14 and Node.js 24. Install those versions, then run the following from this folder.

### Windows PowerShell

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe app.py
~~~

If pip reports a Windows long-path error because the extracted folder is nested deeply, create the virtual environment in a shorter path and use that interpreter instead:

~~~powershell
$pythonEnv = Join-Path $env:USERPROFILE 'Documents\Codex\.venvs\dark-pattern-detector'
python -m venv $pythonEnv
$pythonExe = Join-Path $pythonEnv 'Scripts\python.exe'
& $pythonExe -m pip install -r requirements.txt
npm ci
& $pythonExe -m playwright install chromium
& $pythonExe app.py
~~~

### macOS or Linux

~~~bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
.venv/bin/python -m playwright install chromium
.venv/bin/python app.py
~~~

Open http://127.0.0.1:5000. Use the prominent **Scan a website URL** button near the top of the page, or choose **Website URL Scan** in the scanner. Enter a public domain (for example, `example.com`) or a full HTTP(S) URL and select **Scan website**. The crawler follows same-origin links and reads same-origin `robots.txt` and sitemap entries. It scans at most 50 pages, three links deep, or 180 seconds, whichever limit is reached first. The report shows discovered and scanned page counts, crawl depth, sitemap/robots status, and any reached cap. No forms, purchases, sign-ins or consent choices are submitted. Optional limits can be lowered with `DARK_PATTERN_MAX_PAGES` (1–50), `DARK_PATTERN_MAX_DEPTH` (0–3), and `DARK_PATTERN_MAX_SECONDS` (30–240). The screenshot sample runs through the actual pipeline and was not used for training. Set the `PORT` environment variable to change the local port.

Images are limited to 10 MB and 20 megapixels. OCR runs locally using the English Tesseract.js language data installed by npm. The app processes uploads in memory and does not retain them. QR destinations are never opened. A shared deployment would process images on its server, so add authentication, TLS, deployment-specific privacy controls and a production WSGI server before exposing it.

## How it works

1. Pillow validates and orients the image. OpenCV resizes large inputs, decodes QR codes and measures local layout and contrast.
2. A local Tesseract.js worker returns text and bounding boxes. OCR lines and nearby lines are scored by a calibrated linear SVM using word and character TF-IDF features.
3. A separate multilabel logistic regression model scores whole-screen HOG, color and edge features. Visual suggestions require a text-model signal and a validation-selected threshold. The model cannot localize a visual pattern, so its evidence covers the whole screen.
4. Contextual cues and measured differences between choice controls supplement the classifiers. The report highlights text regions, explains possible impact, and identifies patterns without sufficient evidence.

Scores are model signals, not proof of deception or probabilities of malicious intent. The text model was trained on e-commerce snippets, and screenshot OCR can be noisy. The visual model was trained to distinguish categories within annotated screenshots. It has no general clean-screen class. Its output is therefore supplementary and can be wrong. English is the supported OCR language.

## Coverage

| Pattern | Evidence available |
| --- | --- |
| False Urgency | Time-pressure text and visual cues. Whether a deadline is false requires checking over time. |
| Confirmshaming | Contextual text cues alongside a positive text-model signal. |
| Hidden Costs | Fee language can suggest further review. Compare checkout stages to verify. |
| Forced Continuity | Trial and renewal language can suggest further review. Check terms and billing. |
| Roach Motel | Cannot determine from one screenshot. Compare entry and exit flows. |
| Sneaking | Cannot determine from one screenshot. Compare the cart before and after selection. |
| Misdirection | Text classifier and optional visual model signals. |
| Visual Interference | Choice-control layout comparisons and optional visual model signals. |
| Trick Questions | Contextual wording cues alongside a positive text-model signal. |
| Bait and Switch | Cannot determine from one screenshot. Compare the promised and actual outcomes. |
| Privacy Zuckering | Permission and sharing language can suggest further review. |
| Obstruction | Whole-screen visual similarity can suggest review. Verify the interaction flow. |
| Social Proof Manipulation | Text classifier identifies activity or popularity language. Verify the claim independently. |
| Preselection | Website scans inspect checked optional controls. Screenshot scans cannot establish the default state. |
| Disguised Ads | Unsupported. Requires advertisement and content labels and evidence of presentation. |
| Nagging | A repeated promotional dialog across inspected pages can be flagged for review. |
| Subscription Traps | Contextual renewal language can be flagged. Verify actual terms and cancellation steps. |

The model does not cover every category equally. Categories without trained support use contextual cues only, where available. Scarcity is a separate text-model class and is not automatically treated as false urgency. The library exposes the capabilities for each of the 17 categories.

## Training and evaluation

The pretrained artifacts and full evaluation reports are in `models/`. Run these commands from the project root using the virtual environment's Python.

~~~powershell
.\.venv\Scripts\python.exe scripts/train_text.py
.\.venv\Scripts\python.exe scripts/prepare_visual.py
.\.venv\Scripts\python.exe scripts/train_visual.py
~~~

On macOS or Linux replace the interpreter with `.venv/bin/python`. The visual download is approximately 226 MB and is checksum-verified. The text dataset is included. To restore it, run `scripts/prepare_text.py`.

### Text data

[Yada et al., Dark patterns in e-commerce](https://github.com/yamanalab/ec-darkpattern) provides 2,356 labeled text snippets. The repository carries an Apache-2.0 license, included in `data/LICENSE-ec-darkpattern.txt`. The source text originates from shopping websites and the Mathur et al. study. Review underlying content rights for redistribution or commercial use. The exact source commit is `85ea9df31928d5ad6ea0b106316b441c201adbbe`.

The pipeline removes exact normalized duplicates and conflicting labels, excludes three very small categories, and groups splits by page ID. It compares logistic regression and linear SVM using validation macro F1, then refits the selected model on training and validation data. SVM probabilities use grouped cross-validation calibration. The held-out test set contains 444 snippets. The selected SVM achieved 0.964 accuracy and 0.953 macro F1 on this text-only test. These figures do not measure screenshot detection performance. Page grouping does not guarantee domain-level separation.

### Visual data

[Fengwei Lin, Dataset and Supporting Files for DPDGPT](https://doi.org/10.5281/zenodo.15036779), version 2, is published under CC BY 4.0. It includes ContextRico-DP screenshots and corrected annotations. See the record for attribution and underlying source information. Screenshots may contain third-party content.

The pipeline uses whole-screen HOG, HSV histogram and edge features. It groups near-duplicate images using a perceptual hash before splitting, then selects regularization and per-class thresholds on validation data. App identities are unavailable for all images, so app-level separation is not guaranteed. The held-out 318-image test produced macro F1 of 0.367 across five classes at the selected thresholds. Two classes were disabled because validation precision and support did not meet the selection criteria. The report includes per-class precision, recall, F1 and confusion matrices. This is a research baseline and needs broader independent validation.

## Tests

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q
~~~

Tests cover OCR parsing, real local OCR and prediction, QR decoding, feature extraction, URL safety, report history and API validation. Node dependencies must be installed for the OCR integration test. The rendered-browser test requires a host that supports Chromium sandboxing and is skipped when that sandbox cannot start.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | Local application and model configuration status. Browser startup is checked during a scan. |
| `GET /api/catalog` | All categories and method-specific capabilities. |
| `GET /api/models` | Saved model metrics and artifact manifest. |
| `POST /api/analyze` or `/api/screenshot` | Multipart `image` upload. Runs OCR, text and visual models, layout checks and QR decoding. |
| `POST /api/qr` | Multipart `image` upload. Decodes QR content and previews URL risks without opening it. |
| `POST /api/url/scan` | JSON `{"url":"https://example.com"}`. Returns a job ID with HTTP 202. |
| `GET /api/jobs/<key>` | Poll for stage, status and the completed report or error. |
| `GET /api/history` | List locally saved reports. |
| `POST /api/history` | Save a cached report with JSON `{"report_id":"..."}`. |
| `GET /api/history/<key>` | Retrieve a saved report. |
| `DELETE /api/history/<key>` | Delete a saved report. |

Reports include findings, evidence source, available bounding boxes, severity, advice, a category summary and unassessed categories. Website reports also include inspected viewport images, page URLs, skipped pages and recorded interactions. Cached reports expire after 30 minutes and disappear on restart. History is saved only when requested. Saved reports omit screenshots and decoded QR payloads, but can contain page URLs and extracted text. JSON downloads can contain sensitive information.

## Website inspection and security

Playwright launches sandboxed Chromium in an isolated context. It renders JavaScript, inspects visible DOM elements and CSS, and applies the saved text classifier to DOM text and the visual classifier to rendered screenshots. URL text analysis can continue when screenshot capture fails; visual checks and OCR are skipped and the report records that limitation. Page states with little DOM text receive a bounded, local OCR pass on a 2× screenshot; OCR text and DOM text are reported separately. It crawls up to 50 same-origin pages, prioritizing relevant links and sitemap entries, within the depth and time caps described above. It inspects the initial viewport and one scroll, and expands a limited number of visible native disclosure elements. Reports include extracted text and control counts, and record blocked or inaccessible pages. A completed scan with readable content and no supported signals is reported as **No patterns detected**; scan failures or pages with no readable content remain **Inconclusive** or failed, with the cause shown separately. Findings remain potential evidence, not proof of manipulative intent.

The scanner validates HTTP and HTTPS URLs, rejects non-public addresses and credentials, checks redirect navigation, and uses a public-only DNS-pinned proxy. It blocks non-GET/HEAD requests, frames, service workers, WebSockets, form submissions and action navigation. Browser and request limits bound scans. URL scans do not sign in, choose consent options, complete checkout or bypass CAPTCHAs. Some sites will be incomplete or inaccessible because of these restrictions.

Chromium sandboxing is required. If the host cannot start the sandbox, the scan reports an error. Install Chromium with the command above and use a host that supports its sandbox. For Linux systems missing browser libraries, run `python -m playwright install --with-deps chromium` with the appropriate system privileges. A public deployment needs separate network isolation and egress controls, authentication, TLS, rate limiting and operational monitoring. The application is intended for local use.

## Results and limitations

The text classifier predicts Misdirection, Not Dark Pattern, Scarcity, Social Proof and Urgency. The application maps the last two to Social Proof Manipulation and False Urgency as review signals. Scarcity is reported separately. The calibrated text score describes a non-normal text signal and does not establish that a claim is false. Contextual rules and layout measurements are labelled separately. A visual model score is uncalibrated and its whole-screen output cannot localize a finding.

The visual model provides supplementary signals for False Urgency, Visual Interference and Obstruction. Its Misdirection and Privacy Zuckering outputs are disabled. A screenshot or public page cannot establish hidden fees, deceptive intent, actual renewal, or a difficult cancellation flow. Compare the relevant steps and terms manually. Disguised Ads currently has no detector. The catalog endpoint lists all 17 categories and their method-specific limitations.

The original text and visual models are retained. The held-out text evaluation uses 444 snippets and produced 0.964 accuracy and 0.953 macro F1. The visual evaluation uses 318 screenshots and produced 0.367 macro F1 across five classes, including two disabled classes. These are dataset results, not live-site or screenshot end-to-end accuracy. See the full per-class results and confusion matrices in `models/heldout_evaluation.json`.

## Reproduce evaluation and extend the models

~~~powershell
.\.venv\Scripts\python.exe scripts/evaluate_models.py --output models/text_evaluation_reproduced.json
.\.venv\Scripts\python.exe scripts/model_manifest.py
~~~

To evaluate visual data as well, first obtain the original dataset with `scripts/prepare_visual.py`, then add `--visual-data data/raw` to the evaluation command and choose a new output filename. Evaluation loads existing artifacts without fitting. Training commands above are optional and replace model artifacts. Custom text training accepts `--data`, `--allow-custom-data` and `--classes`. Custom visual training accepts `--data`, `--allow-custom-data` and a JSON label mapping via `--labels`. Review category mappings in `detector.py` before deploying custom artifacts.

For stronger coverage, collect consented, independently annotated web screenshots and interaction traces, with normal examples and multiple reviewers. Split by website or application and time. Evaluate each category on unseen domains and calibrate scores against that data. Flow-dependent categories need before-and-after observations and verified billing or cancellation evidence.

An additional research resource is [Collected cookie dialogs and dark patterns](https://datashare.ed.ac.uk/items/c8a9bcc9-22ca-4b29-91d6-b68513f5d562/full), available under CC BY 4.0. It is a candidate for future consent-interface training and evaluation. It was not used to train the included models. Review its annotations and class definitions before integrating it.

## Verification

The current test suite passes 51 tests and skips one browser integration test on the managed development host. Chromium could not start with its sandbox enabled there, so the rendered crawler fixture is not verified on this host. Verify sandboxed scanning on the target host. See [DEPLOYMENT_READINESS.md](DEPLOYMENT_READINESS.md) before deploying; this project is not currently a working serverless Vercel scanner.

The browser UI was checked for scan tabs, local OCR, evidence reports and history. Tests also cover invalid images, QR content and invalid QR images, private URL and redirect blocking, contextual cues and measured consent-control layouts. Synthetic screenshots are test fixtures and are never used to train the models. A guilt-wording fixture also produced unrelated model suggestions, illustrating the need for human review.

## Project layout

~~~text
app.py                     Flask routes and upload validation
website.py                 Rendered browser inspection
url_security.py            URL validation and public-only proxy
dom_extract.js            Visible DOM and CSS extraction
jobs.py                    Bounded background scans
detector.py, vision.py     Model inference and image processing
catalog.py                 Categories and capabilities
reports.py                 Report summaries and optional SQLite history
ocr.cjs                    Local Tesseract.js worker
templates/                 HTML interface
static/                    Styles, JavaScript and local assets
models/                    Trained artifacts, metrics and manifest
data/                      Text dataset and license
scripts/                   Data preparation, training and evaluation
tests/                     Unit and integration tests
~~~

The application binds to loopback by default. Only load trusted model files because joblib uses pickle-based serialization.

